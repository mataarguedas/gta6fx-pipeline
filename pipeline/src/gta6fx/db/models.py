"""SQLAlchemy 2.0 typed ORM models for every table in PRD §8.3.

Enumerated values are plain strings guarded by CHECK constraints (no native
Postgres enums) so the schema stays portable to the DuckDB fallback (PRD §10).
Repositories never return these ORM objects; see ``gta6fx.db.records``.
"""

import datetime as dt
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gta6fx_contracts import FreshnessStatus, Game, OffenseGroup

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

RUN_STATUSES = ("running", "succeeded", "failed")
TRENDS_WINDOWS = ("pre", "post")


def _in(column: str, values: tuple[str, ...] | list[str]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


OFFENSES = [o.value for o in OffenseGroup]
GAMES = [g.value for g in Game]
FRESHNESS = [s.value for s in FreshnessStatus]


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _now() -> Any:
    return func.now()


class CityRow(Base):
    __tablename__ = "cities"

    slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    state: Mapped[str] = mapped_column(String(2))
    fips: Mapped[str] = mapped_column(String(2))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    population: Mapped[int | None] = mapped_column(Integer)
    adapter: Mapped[str] = mapped_column(String(16))
    dataset_ref: Mapped[str | None] = mapped_column(Text)
    history_start: Mapped[dt.date | None] = mapped_column(Date)
    included: Mapped[bool] = mapped_column(default=False, server_default=false())

    __table_args__ = (
        CheckConstraint(_in("adapter", ("socrata", "arcgis", "ckan", "carto")), name="adapter"),
        CheckConstraint("population IS NULL OR population > 0", name="population_positive"),
    )


class OffenseMappingRow(Base):
    __tablename__ = "offense_mappings"

    city_slug: Mapped[str] = mapped_column(
        ForeignKey("cities.slug", ondelete="CASCADE"), primary_key=True
    )
    source_code: Mapped[str] = mapped_column(Text, primary_key=True)
    mapping_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    offense_group: Mapped[str] = mapped_column(String(32))

    __table_args__ = (CheckConstraint(_in("offense_group", OFFENSES), name="offense_group"),)


class DailyCountRow(Base):
    __tablename__ = "daily_counts"

    city_slug: Mapped[str] = mapped_column(
        ForeignKey("cities.slug", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    offense_group: Mapped[str] = mapped_column(String(32), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
    ingested_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=_now())

    __table_args__ = (
        CheckConstraint(_in("offense_group", OFFENSES), name="offense_group"),
        CheckConstraint("count >= 0", name="count_non_negative"),
        Index(None, "offense_group", "date"),
    )


class SourceFreshnessRow(Base):
    __tablename__ = "source_freshness"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(64))
    city_slug: Mapped[str | None] = mapped_column(ForeignKey("cities.slug", ondelete="CASCADE"))
    last_occurrence_date: Mapped[dt.date | None] = mapped_column(Date)
    rows: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    unmapped: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    status: Mapped[str] = mapped_column(String(16))
    error: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_in("status", FRESHNESS), name="status"),
        Index(None, "source", "city_slug", "checked_at"),
    )


class RtciMonthlyRow(Base):
    __tablename__ = "rtci_monthly"

    month: Mapped[dt.date] = mapped_column(Date, primary_key=True)  # first day of month
    offense_group: Mapped[str] = mapped_column(String(32), primary_key=True)
    count: Mapped[float] = mapped_column(Float)
    n_agencies: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (CheckConstraint(_in("offense_group", OFFENSES), name="offense_group"),)


class FbiAnnualRow(Base):
    __tablename__ = "fbi_annual"

    ori: Mapped[str] = mapped_column(String(16), primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    offense_group: Mapped[str] = mapped_column(String(32), primary_key=True)
    city_slug: Mapped[str | None] = mapped_column(ForeignKey("cities.slug", ondelete="SET NULL"))
    count: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (CheckConstraint(_in("offense_group", OFFENSES), name="offense_group"),)


class StateRow(Base):
    """US states + DC with Census PEP population (PRD §4.1)."""

    __tablename__ = "states"

    abbr: Mapped[str] = mapped_column(String(2), primary_key=True)
    fips: Mapped[str] = mapped_column(String(2), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    population: Mapped[int | None] = mapped_column(Integer)
    population_year: Mapped[int | None] = mapped_column(Integer)


class TrendsStateRow(Base):
    __tablename__ = "trends_state"

    game: Mapped[str] = mapped_column(String(8), primary_key=True)
    window: Mapped[str] = mapped_column(String(8), primary_key=True)
    state: Mapped[str] = mapped_column(String(2), primary_key=True)
    interest: Mapped[int | None] = mapped_column(Integer)  # null = no data, never 0
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_in("game", GAMES), name="game"),
        CheckConstraint(_in('"window"', TRENDS_WINDOWS), name="window"),
        CheckConstraint("interest IS NULL OR interest BETWEEN 0 AND 100", name="interest_range"),
    )


class ModelRunRow(Base):
    __tablename__ = "model_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    git_sha: Mapped[str | None] = mapped_column(String(40))
    config_hash: Mapped[str | None] = mapped_column(String(80))
    error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(_in("status", RUN_STATUSES), name="status"),
        Index(None, "status", "started_at"),
    )


class ModelResultRow(Base):
    __tablename__ = "model_results"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("model_runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    game: Mapped[str] = mapped_column(String(8), primary_key=True)
    scope: Mapped[str] = mapped_column(String(64), primary_key=True)
    offense: Mapped[str] = mapped_column(String(32), primary_key=True)
    model: Mapped[str] = mapped_column(String(32), primary_key=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)

    __table_args__ = (
        CheckConstraint(_in("game", GAMES), name="game"),
        CheckConstraint(_in("offense", OFFENSES), name="offense"),
    )


class AiSummaryRow(Base):
    __tablename__ = "ai_summaries"

    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    model: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class AiUsageRow(Base):
    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("model_runs.run_id", ondelete="SET NULL"))
    tokens_in: Mapped[int] = mapped_column(Integer)
    tokens_out: Mapped[int] = mapped_column(Integer)
    cost_usd: Mapped[float] = mapped_column(Float)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("tokens_in >= 0 AND tokens_out >= 0", name="tokens_non_negative"),
        CheckConstraint("cost_usd >= 0", name="cost_non_negative"),
        Index(None, "created_at"),
    )
