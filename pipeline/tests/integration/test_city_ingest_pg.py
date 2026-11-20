"""End-to-end `ingest cities` into Postgres with fake adapters (PRD §4.4, §9)."""

import datetime as dt
from pathlib import Path

import pytest
from ingest_helpers import FakeAdapter, ingest_city, verified
from sqlalchemy import Engine, inspect, text

from gta6fx.config.registry import default_offenses
from gta6fx.db.postgres import postgres_repos
from gta6fx.ingest.archive import RawArchive
from gta6fx.ingest.city_ingest import FRESHNESS_SOURCE, IngestOptions, ingest_cities
from gta6fx.ingest.http import HttpRetryError

pytestmark = pytest.mark.integration

D = dt.date
TODAY = D(2026, 11, 20)
SECRET_IDS = ["ALPHA-INCIDENT-7731", "BRAVO-INCIDENT-4410", "CHARLIE-INCIDENT-0099"]


def _adapters(fail_second: bool = False) -> dict[str, FakeAdapter]:
    return {
        "alpha": FakeAdapter(
            [
                (SECRET_IDS[0], D(2026, 10, 3), "ROB"),
                (SECRET_IDS[0], D(2026, 10, 3), "ROB"),
                (SECRET_IDS[1], D(2026, 10, 3), "THEFT FROM VEHICLE"),
                (None, D(2026, 11, 12), "HOM"),
                ("x-1", D(2026, 11, 12), "VANDALISM"),
            ]
        ),
        "bravo": FakeAdapter(
            [(SECRET_IDS[2], D(2026, 11, 2), "ASLT")],
            fail=HttpRetryError(url="https://bravo.example", status=503, attempts=6)
            if fail_second
            else None,
        ),
    }


def _run(engine: Engine, raw: Path, adapters: dict[str, FakeAdapter]):  # type: ignore[no-untyped-def]
    repos = postgres_repos(engine)
    cities = [ingest_city(slug) for slug in adapters]
    return repos, ingest_cities(
        [(c, verified(c)) for c in cities],
        adapter_for=lambda c: adapters[c.slug],
        archive=RawArchive(raw),
        cities_repo=repos.cities,
        counts_repo=repos.daily_counts,
        freshness_repo=repos.freshness,
        offenses=default_offenses(),
        opts=IngestOptions(today=TODAY),
    )


def _all_counts(engine: Engine) -> list[tuple[object, ...]]:
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                text(
                    "SELECT city_slug, date, offense_group, count FROM daily_counts "
                    "ORDER BY 1, 2, 3"
                )
            )
        ]


def test_end_to_end_and_idempotent(clean_pg: Engine, tmp_path: Path) -> None:
    repos, summary = _run(clean_pg, tmp_path, _adapters())
    assert [r.ok for r in summary.results] == [True, True]
    first = _all_counts(clean_pg)
    assert first

    rob = repos.daily_counts.series("alpha", "robbery", D(2026, 10, 3), D(2026, 10, 3))
    assert [r.count for r in rob] == [1]  # duplicate row counted once
    tot = repos.daily_counts.series("alpha", "all_total", D(2026, 10, 1), D(2026, 11, 12))
    assert len(tot) == 31 + 12  # explicit zeros for every day in range
    assert sum(r.count for r in tot) == 3  # vandalism is unmapped and not in totals

    _, again = _run(clean_pg, tmp_path, _adapters())
    assert [r.ok for r in again.results] == [True, True]
    assert _all_counts(clean_pg) == first


def test_failing_city_does_not_block_others(clean_pg: Engine, tmp_path: Path) -> None:
    repos, summary = _run(clean_pg, tmp_path, _adapters(fail_second=True))
    by = {r.slug: r for r in summary.results}
    assert by["alpha"].ok
    assert not by["bravo"].ok
    assert repos.daily_counts.last_date("alpha") == D(2026, 11, 12)
    assert repos.daily_counts.last_date("bravo") is None

    bravo = repos.freshness.latest(FRESHNESS_SOURCE, "bravo")
    assert bravo is not None
    assert bravo.status == "error"
    assert bravo.error is not None
    assert "HttpRetryError" in bravo.error
    alpha = repos.freshness.latest(FRESHNESS_SOURCE, "alpha")
    assert alpha is not None
    assert alpha.status == "ok"
    assert alpha.unmapped == 1


def test_privacy_nothing_incident_level_in_postgres(clean_pg: Engine, tmp_path: Path) -> None:
    _run(clean_pg, tmp_path, _adapters())
    insp = inspect(clean_pg)
    forbidden = {"source_id", "raw_offense", "incident_id", "address", "latitude", "longitude"}
    for table in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns(table)}
        assert not cols & forbidden, table

    with clean_pg.connect() as conn:
        for table in insp.get_table_names():
            dump = conn.execute(text(f'SELECT CAST(t AS text) FROM "{table}" t')).scalars().all()
            blob = "\n".join(dump)
            for needle in [*SECRET_IDS, "THEFT FROM VEHICLE", "VANDALISM"]:
                assert needle not in blob, (table, needle)
