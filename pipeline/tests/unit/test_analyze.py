"""End-to-end ``analyze_game`` on a 3-city synthetic dataset, for both games (PRD §1.1 G4).

In-memory repositories hold seeded synthetic counts (no effect injected) for both
eras; trimmed configs (two offense groups, few placebos, short GTA 6 history) keep the
file under a minute.
"""

import datetime as dt

import pytest
from synthetic.generators import SyntheticSpec, generate_daily
from typer.testing import CliRunner

from gta6fx.analyze import (
    NATIONAL,
    RUN_SCOPE,
    AnalysisCity,
    AnalyzeConfig,
    GameAnalysis,
    analysis_cities,
    analyze_game,
    new_run_id,
)
from gta6fx.cities_verify import VerifiedCities
from gta6fx.cli import app
from gta6fx.config.games import GTA6, GTAV
from gta6fx.config.registry import default_cities
from gta6fx.db.memory import memory_repos
from gta6fx.db.records import (
    CityRecord,
    DailyCount,
    FreshnessRecord,
    RunRecord,
    TrendsRecord,
)
from gta6fx.db.repositories import Repositories
from gta6fx.ingest.city_ingest import FRESHNESS_SOURCE, load_packaged_verified
from gta6fx.models.bsts import BstsConfig
from gta6fx.publish_text import MINUS, findings_markdown, fmt_did, fmt_effect, signed
from gta6fx_contracts import AppStatus, DidResult, Effect, PlaceboSummary, SeriesPoint, Verdict

CITIES = [AnalysisCity("chicago", "IL"), AnalysisCity("austin", "TX"), AnalysisCity("dallas", "TX")]
BASES = {"chicago": 60.0, "austin": 25.0, "dallas": 35.0}
OFFENSES = ("robbery", "all_total")
GTA6_SHORT = GTA6.model_copy(update={"training_start": dt.date(2024, 7, 1)})
CONFIG = AnalyzeConfig(
    offenses=OFFENSES,
    bsts=BstsConfig(n_sims=200),
    placebo_n_random=1,
    placebo_min_lead_days=300,
)
GTA6_TODAY = dt.date(2027, 2, 20)


def _counts(start: dt.date, launch: dt.date, post_days: int, seed: int) -> list[DailyCount]:
    rows: list[DailyCount] = []
    for i, c in enumerate(CITIES):
        for j, offense in enumerate(OFFENSES):
            base = BASES[c.slug] * (1.0 if offense == "robbery" else 6.0)
            spec = SyntheticSpec(start=start, launch=launch, post_days=post_days, base_mean=base)
            y = generate_daily(spec, seed + 10 * i + j)
            rows.extend(DailyCount(c.slug, d.date(), offense, int(n)) for d, n in y.items())
    return rows


def _repos(*, gta6: bool = True, gtav: bool = True) -> Repositories:
    repos = memory_repos()
    repos.cities.upsert(
        CityRecord(c.slug, c.slug.title(), c.state, "00", 0.0, 0.0, "socrata", included=True)
        for c in CITIES
    )
    if gta6:
        repos.daily_counts.upsert(_counts(GTA6_SHORT.training_start, GTA6.launch_date, 100, 1))
    if gtav:
        repos.daily_counts.upsert(_counts(GTAV.training_start, GTAV.launch_date, 100, 500))
        fetched = dt.datetime(2026, 11, 20, tzinfo=dt.UTC)
        repos.trends.upsert(
            TrendsRecord("GTAV", "post", st, v, fetched) for st, v in (("IL", 70), ("TX", 90))
        )
    for run_id in ("run-1", "r", "s", "x"):  # results reference model_runs
        repos.runs.start(RunRecord(run_id, dt.datetime(2026, 11, 21, tzinfo=dt.UTC), "running"))
    return repos


@pytest.fixture(scope="module")
def both() -> tuple[Repositories, GameAnalysis, GameAnalysis]:
    repos = _repos()
    gtav = analyze_game(repos, GTAV, CITIES, today=GTA6_TODAY, run_id="run-1", config=CONFIG)
    gta6 = analyze_game(repos, GTA6_SHORT, CITIES, today=GTA6_TODAY, run_id="run-1", config=CONFIG)
    return repos, gtav, gta6


# ------------------------------------------------------------------ GTA V


def test_gtav_is_estimating_with_a_fixed_window(both: tuple) -> None:  # type: ignore[type-arg]
    _, gtav, _ = both
    assert gtav.status is AppStatus.estimating
    assert gtav.days_post_launch == 84
    assert gtav.data_through == dt.date(2013, 12, 9)  # launch + 84 days - 1, never "today"
    for c in gtav.cells.values():
        assert c.window_days == 84
        assert not c.bsts.failed, c.bsts.reason
        assert c.its is not None
        assert len(c.placebos) == 2  # 2012-09-17 + one random date
        assert c.data_through == dt.date(2013, 12, 9)


def test_gtav_results_are_contract_valid(both: tuple) -> None:  # type: ignore[type-arg]
    repos, gtav, _ = both
    assert set(gtav.effects) == {(c.slug, o) for c in CITIES for o in OFFENSES}
    for e in gtav.effects.values():
        Effect.model_validate(e.model_dump())
        assert e.verdict is not Verdict.insufficient_data
        assert e.its is not None  # Model B cross-check present
        assert e.placebo_p is not None
        assert e.placebo_p >= 0.3333  # only 2 placebos: (1 + 0) / (1 + 2) at best
        assert e.verdict is Verdict.no_detectable_change
    assert set(gtav.national) == set(OFFENSES)
    for e in gtav.national.values():
        assert e.effect_pct is not None
        assert e.ci_low is not None
        assert e.ci_low <= e.effect_pct <= e.ci_high  # type: ignore[operator]
    # Model C: 2 states < 8 -> insufficient, but still a valid contract block
    for d in gtav.did.values():
        DidResult.model_validate(d.model_dump())
        assert d.verdict is Verdict.insufficient_data
        assert d.n_states == 2
    assert gtav.placebo is not None
    PlaceboSummary.model_validate(gtav.placebo.model_dump())

    saved = repos.results.list("run-1", "GTAV")
    assert saved == sorted(gtav.records, key=lambda r: (r.scope, r.offense, r.model))
    models = {(r.scope, r.model) for r in saved}
    assert ("chicago", "effect") in models
    assert (NATIONAL, "did") in models
    meta = repos.results.get("run-1", "GTAV", RUN_SCOPE, "all_total", "meta")
    assert meta is not None
    assert meta.payload["status"] == "estimating"
    assert meta.payload["data_through"] == "2013-12-09"
    PlaceboSummary.model_validate(meta.payload["placebo"])
    for r in saved:
        if r.model == "effect":
            Effect.model_validate(r.payload)
        if r.model == "did":
            DidResult.model_validate(r.payload)
        if r.model == "series":
            pts = [SeriesPoint.model_validate(p) for p in r.payload["points"]]
            assert pts[-1].date <= dt.date(2013, 12, 9)


# ------------------------------------------------------------------ GTA 6


def test_gta6_estimating(both: tuple) -> None:  # type: ignore[type-arg]
    _, _, gta6 = both
    assert gta6.status is AppStatus.estimating
    assert gta6.days_post_launch == 84
    assert gta6.data_through == dt.date(2027, 2, 10)
    for e in gta6.effects.values():
        Effect.model_validate(e.model_dump())
        assert e.data_through == dt.date(2027, 2, 10)
    assert set(gta6.national) == set(OFFENSES)


def test_gta6_run_is_unaffected_by_gtav_data(both: tuple) -> None:  # type: ignore[type-arg]
    """Regression: a repo that also holds 2011-2013 counts, GTA V trends, and GTA V results
    gives exactly the same GTA 6 results as a repo with GTA 6-era data only."""
    _, _, gta6 = both
    alone = analyze_game(
        _repos(gtav=False), GTA6_SHORT, CITIES, today=GTA6_TODAY, run_id="run-1", config=CONFIG
    )
    assert alone.records == gta6.records


def test_gta6_collecting_skips_verdicts() -> None:
    repos = _repos(gtav=False)
    out = analyze_game(
        repos, GTA6_SHORT, CITIES, today=dt.date(2026, 12, 1), run_id="r", config=CONFIG
    )
    assert out.status is AppStatus.collecting
    assert out.days_post_launch == 5  # 11-19..11-23 (7-day lag buffer before 12-01)
    assert out.effects == {}
    assert out.national == {}
    assert out.did == {}
    assert out.placebo is None
    for c in out.cells.values():
        assert c.placebos == ()
        assert c.bsts.n_post > 0  # observed-so-far vs counterfactual is still modeled


def test_gta6_pre_launch() -> None:
    out = analyze_game(
        _repos(gtav=False), GTA6_SHORT, CITIES, today=dt.date(2026, 11, 1), run_id="r",
        config=CONFIG, save=False,
    )  # fmt: skip
    assert out.status is AppStatus.pre_launch
    assert out.days_post_launch == 0
    assert out.effects == {}


def test_stale_city_is_estimated_but_not_pooled(both: tuple) -> None:  # type: ignore[type-arg]
    repos, _, _ = both
    cities = [CITIES[0], CITIES[1], AnalysisCity("dallas", "TX", stale=True)]
    out = analyze_game(repos, GTAV, cities, today=GTA6_TODAY, run_id="s", config=CONFIG,
                       save=False)  # fmt: skip
    assert ("dallas", "all_total") in out.effects
    pooled = next(r for r in out.records if r.scope == NATIONAL and r.model == "pooled")
    assert "dallas" not in pooled.payload["cities"]


def test_city_without_data_is_insufficient() -> None:
    repos = _repos(gtav=False)
    cities = [*CITIES, AnalysisCity("boston", "MA")]
    out = analyze_game(repos, GTAV, cities, today=GTA6_TODAY, run_id="x", config=CONFIG,
                       save=False)  # fmt: skip
    # no 2011-2013 data at all: every cell fails cleanly, nothing raises, and every cell
    # is still published as insufficient_data (gaps are shown, not dropped)
    assert all(c.bsts.failed for c in out.cells.values())
    assert set(out.effects) == set(out.cells)
    assert all(e.verdict is Verdict.insufficient_data for e in out.effects.values())
    assert all(e.verdict is Verdict.insufficient_data for e in out.national.values())


def test_one_missing_offense_is_shown_as_insufficient(both: tuple) -> None:  # type: ignore[type-arg]
    """A city that cannot map an offense (e.g. no homicide mapping) keeps the gap visible."""
    repos, _, _ = both
    cities = [*CITIES, AnalysisCity("boston", "MA")]  # boston has no rows at all
    out = analyze_game(repos, GTAV, cities, today=GTA6_TODAY, run_id="x", config=CONFIG,
                       save=False)  # fmt: skip
    assert out.effects[("boston", "robbery")].verdict is Verdict.insufficient_data
    assert out.effects[("chicago", "robbery")].verdict is not Verdict.insufficient_data
    pooled = next(r for r in out.records if r.scope == NATIONAL and r.offense == "robbery"
                  and r.model == "pooled")  # fmt: skip
    assert "boston" not in pooled.payload["cities"]


# ------------------------------------------------------------------ selection, ids, text


def test_analysis_cities_for_each_game() -> None:
    verified = load_packaged_verified()
    registry = default_cities()
    gtav = analysis_cities(GTAV, verified, registry, today=GTA6_TODAY)
    assert [c.slug for c in gtav] == [v.slug for v in verified.included if v.gtav_eligible]
    assert all(not c.stale for c in gtav)
    gta6 = analysis_cities(GTA6, verified, registry, today=GTA6_TODAY)
    assert len(gta6) == len(verified.included)
    with pytest.raises(KeyError, match="not an analysis city"):
        analysis_cities(GTAV, verified, registry, today=GTA6_TODAY, only=["nowhere"])


def test_live_cities_go_stale_after_14_days() -> None:
    verified = VerifiedCities.model_validate(
        {
            **load_packaged_verified().model_dump(),
            "included": load_packaged_verified().model_dump()["included"][:2],
        }
    )
    a, b = (v.slug for v in verified.included)
    repos = memory_repos()
    now = dt.datetime(2027, 1, 1, tzinfo=dt.UTC)
    repos.freshness.record(
        FreshnessRecord(FRESHNESS_SOURCE, a, dt.date(2026, 12, 25), 1, "ok", now)
    )
    repos.freshness.record(FreshnessRecord(FRESHNESS_SOURCE, b, dt.date(2026, 12, 1), 1, "ok", now))
    out = analysis_cities(GTA6, verified, default_cities(), repos.freshness, today=now.date())
    assert [(c.slug, c.stale) for c in out] == [(a, False), (b, True)]


def test_run_id_format() -> None:
    rid = new_run_id(dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC), "x")
    assert rid.startswith("2026-12-22T09:00:00Z-")
    assert len(rid.split("-")[-1]) == 6


def test_text_formatting_is_neutral_and_shows_intervals(both: tuple) -> None:  # type: ignore[type-arg]
    _, gtav, _ = both
    assert signed(-3.84) == MINUS + "3.8%"
    assert signed(1.46) == "+1.5%"
    assert signed(0.01) == "0.0%"
    text = fmt_effect(gtav.national["all_total"])
    assert "95% interval" in text
    assert "data through" not in text or "2013-12-09" in text
    did = fmt_did(gtav.did["all_total"])
    assert "insufficient data" in did
    for banned in ("caused", "causes", "proves", "because of GTA"):
        assert banned not in text
        assert banned not in did


def test_cli_rejects_unknown_game_and_offense() -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["analyze", "--game", "GTA4"])
    assert r.exit_code == 2
    assert "unknown game" in r.output
    r = runner.invoke(app, ["analyze", "--game", "GTAV", "--offense", "arson"])
    assert r.exit_code == 2
    assert "unknown offense" in r.output


def test_findings_report_is_neutral_and_complete(both: tuple) -> None:  # type: ignore[type-arg]
    _, gtav, _ = both
    assert gtav.placebo is not None
    md = findings_markdown(
        title="GTAV launch: findings",
        launch="2013-09-17",
        data_through=gtav.data_through.isoformat(),
        window_days=gtav.days_post_launch,
        cities=[(c.slug, c.slug.title(), c.state) for c in CITIES],
        national=gtav.national,
        city_effects=gtav.effects,
        did=gtav.did,
        placebo_fpr=gtav.placebo.fpr_model_a,
        n_placebos=gtav.placebo.n_placebos,
        generated="2026-11-21",
    )
    assert "data through 2013-12-09" in md
    assert md.count("95% interval") >= 1
    for e in gtav.national.values():  # every national estimate appears with its interval
        assert e.ci_low is not None
        assert e.ci_high is not None
        assert f"{signed(e.effect_pct)} | {signed(e.ci_low)} to {signed(e.ci_high)}" in md  # type: ignore[arg-type]
    assert "| Chicago |" in md
    assert "insufficient data" in md  # Model C with 2 states
    lowered = md.lower()
    for banned in ("caused", "causes", "proves", "because of gta", "gta 6 is making"):
        assert banned not in lowered
