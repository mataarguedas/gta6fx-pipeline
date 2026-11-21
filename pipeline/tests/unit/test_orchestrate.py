"""Prompt 16: the nightly run graph end to end, with in-memory repos and fake adapters.

The full dry run uses the real models on a small synthetic dataset (3 cities, 2
offense groups, short GTA 6 history, few simulations). Failure, retention, status,
and webhook tests swap in a cheap ``analyze`` that writes only the run metadata.
"""

import datetime as dt
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from ingest_helpers import FakeAdapter, ingest_city, verified
from synthetic.generators import SyntheticSpec, generate_daily

from gta6fx.analyze import AnalysisCity, AnalyzeConfig, analyze_game
from gta6fx.config.games import GTA6, GTAV, GameConfig
from gta6fx.config.registry import default_cities, default_offenses
from gta6fx.db.memory import memory_repos
from gta6fx.db.records import CityRecord, DailyCount, FreshnessRecord, ResultRecord, TrendsRecord
from gta6fx.db.repositories import Repositories
from gta6fx.ingest.archive import RawArchive
from gta6fx.ingest.city_ingest import FRESHNESS_SOURCE, IngestOptions, ingest_cities
from gta6fx.models.bsts import BstsConfig
from gta6fx.orchestrate import (
    NightlyContext,
    NightlyDeps,
    NightlyOptions,
    NightlyResult,
    run_nightly,
)
from gta6fx.publish.atomic import latest_run
from gta6fx.publish.revalidate import Healthcheck
from gta6fx.summarize import build_service
from gta6fx_contracts import (
    AppStatus,
    Manifest,
    ResultsBundle,
    SeriesFile,
    Summary,
    SummarySource,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CITIES = [AnalysisCity("chicago", "IL"), AnalysisCity("austin", "TX"), AnalysisCity("dallas", "TX")]
BASES = {"chicago": 60.0, "austin": 25.0, "dallas": 35.0}
OFFENSES = ("robbery", "all_total")
GTA6_SHORT = GTA6.model_copy(update={"training_start": dt.date(2024, 7, 1)})
GAMES = {"GTA6": GTA6_SHORT, "GTAV": GTAV}
CONFIG = AnalyzeConfig(
    offenses=OFFENSES, bsts=BstsConfig(n_sims=200), placebo_n_random=1,
    placebo_min_lead_days=300, n_jobs=-1,
)  # fmt: skip
NOW = dt.datetime(2027, 1, 20, 9, 0, tzinfo=dt.UTC)  # GTA 6 estimating (56+ days)


def at(day: dt.date) -> Callable[[], dt.datetime]:
    return lambda: dt.datetime.combine(day, dt.time(9), dt.UTC)


def _counts(start: dt.date, launch: dt.date, post_days: int, seed: int) -> list[DailyCount]:
    rows: list[DailyCount] = []
    for i, c in enumerate(CITIES):
        for j, offense in enumerate(OFFENSES):
            base = BASES[c.slug] * (1.0 if offense == "robbery" else 6.0)
            spec = SyntheticSpec(start=start, launch=launch, post_days=post_days, base_mean=base)
            y = generate_daily(spec, seed + 10 * i + j)
            rows.extend(DailyCount(c.slug, d.date(), offense, int(n)) for d, n in y.items())
    return rows


def make_repos(*, gtav: bool = True) -> Repositories:
    repos = memory_repos()
    reg = default_cities()
    repos.cities.upsert(
        CityRecord(c.slug, reg.get(c.slug).name, c.state, reg.get(c.slug).fips,
                   reg.get(c.slug).lat, reg.get(c.slug).lon, "socrata", included=True)
        for c in CITIES
    )  # fmt: skip
    repos.daily_counts.upsert(_counts(GTA6_SHORT.training_start, GTA6.launch_date, 70, 1))
    fetched = dt.datetime(2026, 11, 20, tzinfo=dt.UTC)
    states = (("IL", 70, 60), ("TX", 90, 80), ("CA", 50, 40))
    for game in ("GTA6", "GTAV"):
        repos.trends.upsert(TrendsRecord(game, "pre", s, pre, fetched) for s, _, pre in states)
        repos.trends.upsert(TrendsRecord(game, "post", s, post, fetched) for s, post, _ in states)
    if gtav:
        repos.daily_counts.upsert(_counts(GTAV.training_start, GTAV.launch_date, 100, 500))
    for c in CITIES:
        repos.freshness.record(
            FreshnessRecord(FRESHNESS_SOURCE, c.slug, dt.date(2027, 1, 18), 1000, "ok", fetched)
        )
    return repos


def fake_ingest_step(adapter: FakeAdapter, raw_dir: Path) -> Callable[[NightlyContext], str]:
    """Real ``ingest_cities`` over a fake adapter, for a city outside the analysis set."""
    city = ingest_city("testville")

    def step(ctx: NightlyContext) -> str:
        summary = ingest_cities(
            [(city, verified(city))], adapter_for=lambda _c: adapter,
            archive=RawArchive(raw_dir),
            cities_repo=ctx.repos.cities, counts_repo=ctx.repos.daily_counts,
            freshness_repo=ctx.repos.freshness, offenses=default_offenses(),
            opts=IngestOptions(today=ctx.today), now=lambda: ctx.now,
        )  # fmt: skip
        return f"{len(summary.results)} cities"

    return step


class Calls:
    def __init__(self) -> None:
        self.ai_flags: list[bool] = []
        self.revalidate = 0
        self.pings: list[str] = []


def deps(repos: Repositories, publish_dir: Path, calls: Calls, **kw: Any) -> NightlyDeps:
    def summarizer(run_id: str, ai: bool) -> Callable[..., Summary]:
        calls.ai_flags.append(ai)
        return build_service(
            summaries=repos.ai_summaries, usage=repos.ai_usage, api_key=None, model=None,
            budget_usd=0.5, run_id=run_id, no_ai=True,
        ).summarize  # fmt: skip

    def reval() -> bool:
        calls.revalidate += 1
        return True

    class FakeHc(Healthcheck):
        def ping(self, kind: Any) -> bool:
            calls.pings.append(kind)
            return True

    defaults: dict[str, Any] = {
        "repos": repos, "registry": default_cities(), "publish_dir": publish_dir,
        "select_cities": lambda game, today: list(CITIES), "make_summarizer": summarizer,
        "games": GAMES, "analyze_config": CONFIG, "revalidate": reval,
        "healthcheck": FakeHc("https://hc.test/x"), "git_sha": "abc123", "clock": lambda: NOW,
    }  # fmt: skip
    defaults.update(kw)
    return NightlyDeps(**defaults)


# --------------------------------------------------------------------------------------
# full dry run (real models)
# --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def dry(tmp_path_factory: pytest.TempPathFactory) -> tuple[NightlyResult, Path, Calls, FakeAdapter]:
    repos = make_repos()
    out = tmp_path_factory.mktemp("publish")
    calls = Calls()
    adapter = FakeAdapter(
        rows=[("t1", dt.date(2027, 1, 10), "ROB"), ("t2", dt.date(2027, 1, 11), "HOM")]
    )
    step = fake_ingest_step(adapter, tmp_path_factory.mktemp("raw"))
    d = deps(repos, out, calls, ingest_steps=[("ingest_cities", step)])
    result = run_nightly(d, NightlyOptions(dry_run=True))
    return result, out, calls, adapter


def _tree(out: Path) -> dict[str, str]:
    root = out / "latest"
    return {str(p.relative_to(root)): p.read_text() for p in root.rglob("*.json")}


def test_dry_run_succeeds_and_publishes_a_full_tree(dry: tuple) -> None:  # type: ignore[type-arg]
    result, out, _, adapter = dry
    assert result.ok, result.error
    assert result.statuses == {"GTA6": AppStatus.estimating, "GTAV": AppStatus.estimating}
    assert latest_run(out) == result.run_id
    assert adapter.calls  # the fake adapter was used by the ingest step
    names = [s.name for s in result.steps]
    assert names == ["ingest_cities", "analyze:GTA6", "bundle:GTA6", "analyze:GTAV",
                     "bundle:GTAV", "publish"]  # fmt: skip
    files = _tree(out)
    expected = {"bundle.json", "gtav/bundle.json", "manifest.json"}
    expected |= {f"series/{s}/{o}.json" for s in ("national", "chicago", "austin", "dallas")
                 for o in OFFENSES}  # fmt: skip
    expected |= {f"gtav/{p}" for p in expected if p.startswith("series/")}
    assert set(files) == expected


def test_every_published_file_is_contract_valid(dry: tuple) -> None:  # type: ignore[type-arg]
    _, out, _, _ = dry
    files = _tree(out)
    manifest = Manifest.model_validate_json(files["manifest.json"])
    assert sorted(manifest.files) == sorted(files)
    assert manifest.git_sha == "abc123"
    assert manifest.config_hash.startswith("sha256:")
    assert {f.city_slug for f in manifest.freshness} >= {"chicago", "testville"}
    for path, text in files.items():
        if path.endswith("bundle.json"):
            b = ResultsBundle.model_validate_json(text)
            assert b.headline is not None
            assert b.headline.summary.text
            assert all(c.summary is not None for c in b.cities if c.overall is not None)
        elif "series/" in path:
            s = SeriesFile.model_validate_json(text)
            assert s.root
    gta6 = ResultsBundle.model_validate_json(files["bundle.json"])
    assert gta6.game.value == "GTA6"
    assert gta6.run_id == manifest.run_id
    assert {o.offense.value for o in gta6.offenses} == {"robbery"}  # all_total is the headline
    assert gta6.did is not None
    assert {e.state for e in gta6.exposure} >= {"IL", "TX", "DC"}
    assert any(s.url.startswith("https://data.cityofchicago.org") for s in gta6.sources)


def test_dry_run_uses_templates_and_no_external_calls(dry: tuple) -> None:  # type: ignore[type-arg]
    _, out, calls, _ = dry
    assert calls.ai_flags == [False]
    assert calls.revalidate == 0
    assert calls.pings == []
    b = ResultsBundle.model_validate_json((out / "latest/bundle.json").read_text())
    assert b.headline is not None
    assert b.headline.summary.source is SummarySource.template


def test_series_mark_launch_and_lag_buffer(dry: tuple) -> None:  # type: ignore[type-arg]
    _, out, _, _ = dry
    b = ResultsBundle.model_validate_json((out / "latest/bundle.json").read_text())
    s = SeriesFile.model_validate_json((out / "latest/series/national/all_total.json").read_text())
    posts = [p for p in s.root if p.is_post]
    assert posts[0].date == GTA6.launch_date
    # counterfactual band on every post day inside the evaluation window
    assert all(p.cf_mean is not None for p in posts if p.date <= b.data_through)
    # complete days after the window: observed only, not lag buffer
    analysis_end = GTA6.analysis_end(NOW.date())
    assert all(p.cf_mean is None and not p.is_lag_buffer
               for p in posts if b.data_through < p.date <= analysis_end)  # fmt: skip
    # the last 7 days before today are the lag buffer, observed only
    lag = [p for p in s.root if p.is_lag_buffer]
    assert [p.date for p in lag] == [analysis_end + dt.timedelta(days=i) for i in range(1, 8)]
    assert all(p.cf_mean is None for p in lag)
    assert s.root[-1].date == NOW.date() - dt.timedelta(days=1)
    gtav = SeriesFile.model_validate_json(
        (out / "latest/gtav/series/national/all_total.json").read_text()
    )
    assert not any(p.is_lag_buffer for p in gtav.root)
    assert gtav.root[-1].date == GTAV.max_end


def _schema_props(obj: object, out: set[str]) -> set[str]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "properties" and isinstance(v, dict):
                out.update(v)
            _schema_props(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _schema_props(v, out)
    return out


INCIDENT_FIELDS = re.compile(
    r'"(source_id|source_incident_id|raw_offense|incident_id|address|block|location|'
    r'latitude|longitude|occurred_at|case_number)"',
    re.IGNORECASE,
)


def test_no_incident_level_fields_anywhere_in_the_tree(dry: tuple) -> None:  # type: ignore[type-arg]
    from gta6fx.publish.bundle import json_keys

    _, out, _, _ = dry
    allowed: set[str] = set()
    for schema in (REPO_ROOT / "contracts/schema").glob("*.json"):
        _schema_props(json.loads(schema.read_text()), allowed)
    for path, text in _tree(out).items():
        assert json_keys(text) <= allowed, path  # only contract fields
        assert not INCIDENT_FIELDS.search(text), path


def test_published_tree_is_servable_as_static_files(dry: tuple) -> None:  # type: ignore[type-arg]
    """``python -m http.server`` over PUBLISH_DIR serves /latest/... (symlinked run)."""
    import threading
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from urllib.request import urlopen

    _, out, _, _ = dry

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(out)))
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        port = server.server_address[1]
        with urlopen(f"http://127.0.0.1:{port}/latest/bundle.json", timeout=5) as resp:
            ResultsBundle.model_validate_json(resp.read())
    finally:
        server.shutdown()


# --------------------------------------------------------------------------------------
# failures, retention, webhooks (cheap analyze)
# --------------------------------------------------------------------------------------


def meta_only(status: str = "pre_launch", days: int = 0) -> Callable[..., None]:
    """An ``analyze`` stand-in that writes only the run metadata (contract-valid bundles)."""

    def analyze(repos: Repositories, game: GameConfig, cities: list[AnalysisCity], *,
                today: dt.date, run_id: str, config: AnalyzeConfig) -> None:  # fmt: skip
        st = "estimating" if game.historical else status
        n = game.max_window_days if game.historical else days
        repos.results.save([ResultRecord(run_id, game.game.value, "_run", "all_total", "meta", {
            "status": st, "launch_date": game.launch_date.isoformat(), "days_post_launch": n,
            "min_days_required": game.min_window_days, "data_through": "2026-11-10",
            "cities": [{"slug": c.slug, "state": c.state, "stale": False} for c in cities],
            "offenses": list(config.offenses), "placebo": None,
        })])  # fmt: skip

    return analyze


def failing_on(game_name: str) -> Callable[..., None]:
    ok = meta_only()

    def analyze(repos: Repositories, game: GameConfig, *a: Any, **kw: Any) -> None:
        if game.game.value == game_name:
            raise RuntimeError("model blew up")
        ok(repos, game, *a, **kw)

    return analyze


def test_model_failure_marks_run_failed_and_keeps_latest(tmp_path: Path) -> None:
    repos = make_repos(gtav=False)
    calls = Calls()
    good = run_nightly(deps(repos, tmp_path, calls, analyze=meta_only(),
                            clock=at(dt.date(2026, 11, 10))))  # fmt: skip
    assert good.ok, good.error
    bad = run_nightly(deps(repos, tmp_path, calls, analyze=failing_on("GTAV"),
                           clock=at(dt.date(2026, 11, 11))))  # fmt: skip
    assert not bad.ok
    assert bad.error is not None
    assert "model blew up" in bad.error
    assert latest_run(tmp_path) == good.run_id
    assert not (tmp_path / "runs" / bad.run_id).exists()
    rec = repos.runs.get(bad.run_id)
    assert rec is not None
    assert rec.status == "failed"
    assert "model blew up" in (rec.error or "")
    assert repos.runs.get(good.run_id).status == "succeeded"  # type: ignore[union-attr]
    assert calls.pings == ["start", "success", "start", "fail"]
    assert calls.revalidate == 1  # only after the good run


def test_ingest_failure_aborts_before_publish(tmp_path: Path) -> None:
    def boom(ctx: NightlyContext) -> str:
        raise RuntimeError("portal down")

    calls = Calls()
    res = run_nightly(deps(make_repos(gtav=False), tmp_path, calls, analyze=meta_only(),
                           ingest_steps=[("ingest_cities", boom)]))  # fmt: skip
    assert not res.ok
    assert latest_run(tmp_path) is None
    assert [s.name for s in res.steps] == []


def test_skip_ingest(tmp_path: Path) -> None:
    def boom(ctx: NightlyContext) -> str:
        raise AssertionError("should not run")

    res = run_nightly(
        deps(make_repos(gtav=False), tmp_path, Calls(), analyze=meta_only(),
             ingest_steps=[("ingest_cities", boom)], clock=at(dt.date(2026, 11, 10))),
        NightlyOptions(skip_ingest=True),
    )  # fmt: skip
    assert res.ok, res.error


def test_retention_keeps_seven_runs_over_nine_nights(tmp_path: Path) -> None:
    repos = make_repos(gtav=False)
    ids = []
    for i in range(9):
        r = run_nightly(deps(repos, tmp_path, Calls(), analyze=meta_only(),
                             clock=at(dt.date(2026, 11, 1) + dt.timedelta(days=i))))  # fmt: skip
        assert r.ok, r.error
        ids.append(r.run_id)
    assert sorted(p.name for p in (tmp_path / "runs").iterdir()) == sorted(ids)[-7:]
    assert latest_run(tmp_path) == ids[-1]


def test_revalidate_failure_does_not_fail_the_run(tmp_path: Path) -> None:
    calls = Calls()
    res = run_nightly(deps(make_repos(gtav=False), tmp_path, calls, analyze=meta_only(),
                           revalidate=lambda: False, clock=at(dt.date(2026, 11, 10))))  # fmt: skip
    assert res.ok
    assert res.revalidated is False
    assert latest_run(tmp_path) == res.run_id
    assert calls.pings == ["start", "success"]


def test_ai_flag_follows_options(tmp_path: Path) -> None:
    calls = Calls()
    kw: dict[str, Any] = {"analyze": meta_only(), "clock": at(dt.date(2026, 11, 10))}
    run_nightly(deps(make_repos(gtav=False), tmp_path / "a", calls, **kw))
    run_nightly(deps(make_repos(gtav=False), tmp_path / "b", calls, **kw),
                NightlyOptions(no_ai=True))  # fmt: skip
    assert calls.ai_flags == [True, False]


# --------------------------------------------------------------------------------------
# status transitions at boundary dates (real analysis, GTA 6 only)
# --------------------------------------------------------------------------------------

FAST = AnalyzeConfig(offenses=("all_total",), bsts=BstsConfig(n_sims=100), placebo_n_random=1,
                     placebo_min_lead_days=300, n_jobs=1)  # fmt: skip


@pytest.mark.parametrize(
    ("today", "status", "days"),
    [
        (dt.date(2026, 11, 18), AppStatus.pre_launch, 0),
        (dt.date(2026, 11, 19), AppStatus.collecting, 0),  # launch day itself: no complete days
        (dt.date(2026, 12, 23), AppStatus.collecting, 27),  # lag buffer: data through Dec 15
        (dt.date(2026, 12, 24), AppStatus.estimating, 28),  # exactly 28 complete days
    ],
)
def test_status_transitions(tmp_path: Path, today: dt.date, status: AppStatus, days: int) -> None:
    res = run_nightly(
        deps(make_repos(gtav=False), tmp_path, Calls(), analyze=analyze_game,
             analyze_config=FAST, clock=at(today)),
        NightlyOptions(games=("GTA6",)),
    )  # fmt: skip
    assert res.ok, res.error
    b = ResultsBundle.model_validate_json((tmp_path / "latest/bundle.json").read_text())
    assert (b.status, b.days_post_launch) == (status, days)
    if status is AppStatus.estimating:
        assert b.headline is not None
        assert b.status_summary is None
    else:
        assert b.headline is None
        assert b.status_summary is not None
        assert all(c.overall is None and not c.offenses for c in b.cities)
        # series are still published while collecting (PRD §5.7)
        assert (tmp_path / "latest/series/national/all_total.json").exists()


def test_cli_run_nightly_rejects_unknown_game() -> None:
    from typer.testing import CliRunner

    from gta6fx.cli import app

    res = CliRunner().invoke(app, ["run", "nightly", "--dry-run", "--game", "GTA4"])
    assert res.exit_code == 2
    assert "unknown game" in res.output
