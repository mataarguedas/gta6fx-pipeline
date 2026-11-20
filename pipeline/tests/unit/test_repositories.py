"""Behavioral suite every repository backend must pass.

Runs against the in-memory backend in the default (unit) run and against
Postgres with ``pytest -m integration`` (see the ``repos`` fixture).
"""

import datetime as dt
from typing import Any

import pytest

from gta6fx.db import repositories as protocols
from gta6fx.db.memory import memory_repos
from gta6fx.db.postgres import postgres_repos
from gta6fx.db.records import (
    AiSummaryRecord,
    AiUsageRecord,
    CityRecord,
    DailyCount,
    FreshnessRecord,
    OffenseMappingRecord,
    ResultRecord,
    RunRecord,
    TrendsRecord,
    month_bounds,
)
from gta6fx.db.repositories import RepoError, Repositories

UTC = dt.UTC
D = dt.date
T0 = dt.datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def city(slug: str, **kw: Any) -> CityRecord:
    base: dict[str, Any] = {
        "slug": slug,
        "name": slug.title(),
        "state": "IL",
        "fips": "17",
        "lat": 41.9,
        "lon": -87.6,
        "adapter": "socrata",
    }
    return CityRecord(**{**base, **kw})


def seed_cities(repos: Repositories, *slugs: str) -> None:
    repos.cities.upsert(city(s) for s in slugs)


# --------------------------------------------------------------------------------------
# protocol conformance
# --------------------------------------------------------------------------------------

PROTOCOLS = {
    "cities": protocols.CitiesRepo,
    "daily_counts": protocols.DailyCountsRepo,
    "freshness": protocols.FreshnessRepo,
    "trends": protocols.TrendsRepo,
    "runs": protocols.RunsRepo,
    "results": protocols.ResultsRepo,
    "ai_summaries": protocols.AiSummaryRepo,
    "ai_usage": protocols.AiUsageRepo,
    "rtci": protocols.RtciRepo,
    "fbi": protocols.FbiRepo,
    "states": protocols.StatesRepo,
}


@pytest.mark.parametrize("attr", list(PROTOCOLS))
def test_backends_implement_protocols(attr: str) -> None:
    from sqlalchemy import create_engine

    pg = postgres_repos(create_engine("postgresql+psycopg://u@localhost/x"))  # no connection made
    for backend in (memory_repos(), pg):
        assert isinstance(getattr(backend, attr), PROTOCOLS[attr])


# --------------------------------------------------------------------------------------
# cities
# --------------------------------------------------------------------------------------


def test_cities_upsert_get_list(repos: Repositories) -> None:
    assert repos.cities.upsert([city("seattle", included=True), city("austin")]) == 2
    assert repos.cities.get("seattle") == city("seattle", included=True)
    assert repos.cities.get("nowhere") is None
    assert [c.slug for c in repos.cities.list()] == ["austin", "seattle"]
    assert [c.slug for c in repos.cities.list(included_only=True)] == ["seattle"]

    repos.cities.upsert([city("austin", population=979882, history_start=D(2018, 1, 1))])
    got = repos.cities.get("austin")
    assert got is not None
    assert got.population == 979882
    assert got.history_start == D(2018, 1, 1)


def test_cities_empty_upsert(repos: Repositories) -> None:
    assert repos.cities.upsert([]) == 0


def test_offense_mappings_replace_by_version(repos: Repositories) -> None:
    seed_cities(repos, "chicago")

    def m(code: str, group: str, ver: str = "v1") -> OffenseMappingRecord:
        return OffenseMappingRecord("chicago", code, group, ver)

    repos.cities.replace_offense_mappings("chicago", "v1", [m("ROBBERY", "robbery")])
    repos.cities.replace_offense_mappings("chicago", "v2", [m("THEFT", "larceny_theft", "v2")])
    repos.cities.replace_offense_mappings(
        "chicago", "v1", [m("BURGLARY", "burglary"), m("ASSAULT", "aggravated_assault")]
    )
    assert [x.source_code for x in repos.cities.offense_mappings("chicago", "v1")] == [
        "ASSAULT",
        "BURGLARY",
    ]
    assert len(repos.cities.offense_mappings("chicago")) == 3

    with pytest.raises(RepoError):
        repos.cities.replace_offense_mappings("nowhere", "v1", [])
    with pytest.raises(RepoError):
        repos.cities.replace_offense_mappings("chicago", "v1", [m("X", "robbery", "v9")])


# --------------------------------------------------------------------------------------
# daily counts
# --------------------------------------------------------------------------------------


def days(slug: str, offense: str, start: D, counts: list[int]) -> list[DailyCount]:
    return [
        DailyCount(slug, start + dt.timedelta(days=i), offense, n) for i, n in enumerate(counts)
    ]


def test_daily_counts_series_is_inclusive_and_ordered(repos: Repositories) -> None:
    seed_cities(repos, "chicago")
    rows = days("chicago", "robbery", D(2026, 11, 17), [5, 0, 7, 9, 3])
    assert repos.daily_counts.upsert(reversed(rows)) == 5
    got = repos.daily_counts.series("chicago", "robbery", D(2026, 11, 18), D(2026, 11, 20))
    assert got == rows[1:4]
    assert got[0].count == 0, "explicit zeros are stored, not dropped"
    assert repos.daily_counts.series("chicago", "burglary", D(2026, 1, 1), D(2027, 1, 1)) == []


def test_daily_counts_upsert_is_idempotent_and_revises(repos: Repositories) -> None:
    seed_cities(repos, "chicago")
    rows = days("chicago", "robbery", D(2026, 11, 19), [4, 5, 6])
    repos.daily_counts.upsert(rows)
    repos.daily_counts.upsert(rows)
    window = (D(2026, 11, 1), D(2026, 12, 31))
    assert repos.daily_counts.series("chicago", "robbery", *window) == rows

    # Late-filed reports revise a day upward.
    repos.daily_counts.upsert([DailyCount("chicago", D(2026, 11, 20), "robbery", 8)])
    assert [r.count for r in repos.daily_counts.series("chicago", "robbery", *window)] == [4, 8, 6]


def test_daily_counts_duplicate_keys_in_batch_last_wins(repos: Repositories) -> None:
    seed_cities(repos, "chicago")
    key = ("chicago", D(2026, 11, 19), "robbery")
    repos.daily_counts.upsert([DailyCount(*key, 1), DailyCount(*key, 2), DailyCount(*key, 3)])
    assert repos.daily_counts.series("chicago", "robbery", key[1], key[1])[0].count == 3


def test_daily_counts_panel_and_last_date(repos: Repositories) -> None:
    seed_cities(repos, "austin", "chicago", "seattle")
    start = D(2026, 11, 18)
    repos.daily_counts.upsert(
        days("seattle", "all_total", start, [1, 2, 3])
        + days("austin", "all_total", start, [4, 5])
        + days("chicago", "all_total", start, [6])
        + days("chicago", "robbery", start, [9, 9, 9, 9])
    )
    panel = repos.daily_counts.panel("all_total", start, D(2026, 11, 19))
    assert [(r.city_slug, r.date.day) for r in panel] == [
        ("austin", 18),
        ("austin", 19),
        ("chicago", 18),
        ("seattle", 18),
        ("seattle", 19),
    ]
    only = repos.daily_counts.panel("all_total", start, D(2026, 12, 1), ["seattle"])
    assert {r.city_slug for r in only} == {"seattle"}
    assert repos.daily_counts.panel("all_total", start, D(2026, 12, 1), []) == []

    assert repos.daily_counts.last_date("chicago") == D(2026, 11, 21)
    assert repos.daily_counts.last_date("nowhere") is None


def test_daily_counts_reject_negative(repos: Repositories) -> None:
    seed_cities(repos, "chicago")
    with pytest.raises(RepoError):
        repos.daily_counts.upsert([DailyCount("chicago", D(2026, 11, 19), "robbery", -1)])


def test_daily_counts_empty_upsert(repos: Repositories) -> None:
    assert repos.daily_counts.upsert([]) == 0


# --------------------------------------------------------------------------------------
# freshness
# --------------------------------------------------------------------------------------


def fresh(source: str, slug: str | None, at: dt.datetime, **kw: Any) -> FreshnessRecord:
    base: dict[str, Any] = {
        "source": source,
        "city_slug": slug,
        "last_occurrence_date": D(2026, 11, 30),
        "rows": 100,
        "status": "ok",
        "checked_at": at,
    }
    return FreshnessRecord(**{**base, **kw})


def test_freshness_latest(repos: Repositories) -> None:
    seed_cities(repos, "austin", "chicago")
    old = fresh("city_portal", "chicago", T0)
    new = fresh("city_portal", "chicago", T0 + dt.timedelta(days=1), rows=7, unmapped=2)
    failed = fresh("city_portal", "austin", T0, status="error", error="HTTP 503", rows=0)
    rtci = fresh("rtci", None, T0, last_occurrence_date=None)
    for r in (new, old, failed, rtci):
        repos.freshness.record(r)

    assert repos.freshness.latest("city_portal", "chicago") == new
    assert repos.freshness.latest("rtci", None) == rtci
    assert repos.freshness.latest("rtci", "chicago") is None
    assert repos.freshness.latest_all() == [failed, new, rtci]


def test_freshness_tie_later_record_wins(repos: Repositories) -> None:
    seed_cities(repos, "chicago")
    first = fresh("city_portal", "chicago", T0, rows=1)
    second = fresh("city_portal", "chicago", T0, rows=2)
    repos.freshness.record(first)
    repos.freshness.record(second)
    assert repos.freshness.latest("city_portal", "chicago") == second
    assert repos.freshness.latest_all() == [second]


# --------------------------------------------------------------------------------------
# trends
# --------------------------------------------------------------------------------------


def test_trends_upsert_get_last_fetched(repos: Repositories) -> None:
    assert repos.trends.last_fetched("GTA6") is None
    rows = [
        TrendsRecord("GTA6", "post", "TX", 74, T0),
        TrendsRecord("GTA6", "post", "WY", None, T0),  # no data stays null, never 0
        TrendsRecord("GTA6", "pre", "TX", 61, T0),
        TrendsRecord("GTAV", "post", "TX", 80, T0 - dt.timedelta(days=4000)),
    ]
    assert repos.trends.upsert(rows) == 4
    assert repos.trends.get("GTA6", "post") == rows[:2]
    later = T0 + dt.timedelta(days=7)
    repos.trends.upsert([TrendsRecord("GTA6", "post", "TX", 70, later)])
    assert repos.trends.get("GTA6", "post")[0].interest == 70
    assert repos.trends.last_fetched("GTA6") == later
    assert repos.trends.upsert([]) == 0


# --------------------------------------------------------------------------------------
# runs and results
# --------------------------------------------------------------------------------------


def run(run_id: str, at: dt.datetime, status: str = "running") -> RunRecord:
    return RunRecord(run_id, at, status, git_sha="abc123", config_hash="sha256:x")  # type: ignore[arg-type]


def test_runs_lifecycle(repos: Repositories) -> None:
    assert repos.runs.latest() is None
    repos.runs.start(run("r1", T0))
    repos.runs.start(run("r2", T0 + dt.timedelta(days=1)))
    with pytest.raises(RepoError):
        repos.runs.start(run("r1", T0))

    done = T0 + dt.timedelta(hours=1)
    repos.runs.finish("r1", status="succeeded", finished_at=done)
    repos.runs.finish("r2", status="failed", finished_at=done, error="model A failed")
    with pytest.raises(RepoError):
        repos.runs.finish("nope", status="failed", finished_at=done)

    r1 = repos.runs.get("r1")
    assert r1 is not None
    assert (r1.status, r1.finished_at, r1.error) == ("succeeded", done, None)
    latest = repos.runs.latest()
    assert latest is not None
    assert latest.run_id == "r2"
    good = repos.runs.latest("succeeded")
    assert good is not None
    assert good.run_id == "r1"
    assert repos.runs.get("missing") is None


def result(
    scope: str, offense: str, model: str, run_id: str = "r1", **payload: Any
) -> ResultRecord:
    return ResultRecord(run_id, "GTA6", scope, offense, model, dict(payload))


def test_results_save_get_list(repos: Repositories) -> None:
    repos.runs.start(run("r1", T0))
    nested = {"effect_pct": -1.2, "interval": [-3.8, 1.5], "series": [{"d": "2026-11-19"}]}
    rows = [
        result("national", "all_total", "bsts", **nested),
        result("chicago", "robbery", "its", level_pct=0.4),
        result("chicago", "robbery", "bsts", effect_pct=2.0),
        result("austin", "all_total", "bsts", effect_pct=5.4),
    ]
    assert repos.results.save(rows) == 4
    assert repos.results.get("r1", "GTA6", "national", "all_total", "bsts") == rows[0]
    assert repos.results.get("r1", "GTAV", "national", "all_total", "bsts") is None

    listed = repos.results.list("r1", "GTA6")
    assert [(r.scope, r.offense, r.model) for r in listed] == [
        ("austin", "all_total", "bsts"),
        ("chicago", "robbery", "bsts"),
        ("chicago", "robbery", "its"),
        ("national", "all_total", "bsts"),
    ]
    assert len(repos.results.list("r1", "GTA6", model="bsts")) == 3
    assert len(repos.results.list("r1", "GTA6", scope="chicago")) == 2
    assert repos.results.list("r1", "GTAV") == []


def test_results_upsert_and_isolation(repos: Repositories) -> None:
    repos.runs.start(run("r1", T0))
    original = result("national", "all_total", "bsts", effect_pct=-1.0)
    repos.results.save([original])
    original.payload["effect_pct"] = 99.0  # caller mutates its own dict afterwards
    got = repos.results.get("r1", "GTA6", "national", "all_total", "bsts")
    assert got is not None
    assert got.payload == {"effect_pct": -1.0}

    repos.results.save([result("national", "all_total", "bsts", effect_pct=-2.0)])
    got = repos.results.get("r1", "GTA6", "national", "all_total", "bsts")
    assert got is not None
    assert got.payload == {"effect_pct": -2.0}
    assert repos.results.save([]) == 0


def test_results_require_known_run(repos: Repositories) -> None:
    with pytest.raises(RepoError):
        repos.results.save([result("national", "all_total", "bsts", run_id="ghost")])


# --------------------------------------------------------------------------------------
# AI summaries and usage
# --------------------------------------------------------------------------------------


def test_ai_summary_cache(repos: Repositories) -> None:
    assert repos.ai_summaries.get("k" * 64) is None
    rec = AiSummaryRecord("k" * 64, "small-model", "No detectable change.", T0)
    repos.ai_summaries.put(rec)
    assert repos.ai_summaries.get("k" * 64) == rec
    newer = AiSummaryRecord("k" * 64, "small-model", "Updated text.", T0 + dt.timedelta(days=1))
    repos.ai_summaries.put(newer)
    assert repos.ai_summaries.get("k" * 64) == newer


def test_ai_usage_month_to_date(repos: Repositories) -> None:
    repos.runs.start(run("r1", T0))
    now = dt.datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    for at, cost in [
        (dt.datetime(2026, 11, 30, 23, 59, tzinfo=UTC), 0.30),  # previous month
        (dt.datetime(2026, 12, 1, 0, 0, tzinfo=UTC), 0.01),  # first instant of the month
        (dt.datetime(2026, 12, 10, tzinfo=UTC), 0.02),
        (now, 0.04),  # exactly now counts
        (dt.datetime(2026, 12, 20, tzinfo=UTC), 1.00),  # future
    ]:
        repos.ai_usage.record(AiUsageRecord("r1", 1000, 200, cost, at))
    assert repos.ai_usage.month_to_date(now) == pytest.approx(0.07)
    start, end = month_bounds(now)
    assert repos.ai_usage.cost_between(start, end) == pytest.approx(1.07)
    assert repos.ai_usage.cost_between(end, end + dt.timedelta(days=1)) == 0.0


def test_month_bounds_december_rollover() -> None:
    start, end = month_bounds(dt.datetime(2026, 12, 31, 23, 0, tzinfo=UTC))
    assert start == dt.datetime(2026, 12, 1, tzinfo=UTC)
    assert end == dt.datetime(2027, 1, 1, tzinfo=UTC)


# --------------------------------------------------------------------------------------
# national sources (Prompt 7)
# --------------------------------------------------------------------------------------


def test_rtci_upsert_series_latest(repos: Repositories) -> None:
    from gta6fx.db.records import RtciMonthlyRecord

    assert repos.rtci.latest_month() is None
    assert repos.rtci.last_fetched() is None
    rows = [RtciMonthlyRecord(D(2026, m, 1), "robbery", 100.0 + m, T0, 588) for m in (9, 7, 8)]
    assert repos.rtci.upsert(rows) == 3
    assert repos.rtci.upsert([]) == 0
    got = repos.rtci.series("robbery", D(2026, 8, 1), D(2026, 9, 1))
    assert [(r.month, r.count) for r in got] == [(D(2026, 8, 1), 108.0), (D(2026, 9, 1), 109.0)]
    assert got[0].n_agencies == 588
    later = T0 + dt.timedelta(days=30)
    repos.rtci.upsert([RtciMonthlyRecord(D(2026, 9, 1), "robbery", 110.0, later, None)])
    assert repos.rtci.series("robbery", D(2026, 9, 1), D(2026, 9, 1))[0].count == 110.0
    assert repos.rtci.latest_month() == D(2026, 9, 1)
    assert repos.rtci.last_fetched() == later
    assert repos.rtci.series("homicide", D(2026, 1, 1), D(2026, 12, 1)) == []


def test_fbi_upsert_list_and_city_link(repos: Repositories) -> None:
    from gta6fx.db.records import FbiAnnualRecord

    seed_cities(repos, "chicago")
    rows = [
        FbiAnnualRecord("ILCPD0000", 2024, "robbery", 7000, T0, "chicago"),
        FbiAnnualRecord("ILCPD0000", 2023, "robbery", 8000, T0, "chicago"),
        FbiAnnualRecord("XX0000000", 2024, "robbery", 5, T0, None),
    ]
    assert repos.fbi.upsert(rows) == 3
    assert [(r.year, r.count) for r in repos.fbi.list(city_slug="chicago")] == [
        (2023, 8000),
        (2024, 7000),
    ]
    assert [r.ori for r in repos.fbi.list()] == ["ILCPD0000", "ILCPD0000", "XX0000000"]
    repos.fbi.upsert([FbiAnnualRecord("ILCPD0000", 2024, "robbery", 7100, T0, "chicago")])
    assert repos.fbi.list(city_slug="chicago")[1].count == 7100
    with pytest.raises(RepoError):
        repos.fbi.upsert([FbiAnnualRecord("ILCPD0000", 2024, "robbery", 1, T0, "nowhere")])
    with pytest.raises(RepoError):
        repos.fbi.upsert([FbiAnnualRecord("ILCPD0000", 2024, "robbery", -1, T0, "chicago")])


def test_states_upsert_get_list(repos: Repositories) -> None:
    from gta6fx.db.records import StateRecord

    assert repos.states.list() == []
    repos.states.upsert(
        [
            StateRecord("IL", "17", "Illinois", 12_719_141, 2025),
            StateRecord("DC", "11", "District of Columbia", 693_645, 2025),
        ]
    )
    assert [s.abbr for s in repos.states.list()] == ["DC", "IL"]
    repos.states.upsert([StateRecord("IL", "17", "Illinois", 12_800_000, 2026)])
    il = repos.states.get("IL")
    assert il is not None
    assert (il.population, il.population_year) == (12_800_000, 2026)
    assert repos.states.get("ZZ") is None
    with pytest.raises(RepoError):
        repos.states.upsert([StateRecord("XX", "17", "Duplicate", None, None)])
