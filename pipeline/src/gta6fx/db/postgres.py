"""Postgres implementations of the repository Protocols (SQLAlchemy 2.0 Core + psycopg 3)."""

from __future__ import annotations

import builtins
import datetime as dt
from collections.abc import Iterable, Sequence
from typing import Any, cast

from sqlalchemy import Engine, create_engine, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from gta6fx.db.models import (
    AiSummaryRow,
    AiUsageRow,
    CityRow,
    DailyCountRow,
    FbiAnnualRow,
    ModelResultRow,
    ModelRunRow,
    OffenseMappingRow,
    RtciMonthlyRow,
    SourceFreshnessRow,
    StateRow,
    TrendsStateRow,
)
from gta6fx.db.records import (
    AiSummaryRecord,
    AiUsageRecord,
    CityRecord,
    DailyCount,
    FbiAnnualRecord,
    FreshnessRecord,
    FreshnessStatusStr,
    OffenseMappingRecord,
    ResultRecord,
    RtciMonthlyRecord,
    RunRecord,
    RunStatus,
    StateRecord,
    TrendsRecord,
    TrendsWindow,
    month_bounds,
)
from gta6fx.db.repositories import RepoError, Repositories


def make_engine(url: str, **kwargs: Any) -> Engine:
    """Engine with UTC sessions so timestamptz values round-trip predictably."""
    return create_engine(
        url,
        pool_pre_ping=True,
        connect_args={"options": "-c timezone=UTC"},
        **kwargs,
    )


# --------------------------------------------------------------------------------------
# cities
# --------------------------------------------------------------------------------------

_CITY_COLS = (
    "slug", "name", "state", "fips", "lat", "lon", "adapter",
    "population", "dataset_ref", "history_start", "included",
)  # fmt: skip


def _city(row: Any) -> CityRecord:
    return CityRecord(**{c: getattr(row, c) for c in _CITY_COLS})


class PgCitiesRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert(self, cities: Iterable[CityRecord]) -> int:
        values = [{c: getattr(city, c) for c in _CITY_COLS} for city in cities]
        if not values:
            return 0
        stmt = pg_insert(CityRow).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=[CityRow.slug],
            set_={c: stmt.excluded[c] for c in _CITY_COLS if c != "slug"},
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)
        return len(values)

    def get(self, slug: str) -> CityRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(CityRow.__table__).where(CityRow.slug == slug)).first()
        return _city(row) if row else None

    def list(self, *, included_only: bool = False) -> builtins.list[CityRecord]:
        stmt = select(CityRow.__table__).order_by(CityRow.slug)
        if included_only:
            stmt = stmt.where(CityRow.included.is_(True))
        with self._engine.connect() as conn:
            return [_city(r) for r in conn.execute(stmt)]

    def replace_offense_mappings(
        self, city_slug: str, mapping_version: str, mappings: Iterable[OffenseMappingRecord]
    ) -> int:
        values = []
        for m in mappings:
            if m.city_slug != city_slug or m.mapping_version != mapping_version:
                raise RepoError("mapping city/version does not match the replaced set")
            values.append(
                {
                    "city_slug": m.city_slug,
                    "source_code": m.source_code,
                    "mapping_version": m.mapping_version,
                    "offense_group": m.offense_group,
                }
            )
        with self._engine.begin() as conn:
            if conn.execute(select(CityRow.slug).where(CityRow.slug == city_slug)).first() is None:
                raise RepoError(f"unknown city {city_slug!r}")
            conn.execute(
                delete(OffenseMappingRow).where(
                    OffenseMappingRow.city_slug == city_slug,
                    OffenseMappingRow.mapping_version == mapping_version,
                )
            )
            if values:
                conn.execute(pg_insert(OffenseMappingRow).values(values))
        return len(values)

    def offense_mappings(
        self, city_slug: str, mapping_version: str | None = None
    ) -> builtins.list[OffenseMappingRecord]:
        t = OffenseMappingRow
        stmt = (
            select(t.city_slug, t.source_code, t.offense_group, t.mapping_version)
            .where(t.city_slug == city_slug)
            .order_by(t.mapping_version, t.source_code)
        )
        if mapping_version is not None:
            stmt = stmt.where(t.mapping_version == mapping_version)
        with self._engine.connect() as conn:
            return [OffenseMappingRecord(*r) for r in conn.execute(stmt)]


# --------------------------------------------------------------------------------------
# daily counts
# --------------------------------------------------------------------------------------

_STAGE_DDL = """
CREATE TEMP TABLE _daily_counts_stage (
    seq bigserial,
    city_slug text NOT NULL,
    date date NOT NULL,
    offense_group text NOT NULL,
    count integer NOT NULL
) ON COMMIT DROP
"""

# Last row wins for duplicate keys within one batch (same as the in-memory repo).
# ingested_at only moves when the count actually changes, so re-runs are no-ops.
_MERGE = """
INSERT INTO daily_counts (city_slug, date, offense_group, count)
SELECT DISTINCT ON (city_slug, date, offense_group) city_slug, date, offense_group, count
FROM _daily_counts_stage
ORDER BY city_slug, date, offense_group, seq DESC
ON CONFLICT (city_slug, date, offense_group) DO UPDATE
SET count = EXCLUDED.count, ingested_at = now()
WHERE daily_counts.count IS DISTINCT FROM EXCLUDED.count
"""


class PgDailyCountsRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert(self, rows: Iterable[DailyCount]) -> int:
        n = 0
        with self._engine.begin() as conn:
            raw = conn.connection.driver_connection
            if raw is None:  # pragma: no cover - defensive
                raise RepoError("no DBAPI connection")
            with raw.cursor() as cur:
                cur.execute(_STAGE_DDL)
                with cur.copy(
                    "COPY _daily_counts_stage (city_slug, date, offense_group, count) FROM STDIN"
                ) as copy:
                    for r in rows:
                        if r.count < 0:
                            raise RepoError("count must be >= 0")
                        copy.write_row((r.city_slug, r.date, r.offense_group, r.count))
                        n += 1
                if n:
                    cur.execute(_MERGE)
        return n

    def series(
        self, city_slug: str, offense_group: str, start: dt.date, end: dt.date
    ) -> builtins.list[DailyCount]:
        t = DailyCountRow
        stmt = (
            select(t.city_slug, t.date, t.offense_group, t.count)
            .where(
                t.city_slug == city_slug,
                t.offense_group == offense_group,
                t.date.between(start, end),
            )
            .order_by(t.date)
        )
        with self._engine.connect() as conn:
            return [DailyCount(*r) for r in conn.execute(stmt)]

    def panel(
        self,
        offense_group: str,
        start: dt.date,
        end: dt.date,
        city_slugs: Sequence[str] | None = None,
    ) -> builtins.list[DailyCount]:
        t = DailyCountRow
        stmt = (
            select(t.city_slug, t.date, t.offense_group, t.count)
            .where(t.offense_group == offense_group, t.date.between(start, end))
            .order_by(t.city_slug, t.date)
        )
        if city_slugs is not None:
            stmt = stmt.where(t.city_slug.in_(list(city_slugs)))
        with self._engine.connect() as conn:
            return [DailyCount(*r) for r in conn.execute(stmt)]

    def last_date(self, city_slug: str) -> dt.date | None:
        stmt = select(func.max(DailyCountRow.date)).where(DailyCountRow.city_slug == city_slug)
        with self._engine.connect() as conn:
            result: dt.date | None = conn.execute(stmt).scalar()
            return result


# --------------------------------------------------------------------------------------
# freshness
# --------------------------------------------------------------------------------------


def _freshness(r: Any) -> FreshnessRecord:
    return FreshnessRecord(
        source=r.source,
        city_slug=r.city_slug,
        last_occurrence_date=r.last_occurrence_date,
        rows=r.rows,
        status=cast(FreshnessStatusStr, r.status),
        checked_at=r.checked_at,
        unmapped=r.unmapped,
        error=r.error,
    )


class PgFreshnessRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, rec: FreshnessRecord) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(SourceFreshnessRow).values(
                    source=rec.source,
                    city_slug=rec.city_slug,
                    last_occurrence_date=rec.last_occurrence_date,
                    rows=rec.rows,
                    unmapped=rec.unmapped,
                    status=rec.status,
                    error=rec.error,
                    checked_at=rec.checked_at,
                )
            )

    def latest(self, source: str, city_slug: str | None) -> FreshnessRecord | None:
        t = SourceFreshnessRow
        stmt = (
            select(t.__table__)
            .where(t.source == source, t.city_slug.is_not_distinct_from(city_slug))
            .order_by(t.checked_at.desc(), t.id.desc())
            .limit(1)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return _freshness(row) if row else None

    def latest_all(self) -> builtins.list[FreshnessRecord]:
        t = SourceFreshnessRow
        stmt = (
            select(t.__table__)
            .ext(distinct_on(t.source, t.city_slug))
            .order_by(t.source, t.city_slug.nulls_first(), t.checked_at.desc(), t.id.desc())
        )
        with self._engine.connect() as conn:
            return [_freshness(r) for r in conn.execute(stmt)]


# --------------------------------------------------------------------------------------
# trends
# --------------------------------------------------------------------------------------


class PgTrendsRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert(self, rows: Iterable[TrendsRecord]) -> int:
        values = [
            {
                "game": r.game,
                "window": r.window,
                "state": r.state,
                "interest": r.interest,
                "fetched_at": r.fetched_at,
            }
            for r in rows
        ]
        if not values:
            return 0
        stmt = pg_insert(TrendsStateRow).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["game", "window", "state"],
            set_={"interest": stmt.excluded.interest, "fetched_at": stmt.excluded.fetched_at},
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)
        return len(values)

    def get(self, game: str, window: TrendsWindow) -> builtins.list[TrendsRecord]:
        t = TrendsStateRow
        stmt = (
            select(t.game, t.window, t.state, t.interest, t.fetched_at)
            .where(t.game == game, t.window == window)
            .order_by(t.state)
        )
        with self._engine.connect() as conn:
            return [
                TrendsRecord(
                    game=r.game,
                    window=cast(TrendsWindow, r.window),
                    state=r.state,
                    interest=r.interest,
                    fetched_at=r.fetched_at,
                )
                for r in conn.execute(stmt)
            ]

    def last_fetched(self, game: str) -> dt.datetime | None:
        stmt = select(func.max(TrendsStateRow.fetched_at)).where(TrendsStateRow.game == game)
        with self._engine.connect() as conn:
            result: dt.datetime | None = conn.execute(stmt).scalar()
            return result


# --------------------------------------------------------------------------------------
# runs and results
# --------------------------------------------------------------------------------------

_RUN_COLS = ("run_id", "started_at", "status", "finished_at", "git_sha", "config_hash", "error")


def _run(r: Any) -> RunRecord:
    return RunRecord(**{c: getattr(r, c) for c in _RUN_COLS})


class PgRunsRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def start(self, run: RunRecord) -> None:
        stmt = (
            pg_insert(ModelRunRow)
            .values(**{c: getattr(run, c) for c in _RUN_COLS})
            .on_conflict_do_nothing(index_elements=[ModelRunRow.run_id])
            .returning(ModelRunRow.run_id)
        )
        with self._engine.begin() as conn:
            if conn.execute(stmt).first() is None:
                raise RepoError(f"run {run.run_id!r} already exists")

    def finish(
        self,
        run_id: str,
        *,
        status: RunStatus,
        finished_at: dt.datetime,
        error: str | None = None,
    ) -> None:
        stmt = (
            update(ModelRunRow)
            .where(ModelRunRow.run_id == run_id)
            .values(status=status, finished_at=finished_at, error=error)
            .returning(ModelRunRow.run_id)
        )
        with self._engine.begin() as conn:
            if conn.execute(stmt).first() is None:
                raise RepoError(f"unknown run {run_id!r}")

    def get(self, run_id: str) -> RunRecord | None:
        stmt = select(ModelRunRow.__table__).where(ModelRunRow.run_id == run_id)
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return _run(row) if row else None

    def latest(self, status: RunStatus | None = None) -> RunRecord | None:
        t = ModelRunRow
        stmt = select(t.__table__).order_by(t.started_at.desc(), t.run_id.desc()).limit(1)
        if status is not None:
            stmt = stmt.where(t.status == status)
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return _run(row) if row else None


class PgResultsRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def save(self, results: Iterable[ResultRecord]) -> int:
        values: builtins.list[dict[str, Any]] = [
            {
                "run_id": r.run_id,
                "game": r.game,
                "scope": r.scope,
                "offense": r.offense,
                "model": r.model,
                "payload": r.payload,
            }
            for r in results
        ]
        if not values:
            return 0
        stmt = pg_insert(ModelResultRow).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["run_id", "game", "scope", "offense", "model"],
            set_={"payload": stmt.excluded.payload},
        )
        runs = {v["run_id"] for v in values}
        with self._engine.begin() as conn:
            known = set(
                conn.execute(select(ModelRunRow.run_id).where(ModelRunRow.run_id.in_(runs)))
                .scalars()
                .all()
            )
            if missing := runs - known:
                raise RepoError(f"unknown run {sorted(missing)[0]!r}")
            conn.execute(stmt)
        return len(values)

    def get(
        self, run_id: str, game: str, scope: str, offense: str, model: str
    ) -> ResultRecord | None:
        t = ModelResultRow
        stmt = select(t.run_id, t.game, t.scope, t.offense, t.model, t.payload).where(
            t.run_id == run_id,
            t.game == game,
            t.scope == scope,
            t.offense == offense,
            t.model == model,
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return ResultRecord(*row) if row else None

    def list(
        self, run_id: str, game: str, *, model: str | None = None, scope: str | None = None
    ) -> builtins.list[ResultRecord]:
        t = ModelResultRow
        stmt = (
            select(t.run_id, t.game, t.scope, t.offense, t.model, t.payload)
            .where(t.run_id == run_id, t.game == game)
            .order_by(t.scope, t.offense, t.model)
        )
        if model is not None:
            stmt = stmt.where(t.model == model)
        if scope is not None:
            stmt = stmt.where(t.scope == scope)
        with self._engine.connect() as conn:
            return [ResultRecord(*r) for r in conn.execute(stmt)]


# --------------------------------------------------------------------------------------
# AI summaries and usage
# --------------------------------------------------------------------------------------


class PgAiSummaryRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, cache_key: str) -> AiSummaryRecord | None:
        t = AiSummaryRow
        stmt = select(t.cache_key, t.model, t.text, t.created_at).where(t.cache_key == cache_key)
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return AiSummaryRecord(*row) if row else None

    def put(self, rec: AiSummaryRecord) -> None:
        stmt = pg_insert(AiSummaryRow).values(
            cache_key=rec.cache_key, model=rec.model, text=rec.text, created_at=rec.created_at
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[AiSummaryRow.cache_key],
            set_={
                "model": stmt.excluded.model,
                "text": stmt.excluded.text,
                "created_at": stmt.excluded.created_at,
            },
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)


class PgAiUsageRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, rec: AiUsageRecord) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(AiUsageRow).values(
                    run_id=rec.run_id,
                    tokens_in=rec.tokens_in,
                    tokens_out=rec.tokens_out,
                    cost_usd=rec.cost_usd,
                    created_at=rec.created_at,
                )
            )

    def cost_between(self, start: dt.datetime, end: dt.datetime) -> float:
        t = AiUsageRow
        stmt = select(func.coalesce(func.sum(t.cost_usd), 0.0)).where(
            t.created_at >= start, t.created_at < end
        )
        with self._engine.connect() as conn:
            return float(conn.execute(stmt).scalar_one())

    def month_to_date(self, now: dt.datetime) -> float:
        start, _ = month_bounds(now)
        return self.cost_between(start, now + dt.timedelta(microseconds=1))


# --------------------------------------------------------------------------------------
# national sources: RTCI, FBI CDE, states
# --------------------------------------------------------------------------------------


class PgRtciRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert(self, rows: Iterable[RtciMonthlyRecord]) -> int:
        values = [
            {
                "month": r.month,
                "offense_group": r.offense_group,
                "count": r.count,
                "n_agencies": r.n_agencies,
                "fetched_at": r.fetched_at,
            }
            for r in rows
        ]
        if not values:
            return 0
        stmt = pg_insert(RtciMonthlyRow).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["month", "offense_group"],
            set_={c: stmt.excluded[c] for c in ("count", "n_agencies", "fetched_at")},
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)
        return len(values)

    def series(
        self, offense_group: str, start: dt.date, end: dt.date
    ) -> builtins.list[RtciMonthlyRecord]:
        t = RtciMonthlyRow
        stmt = (
            select(t.month, t.offense_group, t.count, t.fetched_at, t.n_agencies)
            .where(t.offense_group == offense_group, t.month.between(start, end))
            .order_by(t.month)
        )
        with self._engine.connect() as conn:
            return [RtciMonthlyRecord(*r) for r in conn.execute(stmt)]

    def latest_month(self) -> dt.date | None:
        with self._engine.connect() as conn:
            value = conn.execute(select(func.max(RtciMonthlyRow.month))).scalar()
        return value

    def last_fetched(self) -> dt.datetime | None:
        with self._engine.connect() as conn:
            value = conn.execute(select(func.max(RtciMonthlyRow.fetched_at))).scalar()
        return value


class PgFbiRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert(self, rows: Iterable[FbiAnnualRecord]) -> int:
        values = []
        for r in rows:
            if r.count < 0:
                raise RepoError("count must be >= 0")
            values.append(
                {
                    "ori": r.ori,
                    "year": r.year,
                    "offense_group": r.offense_group,
                    "city_slug": r.city_slug,
                    "count": r.count,
                    "fetched_at": r.fetched_at,
                }
            )
        if not values:
            return 0
        stmt = pg_insert(FbiAnnualRow).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["ori", "year", "offense_group"],
            set_={c: stmt.excluded[c] for c in ("city_slug", "count", "fetched_at")},
        )
        try:
            with self._engine.begin() as conn:
                conn.execute(stmt)
        except IntegrityError as exc:
            raise RepoError("unknown city in FBI rows") from exc
        return len(values)

    def list(self, *, city_slug: str | None = None) -> builtins.list[FbiAnnualRecord]:
        t = FbiAnnualRow
        stmt = select(t.ori, t.year, t.offense_group, t.count, t.fetched_at, t.city_slug).order_by(
            t.ori, t.year, t.offense_group
        )
        if city_slug is not None:
            stmt = stmt.where(t.city_slug == city_slug)
        with self._engine.connect() as conn:
            return [FbiAnnualRecord(*r) for r in conn.execute(stmt)]


class PgStatesRepo:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert(self, rows: Iterable[StateRecord]) -> int:
        values = [
            {
                "abbr": r.abbr,
                "fips": r.fips,
                "name": r.name,
                "population": r.population,
                "population_year": r.population_year,
            }
            for r in rows
        ]
        if not values:
            return 0
        stmt = pg_insert(StateRow).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["abbr"],
            set_={c: stmt.excluded[c] for c in ("fips", "name", "population", "population_year")},
        )
        try:
            with self._engine.begin() as conn:
                conn.execute(stmt)
        except IntegrityError as exc:
            raise RepoError("state fips already used by another state") from exc
        return len(values)

    def get(self, abbr: str) -> StateRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(StateRow.__table__).where(StateRow.abbr == abbr)).first()
        return StateRecord(*row) if row else None

    def list(self) -> builtins.list[StateRecord]:
        with self._engine.connect() as conn:
            rows = conn.execute(select(StateRow.__table__).order_by(StateRow.abbr))
            return [StateRecord(*r) for r in rows]


def postgres_repos(engine: Engine) -> Repositories:
    return Repositories(
        cities=PgCitiesRepo(engine),
        daily_counts=PgDailyCountsRepo(engine),
        freshness=PgFreshnessRepo(engine),
        trends=PgTrendsRepo(engine),
        runs=PgRunsRepo(engine),
        results=PgResultsRepo(engine),
        ai_summaries=PgAiSummaryRepo(engine),
        ai_usage=PgAiUsageRepo(engine),
        rtci=PgRtciRepo(engine),
        fbi=PgFbiRepo(engine),
        states=PgStatesRepo(engine),
    )


def ping(engine: Engine) -> None:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
