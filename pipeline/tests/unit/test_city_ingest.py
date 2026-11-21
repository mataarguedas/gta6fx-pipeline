"""`ingest cities`: windows, archive, re-pulls, resumable backfill, failure isolation."""

import datetime as dt
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from ingest_helpers import FakeAdapter, Row, ingest_city, verified
from typer.testing import CliRunner

from gta6fx.cli import app
from gta6fx.config.registry import default_offenses
from gta6fx.db.memory import memory_repos
from gta6fx.db.records import DailyCount
from gta6fx.db.repositories import Repositories
from gta6fx.ingest.archive import RawArchive, iter_months, month_end
from gta6fx.ingest.base import RAW_SCHEMA, make_batch
from gta6fx.ingest.city_ingest import (
    FRESHNESS_SOURCE,
    CityIngestResult,
    IngestOptions,
    IngestSummary,
    included_cities,
    ingest_cities,
    load_packaged_verified,
    plan_window,
)
from gta6fx.ingest.http import HttpRetryError

D = dt.date
TODAY = D(2026, 11, 20)
NOW = dt.datetime(2026, 11, 20, 9, 0, tzinfo=dt.UTC)


def run(
    repos: Repositories,
    archive: RawArchive,
    adapters: dict[str, FakeAdapter],
    *,
    gtav: bool = False,
    **opts: object,
) -> IngestSummary:
    cities = [ingest_city(slug) for slug in adapters]
    return ingest_cities(
        [(c, verified(c, gtav=gtav)) for c in cities],
        adapter_for=lambda c: adapters[c.slug],
        archive=archive,
        cities_repo=repos.cities,
        counts_repo=repos.daily_counts,
        freshness_repo=repos.freshness,
        offenses=default_offenses(),
        opts=IngestOptions(**{"today": TODAY, **opts}),  # type: ignore[arg-type]
        now=lambda: NOW,
    )


def series(
    repos: Repositories, slug: str, group: str, start: dt.date, end: dt.date
) -> dict[dt.date, int]:
    return {r.date: r.count for r in repos.daily_counts.series(slug, group, start, end)}


@pytest.fixture
def archive(tmp_path: Path) -> RawArchive:
    return RawArchive(tmp_path / "raw")


# ---------------------------------------------------------------- months + archive


def test_month_helpers() -> None:
    assert month_end(D(2024, 2, 10)) == D(2024, 2, 29)
    assert month_end(D(2026, 12, 3)) == D(2026, 12, 31)
    assert list(iter_months(D(2026, 11, 20), D(2027, 1, 2))) == [
        D(2026, 11, 1),
        D(2026, 12, 1),
        D(2027, 1, 1),
    ]


def test_archive_layout_roundtrip_and_atomic_replace(archive: RawArchive) -> None:
    m = D(2026, 3, 1)
    assert archive.path("chicago", m) == archive.root / "chicago" / "2026" / "03.parquet"
    archive.write_month(
        "chicago", m, make_batch(["a", "b"], [D(2026, 3, 1), D(2026, 3, 4)], ["X", "Y"])
    )
    assert archive.read_month("chicago", m).num_rows == 2
    assert archive.max_date("chicago", m) == D(2026, 3, 4)
    assert pq.read_metadata(archive.path("chicago", m)).row_group(0).column(0).compression == "ZSTD"

    archive.write_month("chicago", m, make_batch(["c"], [D(2026, 3, 2)], ["Z"]))
    assert archive.read_month("chicago", m).column("source_id").to_pylist() == ["c"]
    assert [p.name for p in archive.path("chicago", m).parent.iterdir()] == [
        "03.parquet"
    ]  # no temp files
    assert archive.months("chicago") == [m]


def test_archive_empty_month(archive: RawArchive) -> None:
    m = D(2026, 3, 1)
    archive.write_month("x", m, RAW_SCHEMA.empty_table())
    assert archive.exists("x", m)
    assert archive.max_date("x", m) is None


# ---------------------------------------------------------------- windows


def test_incremental_window_rewinds_60_days_to_month_start() -> None:
    c = ingest_city()
    opts = IngestOptions(today=TODAY)
    assert plan_window(c, False, opts, D(2026, 11, 15)) == (D(2026, 9, 1), TODAY)  # 09-16 -> 09-01
    assert plan_window(c, False, opts, None) == (
        D(2026, 9, 1),
        TODAY,
    )  # nothing yet: re-pull window
    since = IngestOptions(today=TODAY, since=D(2026, 6, 17))
    assert plan_window(c, False, since, D(2026, 11, 15)) == (D(2026, 6, 1), TODAY)


def test_backfill_window() -> None:
    c = ingest_city(history_start="2019-03-15")
    opts = IngestOptions(today=TODAY, mode="backfill")
    assert plan_window(c, False, opts, None) == (D(2019, 3, 15), TODAY)
    assert plan_window(c, True, opts, None) == (D(2011, 1, 1), TODAY)  # GTA V eligible


def test_until_caps_the_window() -> None:
    c = ingest_city(history_start="2019-03-15")
    gtav = IngestOptions(today=TODAY, mode="backfill", until=D(2013, 12, 31))
    assert plan_window(c, True, gtav, None) == (D(2011, 1, 1), D(2013, 12, 31))
    later = IngestOptions(today=TODAY, until=D(2030, 1, 1))  # never past today
    assert plan_window(c, False, later, None)[1] == TODAY


# ---------------------------------------------------------------- end to end (in memory)


def test_incremental_ingest_end_to_end(archive: RawArchive) -> None:
    repos = memory_repos()
    rows: list[Row] = [
        ("1", D(2026, 10, 2), "ROB"),
        ("1", D(2026, 10, 2), "ROB"),  # paging overlap
        ("2", D(2026, 10, 2), "THEFT"),
        ("3", D(2026, 11, 14), "HOM"),
        ("4", D(2026, 11, 14), "GRAFFITI"),  # unmapped
    ]
    summary = run(repos, archive, {"testville": FakeAdapter(rows)}, since=D(2026, 10, 1))
    (res,) = summary.results
    assert res.ok
    assert res.status == "ok"
    assert (res.start, res.end) == (D(2026, 10, 1), TODAY)
    assert res.months_fetched == 2
    assert res.rows == 5
    assert res.duplicates == 1
    assert res.unmapped == 1
    assert res.last_occurrence == D(2026, 11, 14)

    rob = series(repos, "testville", "robbery", D(2026, 10, 1), TODAY)
    assert rob[D(2026, 10, 2)] == 1
    assert rob[D(2026, 10, 1)] == 0
    # explicit zeros up to the latest occurrence, nothing after it (reporting lag != zero)
    assert max(rob) == D(2026, 11, 14)
    assert len(rob) == 31 + 14
    assert series(repos, "testville", "all_total", D(2026, 10, 2), D(2026, 10, 2)) == {
        D(2026, 10, 2): 2
    }
    assert repos.daily_counts.series("testville", "burglary", D(2026, 1, 1), TODAY) == []

    assert archive.months("testville") == [D(2026, 10, 1), D(2026, 11, 1)]
    city = repos.cities.get("testville")
    assert city is not None
    assert city.included

    fresh = repos.freshness.latest(FRESHNESS_SOURCE, "testville")
    assert fresh is not None
    assert (fresh.status, fresh.rows, fresh.unmapped, fresh.last_occurrence_date) == (
        "ok",
        5,
        1,
        D(2026, 11, 14),
    )


def test_rerun_is_idempotent(archive: RawArchive) -> None:
    repos = memory_repos()
    adapter = FakeAdapter([("1", D(2026, 11, 3), "ROB"), ("2", D(2026, 11, 3), "ASLT")])
    run(repos, archive, {"testville": adapter})
    first = repos.daily_counts.panel("all_total", D(2026, 1, 1), TODAY)
    run(repos, archive, {"testville": adapter})
    assert repos.daily_counts.panel("all_total", D(2026, 1, 1), TODAY) == first


def test_repull_replaces_month_with_revised_data(archive: RawArchive) -> None:
    repos = memory_repos()
    adapter = FakeAdapter(
        [("1", D(2026, 10, 5), "ROB"), ("2", D(2026, 10, 5), "ROB"), ("9", D(2026, 11, 10), "HOM")]
    )
    run(repos, archive, {"testville": adapter})
    assert (
        series(repos, "testville", "robbery", D(2026, 10, 5), D(2026, 10, 5))[D(2026, 10, 5)] == 2
    )

    # Police revise: #1 reclassified to assault, #2 withdrawn, late-filed #3 appears.
    adapter.rows = [
        ("1", D(2026, 10, 5), "ASLT"),
        ("3", D(2026, 10, 7), "ROB"),
        ("9", D(2026, 11, 10), "HOM"),
    ]
    run(repos, archive, {"testville": adapter})
    rob = series(repos, "testville", "robbery", D(2026, 10, 1), D(2026, 10, 31))
    assert rob[D(2026, 10, 5)] == 0
    assert rob[D(2026, 10, 7)] == 1
    aslt = series(repos, "testville", "aggravated_assault", D(2026, 10, 5), D(2026, 10, 5))
    assert aslt[D(2026, 10, 5)] == 1
    assert (
        archive.read_month("testville", D(2026, 10, 1)).num_rows == 2
    )  # file replaced, not appended


def test_backfill_is_resumable_and_skips_archived_months(archive: RawArchive) -> None:
    repos = memory_repos()
    rows: list[Row] = [("a", D(2026, 1, 15), "ROB"), ("b", D(2026, 11, 2), "ROB")]
    adapter = FakeAdapter(rows)
    run(repos, archive, {"testville": adapter}, mode="backfill", since=D(2026, 1, 1))
    assert len(adapter.calls) == 11

    adapter.calls.clear()
    run(repos, archive, {"testville": adapter}, mode="backfill", since=D(2026, 1, 1))
    # Jan..Aug are archived and outside the re-pull window: only Sep..Nov are fetched again
    assert [c[0] for c in adapter.calls] == [D(2026, 9, 1), D(2026, 10, 1), D(2026, 11, 1)]
    # skipped months are still aggregated from the archive
    assert (
        series(repos, "testville", "robbery", D(2026, 1, 15), D(2026, 1, 15))[D(2026, 1, 15)] == 1
    )


def test_backfill_resumes_after_a_crash(archive: RawArchive) -> None:
    repos = memory_repos()

    class Flaky(FakeAdapter):
        def fetch(self, city, start, end, stats=None):  # type: ignore[no-untyped-def]
            if start == D(2026, 4, 1) and not getattr(self, "recovered", False):
                raise HttpRetryError(url="https://x.example", status=503, attempts=6)
            return super().fetch(city, start, end, stats)

    adapter = Flaky([("a", D(2026, 2, 3), "ROB"), ("b", D(2026, 11, 2), "ROB")])
    s1 = run(repos, archive, {"testville": adapter}, mode="backfill", since=D(2026, 1, 1))
    assert not s1.results[0].ok
    assert archive.months("testville") == [D(2026, 1, 1), D(2026, 2, 1), D(2026, 3, 1)]

    adapter.recovered = True  # type: ignore[attr-defined]
    adapter.calls.clear()
    s2 = run(repos, archive, {"testville": adapter}, mode="backfill", since=D(2026, 1, 1))
    assert s2.results[0].ok
    assert s2.results[0].months_skipped == 3
    assert D(2026, 1, 1) not in [c[0] for c in adapter.calls]
    assert series(repos, "testville", "robbery", D(2026, 2, 3), D(2026, 2, 3))[D(2026, 2, 3)] == 1


def test_failure_is_isolated_and_recorded(archive: RawArchive) -> None:
    repos = memory_repos()
    adapters = {
        "good": FakeAdapter([("1", D(2026, 11, 12), "ROB")]),
        "bad": FakeAdapter(fail=HttpRetryError(url="https://bad.example", status=503, attempts=6)),
    }
    summary = run(repos, archive, adapters)
    by = {r.slug: r for r in summary.results}
    assert by["good"].ok
    assert not by["bad"].ok
    assert repos.daily_counts.last_date("good") == D(2026, 11, 12)

    bad = repos.freshness.latest(FRESHNESS_SOURCE, "bad")
    assert bad is not None
    assert bad.status == "error"
    assert bad.error is not None
    assert "HttpRetryError" in bad.error
    assert summary.failure_share == 0.5
    assert summary.exit_code == 1


def test_error_keeps_last_known_occurrence(archive: RawArchive) -> None:
    repos = memory_repos()
    adapter = FakeAdapter([("1", D(2026, 11, 12), "ROB")])
    run(repos, archive, {"testville": adapter})
    adapter.fail = RuntimeError("portal down")
    run(repos, archive, {"testville": adapter})
    fresh = repos.freshness.latest(FRESHNESS_SOURCE, "testville")
    assert fresh is not None
    assert fresh.status == "error"
    assert fresh.last_occurrence_date == D(2026, 11, 12)


def test_stale_city(archive: RawArchive) -> None:
    repos = memory_repos()
    summary = run(repos, archive, {"testville": FakeAdapter([("1", D(2026, 10, 1), "ROB")])})
    assert summary.results[0].status == "stale"
    assert summary.exit_code == 0


@pytest.mark.parametrize(("n_ok", "n_bad", "code"), [(10, 0, 0), (7, 3, 0), (6, 4, 1), (0, 1, 1)])
def test_exit_code_threshold(n_ok: int, n_bad: int, code: int) -> None:
    results = [CityIngestResult(slug=f"c{i}", ok=True) for i in range(n_ok)]
    results += [CityIngestResult(slug=f"x{i}", ok=False) for i in range(n_bad)]
    assert IngestSummary(results).exit_code == code


# ---------------------------------------------------------------- privacy


def test_privacy_only_aggregates_reach_storage(archive: RawArchive) -> None:
    repos = memory_repos()
    secret_ids = ["CASE-SECRET-001", "CASE-SECRET-002"]
    adapter = FakeAdapter(
        [(secret_ids[0], D(2026, 11, 3), "ROB"), (secret_ids[1], D(2026, 11, 3), "THEFT OF BIKE")]
    )
    run(repos, archive, {"testville": adapter})

    stored = repos.daily_counts.panel("robbery", D(2026, 1, 1), TODAY)
    assert stored
    assert all(type(r) is DailyCount for r in stored)
    dump = repr(vars(repos.daily_counts)) + repr(vars(repos.freshness)) + repr(vars(repos.cities))
    for s in [*secret_ids, "THEFT OF BIKE"]:
        assert s not in dump
    # the raw archive holds only the three normalized columns (no addresses / coordinates)
    assert archive.read_month("testville", D(2026, 11, 1)).schema == RAW_SCHEMA


# ---------------------------------------------------------------- config + CLI


def test_included_cities_from_packaged_verified_file() -> None:
    from gta6fx.config.registry import default_cities

    verified_file = load_packaged_verified()
    targets = included_cities(default_cities(), verified_file)
    assert [c.slug for c, _ in targets] == verified_file.included_slugs
    assert all(c.status == "verified" for c, _ in targets)
    with pytest.raises(KeyError, match="not an included city"):
        included_cities(default_cities(), verified_file, ["los-angeles"])


def test_cli_rejects_unknown_city() -> None:
    result = CliRunner().invoke(app, ["ingest", "cities", "--city", "atlantis"])
    assert result.exit_code == 2
    assert "not an included city" in result.output


def test_bounded_historical_pull_skips_freshness(archive: RawArchive) -> None:
    """A GTA V-window backfill (``until`` < today) stores counts but no freshness row, so
    the live analysis does not see the city as stale."""
    repos = memory_repos()
    rows: list[Row] = [("a1", D(2013, 9, 20), "ROB")]
    summary = run(
        repos, archive, {"testville": FakeAdapter(rows)}, gtav=True, mode="backfill",
        since=D(2013, 9, 1), until=D(2013, 9, 30),
    )  # fmt: skip
    (res,) = summary.results
    assert res.ok
    assert (res.start, res.end) == (D(2013, 9, 1), D(2013, 9, 30))
    assert series(repos, "testville", "robbery", D(2013, 9, 20), D(2013, 9, 20)) == {
        D(2013, 9, 20): 1
    }
    assert repos.freshness.latest(FRESHNESS_SOURCE, "testville") is None
