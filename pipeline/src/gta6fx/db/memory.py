"""In-memory repositories for unit tests and to prove the storage abstraction (PRD §10)."""

from __future__ import annotations

import builtins
import copy
import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import replace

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
    month_bounds,
)
from gta6fx.db.repositories import RepoError, Repositories


class InMemoryCitiesRepo:
    def __init__(self) -> None:
        self._cities: dict[str, CityRecord] = {}
        self._mappings: dict[tuple[str, str, str], OffenseMappingRecord] = {}

    def upsert(self, cities: Iterable[CityRecord]) -> int:
        n = 0
        for c in cities:
            self._cities[c.slug] = c
            n += 1
        return n

    def get(self, slug: str) -> CityRecord | None:
        return self._cities.get(slug)

    def list(self, *, included_only: bool = False) -> builtins.list[CityRecord]:
        rows = sorted(self._cities.values(), key=lambda c: c.slug)
        return [c for c in rows if c.included] if included_only else rows

    def replace_offense_mappings(
        self, city_slug: str, mapping_version: str, mappings: Iterable[OffenseMappingRecord]
    ) -> int:
        if city_slug not in self._cities:
            raise RepoError(f"unknown city {city_slug!r}")
        self._mappings = {
            k: v
            for k, v in self._mappings.items()
            if not (k[0] == city_slug and k[2] == mapping_version)
        }
        n = 0
        for m in mappings:
            if m.city_slug != city_slug or m.mapping_version != mapping_version:
                raise RepoError("mapping city/version does not match the replaced set")
            self._mappings[(m.city_slug, m.source_code, m.mapping_version)] = m
            n += 1
        return n

    def offense_mappings(
        self, city_slug: str, mapping_version: str | None = None
    ) -> builtins.list[OffenseMappingRecord]:
        rows = [
            m
            for (slug, _, ver), m in self._mappings.items()
            if slug == city_slug and (mapping_version is None or ver == mapping_version)
        ]
        return sorted(rows, key=lambda m: (m.mapping_version, m.source_code))


class InMemoryDailyCountsRepo:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, dt.date, str], int] = {}

    def upsert(self, rows: Iterable[DailyCount]) -> int:
        n = 0
        for r in rows:
            if r.count < 0:
                raise RepoError("count must be >= 0")
            self._rows[(r.city_slug, r.date, r.offense_group)] = r.count
            n += 1
        return n

    def series(
        self, city_slug: str, offense_group: str, start: dt.date, end: dt.date
    ) -> builtins.list[DailyCount]:
        out = [
            DailyCount(c, d, o, n)
            for (c, d, o), n in self._rows.items()
            if c == city_slug and o == offense_group and start <= d <= end
        ]
        return sorted(out, key=lambda r: r.date)

    def panel(
        self,
        offense_group: str,
        start: dt.date,
        end: dt.date,
        city_slugs: Sequence[str] | None = None,
    ) -> builtins.list[DailyCount]:
        wanted = set(city_slugs) if city_slugs is not None else None
        out = [
            DailyCount(c, d, o, n)
            for (c, d, o), n in self._rows.items()
            if o == offense_group and start <= d <= end and (wanted is None or c in wanted)
        ]
        return sorted(out, key=lambda r: (r.city_slug, r.date))

    def last_date(self, city_slug: str) -> dt.date | None:
        dates = [d for (c, d, _) in self._rows if c == city_slug]
        return max(dates) if dates else None


class InMemoryFreshnessRepo:
    def __init__(self) -> None:
        self._rows: list[FreshnessRecord] = []

    def record(self, rec: FreshnessRecord) -> None:
        self._rows.append(rec)

    def latest(self, source: str, city_slug: str | None) -> FreshnessRecord | None:
        best: FreshnessRecord | None = None
        for r in self._rows:  # ties on checked_at: the later record wins (as in Postgres)
            if (r.source, r.city_slug) == (source, city_slug) and (
                best is None or r.checked_at >= best.checked_at
            ):
                best = r
        return best

    def latest_all(self) -> builtins.list[FreshnessRecord]:
        best: dict[tuple[str, str | None], FreshnessRecord] = {}
        for r in self._rows:
            k = (r.source, r.city_slug)
            if k not in best or r.checked_at >= best[k].checked_at:
                best[k] = r
        return sorted(best.values(), key=lambda r: (r.source, r.city_slug or ""))


class InMemoryTrendsRepo:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str], TrendsRecord] = {}

    def upsert(self, rows: Iterable[TrendsRecord]) -> int:
        n = 0
        for r in rows:
            self._rows[(r.game, r.window, r.state)] = r
            n += 1
        return n

    def get(self, game: str, window: TrendsWindow) -> builtins.list[TrendsRecord]:
        rows = [r for (g, w, _), r in self._rows.items() if g == game and w == window]
        return sorted(rows, key=lambda r: r.state)

    def last_fetched(self, game: str) -> dt.datetime | None:
        times = [r.fetched_at for (g, _, _), r in self._rows.items() if g == game]
        return max(times) if times else None


class InMemoryRunsRepo:
    def __init__(self) -> None:
        self._runs: dict[str, RunRecord] = {}

    def start(self, run: RunRecord) -> None:
        if run.run_id in self._runs:
            raise RepoError(f"run {run.run_id!r} already exists")
        self._runs[run.run_id] = run

    def finish(
        self,
        run_id: str,
        *,
        status: RunStatus,
        finished_at: dt.datetime,
        error: str | None = None,
    ) -> None:
        if run_id not in self._runs:
            raise RepoError(f"unknown run {run_id!r}")
        self._runs[run_id] = replace(
            self._runs[run_id], status=status, finished_at=finished_at, error=error
        )

    def get(self, run_id: str) -> RunRecord | None:
        return self._runs.get(run_id)

    def latest(self, status: RunStatus | None = None) -> RunRecord | None:
        rows = [r for r in self._runs.values() if status is None or r.status == status]
        return max(rows, key=lambda r: (r.started_at, r.run_id)) if rows else None


class InMemoryResultsRepo:
    def __init__(self, runs: InMemoryRunsRepo | None = None) -> None:
        self._runs = runs
        self._rows: dict[tuple[str, str, str, str, str], ResultRecord] = {}

    def save(self, results: Iterable[ResultRecord]) -> int:
        n = 0
        for r in results:
            if self._runs is not None and self._runs.get(r.run_id) is None:
                raise RepoError(f"unknown run {r.run_id!r}")
            # Deep-copy so later mutation by the caller cannot change stored results.
            self._rows[r.key] = replace(r, payload=copy.deepcopy(r.payload))
            n += 1
        return n

    def get(
        self, run_id: str, game: str, scope: str, offense: str, model: str
    ) -> ResultRecord | None:
        r = self._rows.get((run_id, game, scope, offense, model))
        return replace(r, payload=copy.deepcopy(r.payload)) if r else None

    def list(
        self, run_id: str, game: str, *, model: str | None = None, scope: str | None = None
    ) -> builtins.list[ResultRecord]:
        rows = [
            replace(r, payload=copy.deepcopy(r.payload))
            for (rid, g, s, _, m), r in self._rows.items()
            if rid == run_id
            and g == game
            and (model is None or m == model)
            and (scope is None or s == scope)
        ]
        return sorted(rows, key=lambda r: (r.scope, r.offense, r.model))


class InMemoryAiSummaryRepo:
    def __init__(self) -> None:
        self._rows: dict[str, AiSummaryRecord] = {}

    def get(self, cache_key: str) -> AiSummaryRecord | None:
        return self._rows.get(cache_key)

    def put(self, rec: AiSummaryRecord) -> None:
        self._rows[rec.cache_key] = rec


class InMemoryAiUsageRepo:
    def __init__(self) -> None:
        self._rows: list[AiUsageRecord] = []

    def record(self, rec: AiUsageRecord) -> None:
        self._rows.append(rec)

    def cost_between(self, start: dt.datetime, end: dt.datetime) -> float:
        return float(sum(r.cost_usd for r in self._rows if start <= r.created_at < end))

    def month_to_date(self, now: dt.datetime) -> float:
        start, _ = month_bounds(now)
        return self.cost_between(start, now + dt.timedelta(microseconds=1))


class InMemoryRtciRepo:
    def __init__(self) -> None:
        self._rows: dict[tuple[dt.date, str], RtciMonthlyRecord] = {}

    def upsert(self, rows: Iterable[RtciMonthlyRecord]) -> int:
        n = 0
        for r in rows:
            self._rows[(r.month, r.offense_group)] = r
            n += 1
        return n

    def series(
        self, offense_group: str, start: dt.date, end: dt.date
    ) -> builtins.list[RtciMonthlyRecord]:
        out = [r for (m, o), r in self._rows.items() if o == offense_group and start <= m <= end]
        return sorted(out, key=lambda r: r.month)

    def latest_month(self) -> dt.date | None:
        return max((m for m, _ in self._rows), default=None)

    def last_fetched(self) -> dt.datetime | None:
        return max((r.fetched_at for r in self._rows.values()), default=None)


class InMemoryFbiRepo:
    def __init__(self, cities: InMemoryCitiesRepo | None = None) -> None:
        self._cities = cities
        self._rows: dict[tuple[str, int, str], FbiAnnualRecord] = {}

    def upsert(self, rows: Iterable[FbiAnnualRecord]) -> int:
        n = 0
        for r in rows:
            if r.count < 0:
                raise RepoError("count must be >= 0")
            if (
                r.city_slug is not None
                and self._cities is not None
                and self._cities.get(r.city_slug) is None
            ):
                raise RepoError(f"unknown city {r.city_slug!r}")
            self._rows[(r.ori, r.year, r.offense_group)] = r
            n += 1
        return n

    def list(self, *, city_slug: str | None = None) -> builtins.list[FbiAnnualRecord]:
        rows = [r for r in self._rows.values() if city_slug is None or r.city_slug == city_slug]
        return sorted(rows, key=lambda r: (r.ori, r.year, r.offense_group))


class InMemoryStatesRepo:
    def __init__(self) -> None:
        self._rows: dict[str, StateRecord] = {}

    def upsert(self, rows: Iterable[StateRecord]) -> int:
        n = 0
        for r in rows:
            clash = [s for s in self._rows.values() if s.fips == r.fips and s.abbr != r.abbr]
            if clash:
                raise RepoError(f"fips {r.fips!r} already used by {clash[0].abbr}")
            self._rows[r.abbr] = r
            n += 1
        return n

    def get(self, abbr: str) -> StateRecord | None:
        return self._rows.get(abbr)

    def list(self) -> builtins.list[StateRecord]:
        return sorted(self._rows.values(), key=lambda r: r.abbr)


def memory_repos() -> Repositories:
    runs = InMemoryRunsRepo()
    cities = InMemoryCitiesRepo()
    return Repositories(
        cities=cities,
        daily_counts=InMemoryDailyCountsRepo(),
        freshness=InMemoryFreshnessRepo(),
        trends=InMemoryTrendsRepo(),
        runs=runs,
        results=InMemoryResultsRepo(runs),
        ai_summaries=InMemoryAiSummaryRepo(),
        ai_usage=InMemoryAiUsageRepo(),
        rtci=InMemoryRtciRepo(),
        fbi=InMemoryFbiRepo(cities),
        states=InMemoryStatesRepo(),
    )
