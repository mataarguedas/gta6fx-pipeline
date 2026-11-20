"""`cities verify` rules: table-driven with fake probes (no network)."""

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from adapter_helpers import make_city
from typer.testing import CliRunner

from gta6fx.cities_verify import (
    VERIFIED_FILE,
    VerifyRules,
    build_verified,
    dump_verified,
    load_verified,
    recent_complete_months,
    render_report,
    verify_all,
    verify_city,
)
from gta6fx.config.registry import BASE_GROUPS, CitiesConfig, CityConfig, load_cities
from gta6fx.ingest.http import HttpRetryError

D = dt.date
AS_OF = D(2026, 11, 20)
RULES = VerifyRules()
ALL_CODES = {"09A": 10, "13A": 300, "120": 150, "220": 200, "23F": 900, "240": 400, "999": 50}
NIBRS = [
    {"match": "09A", "group": "homicide"},
    {"match": "13A", "group": "aggravated_assault"},
    {"match": "120", "group": "robbery"},
    {"match": "220", "group": "burglary"},
    {"regex": "23[A-H]", "group": "larceny_theft"},
    {"match": "240", "group": "motor_vehicle_theft"},
]


@dataclass
class FakeProbe:
    latest_date: dt.date | None = dt.date(2026, 11, 15)
    monthly: int = 1000  # rows per recent month
    training: int = 950  # rows in 2021-07
    gtav: int = 0  # rows in 2011-01
    codes: dict[str, int] = field(default_factory=lambda: dict(ALL_CODES))
    fail: bool = False

    def count(self, city: CityConfig, start: dt.date, end: dt.date) -> int:
        if self.fail:
            raise HttpRetryError(url="https://x.example", status=503, attempts=6)
        if start == RULES.training_start:
            return self.training
        if start == RULES.gtav_start:
            return self.gtav
        return self.monthly

    def latest(self, city: CityConfig, as_of: dt.date) -> dt.date | None:
        return self.latest_date

    def offense_counts(self, city: CityConfig, start: dt.date, end: dt.date) -> dict[str, int]:
        return dict(self.codes)


def city(**kw: Any) -> CityConfig:
    return make_city(offense_map=NIBRS, **kw)


def checks(probe: FakeProbe, **kw: Any) -> dict[str, bool]:
    res = verify_city(city(**kw), probe, AS_OF, RULES)
    return {c.name: c.passed for c in res.checks}


# --------------------------------------------------------------------------------------
# rule table
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("probe", "failed"),
    [
        (FakeProbe(), set()),
        # 1 + 2: no parseable occurrence date
        (FakeProbe(latest_date=None), {"occurrence_date", "fresh"}),
        # 2: freshness boundary (10 days passes, 11 fails)
        (FakeProbe(latest_date=AS_OF - dt.timedelta(days=10)), set()),
        (FakeProbe(latest_date=AS_OF - dt.timedelta(days=11)), {"fresh"}),
        # 3: history by volume; exactly 25% passes
        (FakeProbe(training=250), set()),
        (FakeProbe(training=249), {"history"}),
        (FakeProbe(training=0), {"history"}),
        # 4: offense coverage; 4 of 6 passes, 3 fails, unmapped/zero rows do not count
        (FakeProbe(codes={"13A": 1, "120": 1, "220": 1, "240": 1}), set()),
        (FakeProbe(codes={"13A": 1, "120": 1, "220": 1}), {"offense_coverage"}),
        (FakeProbe(codes={"13A": 1, "120": 1, "220": 1, "240": 0, "999": 9}), {"offense_coverage"}),
    ],
)
def test_rules(probe: FakeProbe, failed: set[str]) -> None:
    result = checks(probe)
    assert set(result) == {"occurrence_date", "fresh", "history", "offense_coverage"}
    assert {name for name, ok in result.items() if not ok} == failed


def test_included_city_details() -> None:
    res = verify_city(city(), FakeProbe(training=500), AS_OF, RULES)
    assert res.included
    assert res.latest == D(2026, 11, 15)
    assert res.history_ratio == 0.5
    assert res.groups == sorted(BASE_GROUPS)
    assert res.reasons == []


@pytest.mark.parametrize(("gtav", "eligible"), [(0, False), (249, False), (250, True), (900, True)])
def test_gtav_flag(gtav: int, eligible: bool) -> None:
    assert verify_city(city(), FakeProbe(gtav=gtav), AS_OF, RULES).gtav_eligible is eligible


def test_gtav_flag_requires_inclusion() -> None:
    res = verify_city(city(), FakeProbe(gtav=1000, training=0), AS_OF, RULES)
    assert not res.included
    assert not res.gtav_eligible


def test_probe_failure_excludes_with_reason() -> None:
    res = verify_city(city(), FakeProbe(fail=True), AS_OF, RULES)
    assert not res.included
    assert res.reasons[0].startswith("probe failed: HttpRetryError")


@pytest.mark.parametrize("status", ["todo", "unsupported"])
def test_unverified_status_is_excluded_with_notes(status: str) -> None:
    c = make_city(status=status, dataset_ref=None, offense_map=[], notes="yearly datasets")
    res = verify_city(c, FakeProbe(), AS_OF, RULES)
    assert not res.included
    assert res.reasons == [f"{status}: yearly datasets"]


def test_failure_reasons_are_specific() -> None:
    res = verify_city(city(), FakeProbe(latest_date=D(2026, 9, 30), training=10), AS_OF, RULES)
    text = " ".join(res.reasons)
    assert "fresh: latest occurrence 2026-09-30 (51 days old; max 10)" in text
    assert "history: 2021-07 volume is 1% of recent monthly median 1000" in text


def test_recent_complete_months() -> None:
    assert recent_complete_months(AS_OF, 3) == [
        (D(2026, 10, 1), D(2026, 10, 31)),
        (D(2026, 9, 1), D(2026, 9, 30)),
        (D(2026, 8, 1), D(2026, 8, 31)),
    ]
    # Early in a month the previous month has not settled yet.
    assert recent_complete_months(D(2026, 11, 5), 1) == [(D(2026, 9, 1), D(2026, 9, 30))]


# --------------------------------------------------------------------------------------
# outputs
# --------------------------------------------------------------------------------------


def _results(n_good: int) -> list[Any]:
    cfg = CitiesConfig.model_validate(
        {
            "version": 1,
            "cities": [
                *[city(slug=f"good-{i}", name=f"Good {i}").model_dump() for i in range(n_good)],
                city(slug="stale", name="Stale").model_dump(),
                make_city(
                    slug="todo-town", status="todo", dataset_ref=None, offense_map=[]
                ).model_dump(),
            ],
        }
    )

    def probe_for(c: CityConfig) -> FakeProbe:
        return FakeProbe(latest_date=D(2026, 9, 1)) if c.slug == "stale" else FakeProbe(gtav=800)

    return verify_all(cfg, probe_for, AS_OF, RULES)


def test_verified_yaml_round_trip(tmp_path: Path) -> None:
    results = _results(2)
    verified = build_verified(results, AS_OF, RULES)
    assert verified.included_slugs == ["good-0", "good-1"]
    assert all(c.gtav_eligible for c in verified.included)
    assert {e.slug for e in verified.excluded} == {"stale", "todo-town"}
    path = tmp_path / "v.yaml"
    path.write_text(dump_verified(verified))
    assert path.read_text().startswith("# GENERATED")
    assert load_verified(path) == verified


def test_report_lists_included_excluded_and_closest_misses() -> None:
    results = _results(2)
    report = render_report(results, build_verified(results, AS_OF, RULES))
    assert "**Included: 2 cities**" in report
    assert "| Good 0 | socrata | 2026-11-15 |" in report
    assert "| Stale | fresh: latest occurrence 2026-09-01" in report
    assert "## Closest misses" in report
    assert "- **Stale**" in report


def test_only_filter() -> None:
    cfg = CitiesConfig.model_validate({"version": 1, "cities": [city().model_dump()]})
    assert verify_all(cfg, lambda c: FakeProbe(), AS_OF, only=["nope"]) == []


def test_cli_writes_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import gta6fx.ingest.adapters as adapters
    from gta6fx.cli import app

    class FakeRegistry:
        def __init__(self, *a: object, **k: object) -> None: ...
        def for_kind(self, kind: str) -> FakeProbe:
            return FakeProbe()

    monkeypatch.setattr(adapters, "AdapterRegistry", FakeRegistry)
    (tmp_path / "contracts").mkdir()
    (tmp_path / VERIFIED_FILE).parent.mkdir(parents=True)
    result = CliRunner().invoke(
        app, ["cities", "verify", "--as-of", "2026-11-20", "--root", str(tmp_path), "--write"]
    )
    assert result.exit_code == 0, result.output
    verified = load_verified(tmp_path / VERIFIED_FILE)
    cities = load_cities()
    listed = set(verified.included_slugs) | {e.slug for e in verified.excluded}
    assert listed == {c.slug for c in cities.cities}
    # NIBRS-coded cities pass with the fake probe; todo/unsupported never do
    assert {"seattle", "nashville", "minneapolis"} <= set(verified.included_slugs)
    assert not {c.slug for c in cities.cities if c.status != "verified"} & set(
        verified.included_slugs
    )
    assert (tmp_path / "docs" / "city-verification.md").is_file()


# --------------------------------------------------------------------------------------
# the committed, real verification output
# --------------------------------------------------------------------------------------

COMMITTED = Path(__file__).resolve().parents[3] / VERIFIED_FILE


def test_committed_verified_file_is_consistent() -> None:
    verified = load_verified(COMMITTED)
    cities = load_cities()
    assert 15 <= len(verified.included) <= 25
    for c in verified.included:
        assert cities.get(c.slug).status == "verified"
        assert len(c.groups) >= 4
        assert c.history_ratio >= verified.rules["history_ratio"]
    listed = {c.slug for c in verified.included} | {e.slug for e in verified.excluded}
    assert listed == {c.slug for c in cities.cities}, "every candidate is accounted for"
    assert all(e.reasons for e in verified.excluded)
