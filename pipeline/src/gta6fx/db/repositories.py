"""Repository interfaces. Callers depend on these Protocols, never on a backend."""

from __future__ import annotations

import builtins
import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from gta6fx.db.records import (
    AiSummaryRecord,
    AiUsageRecord,
    CityRecord,
    DailyCount,
    FbiAnnualRecord,
    FreshnessRecord,
    OffenseMappingRecord,
    ResultRecord,
    RtciMonthlyRecord,
    RunRecord,
    RunStatus,
    StateRecord,
    TrendsRecord,
    TrendsWindow,
)


@runtime_checkable
class CitiesRepo(Protocol):
    def upsert(self, cities: Iterable[CityRecord]) -> int: ...
    def get(self, slug: str) -> CityRecord | None: ...
    def list(self, *, included_only: bool = False) -> builtins.list[CityRecord]: ...
    def replace_offense_mappings(
        self, city_slug: str, mapping_version: str, mappings: Iterable[OffenseMappingRecord]
    ) -> int: ...
    def offense_mappings(
        self, city_slug: str, mapping_version: str | None = None
    ) -> builtins.list[OffenseMappingRecord]: ...


@runtime_checkable
class DailyCountsRepo(Protocol):
    def upsert(self, rows: Iterable[DailyCount]) -> int:
        """Insert or update counts. Re-running with identical rows changes nothing."""
        ...

    def series(
        self, city_slug: str, offense_group: str, start: dt.date, end: dt.date
    ) -> builtins.list[DailyCount]:
        """Rows for one city/offense with ``start <= date <= end``, ordered by date."""
        ...

    def panel(
        self,
        offense_group: str,
        start: dt.date,
        end: dt.date,
        city_slugs: Sequence[str] | None = None,
    ) -> builtins.list[DailyCount]:
        """Rows for many cities, ordered by (city_slug, date)."""
        ...

    def last_date(self, city_slug: str) -> dt.date | None: ...


@runtime_checkable
class FreshnessRepo(Protocol):
    def record(self, rec: FreshnessRecord) -> None: ...
    def latest(self, source: str, city_slug: str | None) -> FreshnessRecord | None: ...
    def latest_all(self) -> builtins.list[FreshnessRecord]:
        """Most recent record per (source, city_slug), ordered by (source, city_slug)."""
        ...


@runtime_checkable
class TrendsRepo(Protocol):
    def upsert(self, rows: Iterable[TrendsRecord]) -> int: ...
    def get(self, game: str, window: TrendsWindow) -> builtins.list[TrendsRecord]: ...
    def last_fetched(self, game: str) -> dt.datetime | None: ...


@runtime_checkable
class RtciRepo(Protocol):
    def upsert(self, rows: Iterable[RtciMonthlyRecord]) -> int: ...
    def series(
        self, offense_group: str, start: dt.date, end: dt.date
    ) -> builtins.list[RtciMonthlyRecord]:
        """Months with ``start <= month <= end``, ordered by month."""
        ...

    def latest_month(self) -> dt.date | None: ...
    def last_fetched(self) -> dt.datetime | None: ...


@runtime_checkable
class FbiRepo(Protocol):
    def upsert(self, rows: Iterable[FbiAnnualRecord]) -> int: ...
    def list(self, *, city_slug: str | None = None) -> builtins.list[FbiAnnualRecord]:
        """Ordered by (ori, year, offense_group)."""
        ...


@runtime_checkable
class StatesRepo(Protocol):
    def upsert(self, rows: Iterable[StateRecord]) -> int: ...
    def get(self, abbr: str) -> StateRecord | None: ...
    def list(self) -> builtins.list[StateRecord]:
        """Ordered by abbr."""
        ...


@runtime_checkable
class RunsRepo(Protocol):
    def start(self, run: RunRecord) -> None: ...
    def finish(
        self,
        run_id: str,
        *,
        status: RunStatus,
        finished_at: dt.datetime,
        error: str | None = None,
    ) -> None: ...
    def get(self, run_id: str) -> RunRecord | None: ...
    def latest(self, status: RunStatus | None = None) -> RunRecord | None: ...


@runtime_checkable
class ResultsRepo(Protocol):
    def save(self, results: Iterable[ResultRecord]) -> int: ...
    def get(
        self, run_id: str, game: str, scope: str, offense: str, model: str
    ) -> ResultRecord | None: ...
    def list(
        self, run_id: str, game: str, *, model: str | None = None, scope: str | None = None
    ) -> builtins.list[ResultRecord]:
        """Ordered by (scope, offense, model)."""
        ...


@runtime_checkable
class AiSummaryRepo(Protocol):
    def get(self, cache_key: str) -> AiSummaryRecord | None: ...
    def put(self, rec: AiSummaryRecord) -> None: ...


@runtime_checkable
class AiUsageRepo(Protocol):
    def record(self, rec: AiUsageRecord) -> None: ...
    def cost_between(self, start: dt.datetime, end: dt.datetime) -> float:
        """Total cost of records with ``start <= created_at < end``."""
        ...

    def month_to_date(self, now: dt.datetime) -> float: ...


@dataclass(frozen=True)
class Repositories:
    cities: CitiesRepo
    daily_counts: DailyCountsRepo
    freshness: FreshnessRepo
    trends: TrendsRepo
    runs: RunsRepo
    results: ResultsRepo
    ai_summaries: AiSummaryRepo
    ai_usage: AiUsageRepo
    rtci: RtciRepo
    fbi: FbiRepo
    states: StatesRepo


class RepoError(RuntimeError):
    """Raised for invalid repository operations (e.g. finishing an unknown run)."""
