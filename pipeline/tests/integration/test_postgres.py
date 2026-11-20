"""Postgres-only checks: migrations, schema drift, constraints, bulk performance."""

import datetime as dt
import time

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from typer.testing import CliRunner

from gta6fx.cli import app
from gta6fx.db import migrate
from gta6fx.db.models import Base
from gta6fx.db.postgres import make_engine, postgres_repos
from gta6fx.db.records import CityRecord, DailyCount
from gta6fx_contracts import OffenseGroup

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    "cities",
    "offense_mappings",
    "daily_counts",
    "source_freshness",
    "rtci_monthly",
    "fbi_annual",
    "trends_state",
    "states",
    "model_runs",
    "model_results",
    "ai_summaries",
    "ai_usage",
}


def _tables(url: str) -> set[str]:
    engine = make_engine(url)
    try:
        return set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()


def test_migrations_upgrade_downgrade_cleanly(make_temp_db: object) -> None:
    url: str = make_temp_db()  # type: ignore[operator]
    assert migrate.current_revision(url) is None

    migrate.upgrade(url)
    assert migrate.current_revision(url) == migrate.head_revision()
    assert _tables(url) == EXPECTED_TABLES

    migrate.downgrade(url, "base")
    assert migrate.current_revision(url) is None
    assert _tables(url) == set()

    migrate.upgrade(url)  # and back up again
    assert _tables(url) == EXPECTED_TABLES


def test_models_match_migrations(pg_engine: Engine) -> None:
    """Autogenerate finds nothing to do: ORM models and migrations agree."""
    with pg_engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn, opts={"compare_type": True, "compare_server_default": True}
        )
        assert compare_metadata(ctx, Base.metadata) == []


def test_daily_counts_indexes(pg_engine: Engine) -> None:
    insp = inspect(pg_engine)
    assert insp.get_pk_constraint("daily_counts")["constrained_columns"] == [
        "city_slug",
        "date",
        "offense_group",
    ]
    indexes = {tuple(ix["column_names"]) for ix in insp.get_indexes("daily_counts")}
    assert ("offense_group", "date") in indexes


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO daily_counts (city_slug, date, offense_group, count) "
        "VALUES ('chicago', '2026-11-19', 'carjacking', 1)",
        "INSERT INTO daily_counts (city_slug, date, offense_group, count) "
        "VALUES ('nowhere', '2026-11-19', 'robbery', 1)",
        'INSERT INTO trends_state (game, "window", state, interest, fetched_at) '
        "VALUES ('GTA6', 'post', 'TX', 140, now())",
        "INSERT INTO model_runs (run_id, started_at, status) VALUES ('r', now(), 'paused')",
    ],
    ids=["unknown-offense", "unknown-city-fk", "interest-range", "run-status"],
)
def test_constraints_reject_bad_rows(clean_pg: Engine, sql: str) -> None:
    pg_engine = clean_pg
    postgres_repos(pg_engine).cities.upsert(
        [CityRecord("chicago", "Chicago", "IL", "17", 41.9, -87.6, "socrata")]
    )
    with pytest.raises(IntegrityError), pg_engine.begin() as conn:
        conn.execute(text(sql))


def test_bulk_upsert_100k_is_fast_and_idempotent(clean_pg: Engine) -> None:
    pg_engine = clean_pg
    repos = postgres_repos(pg_engine)
    slugs = [f"city-{i:02d}" for i in range(10)]
    repos.cities.upsert(CityRecord(s, s, "IL", "17", 41.9, -87.6, "socrata") for s in slugs)
    offenses = [o.value for o in OffenseGroup]  # 9 groups
    start = dt.date(2021, 7, 1)
    n_days = 1112  # 10 cities x 9 offenses x 1112 days = 100,080 rows
    rows = [
        DailyCount(s, start + dt.timedelta(days=d), o, (d * 7 + i) % 40)
        for s in slugs
        for i, o in enumerate(offenses)
        for d in range(n_days)
    ]
    assert len(rows) >= 100_000

    t0 = time.perf_counter()
    assert repos.daily_counts.upsert(rows) == len(rows)
    first = time.perf_counter() - t0

    def snapshot() -> tuple[int, int, object]:
        with pg_engine.connect() as conn:
            return tuple(  # type: ignore[return-value]
                conn.execute(
                    text("SELECT count(*), sum(count), max(ingested_at) FROM daily_counts")
                ).one()
            )

    before = snapshot()
    t0 = time.perf_counter()
    repos.daily_counts.upsert(rows)
    second = time.perf_counter() - t0
    after = snapshot()

    assert before[0] == len(rows)
    assert after == before, "re-running an identical batch must not change any row"
    assert first < 10, f"first upsert took {first:.1f}s"
    assert second < 10, f"second upsert took {second:.1f}s"


def test_cli_db_upgrade_and_current(make_temp_db: object) -> None:
    url: str = make_temp_db()  # type: ignore[operator]
    runner = CliRunner()
    behind = runner.invoke(app, ["db", "current", "--database-url", url])
    assert behind.exit_code == 0
    assert "behind head" in behind.output

    up = runner.invoke(app, ["db", "upgrade", "--database-url", url])
    assert up.exit_code == 0, up.output
    current = runner.invoke(app, ["db", "current", "--database-url", url])
    assert "up to date" in current.output
