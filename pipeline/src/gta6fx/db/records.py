"""Storage-agnostic records passed to and from repositories.

Repositories accept and return these frozen dataclasses, never ORM rows, so
Postgres can be swapped for DuckDB/R2 without touching callers (PRD §10).
"""

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Literal

RunStatus = Literal["running", "succeeded", "failed"]
TrendsWindow = Literal["pre", "post"]
FreshnessStatusStr = Literal["ok", "stale", "error"]


@dataclass(frozen=True, slots=True)
class DailyCount:
    """One city x day x offense aggregate."""

    city_slug: str
    date: dt.date
    offense_group: str
    count: int


@dataclass(frozen=True, slots=True)
class CityRecord:
    slug: str
    name: str
    state: str
    fips: str
    lat: float
    lon: float
    adapter: str
    population: int | None = None
    dataset_ref: str | None = None
    history_start: dt.date | None = None
    included: bool = False


@dataclass(frozen=True, slots=True)
class OffenseMappingRecord:
    city_slug: str
    source_code: str
    offense_group: str
    mapping_version: str


@dataclass(frozen=True, slots=True)
class FreshnessRecord:
    source: str
    city_slug: str | None
    last_occurrence_date: dt.date | None
    rows: int
    status: FreshnessStatusStr
    checked_at: dt.datetime
    unmapped: int = 0
    error: str | None = None


@dataclass(frozen=True, slots=True)
class TrendsRecord:
    game: str
    window: TrendsWindow
    state: str
    interest: int | None
    fetched_at: dt.datetime


@dataclass(frozen=True, slots=True)
class RtciMonthlyRecord:
    """National (full-sample) Real-Time Crime Index count for one month x offense group."""

    month: dt.date  # first day of the month
    offense_group: str
    count: float
    fetched_at: dt.datetime
    n_agencies: int | None = None


@dataclass(frozen=True, slots=True)
class FbiAnnualRecord:
    """FBI CDE annual count for one agency (ORI) x year x offense group."""

    ori: str
    year: int
    offense_group: str
    count: int
    fetched_at: dt.datetime
    city_slug: str | None = None


@dataclass(frozen=True, slots=True)
class StateRecord:
    abbr: str
    fips: str
    name: str
    population: int | None = None
    population_year: int | None = None


@dataclass(frozen=True, slots=True)
class RunRecord:
    run_id: str
    started_at: dt.datetime
    status: RunStatus
    finished_at: dt.datetime | None = None
    git_sha: str | None = None
    config_hash: str | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ResultRecord:
    run_id: str
    game: str
    scope: str
    offense: str
    model: str
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str, str, str, str]:
        return (self.run_id, self.game, self.scope, self.offense, self.model)


@dataclass(frozen=True, slots=True)
class AiSummaryRecord:
    cache_key: str
    model: str
    text: str
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class AiUsageRecord:
    run_id: str | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    created_at: dt.datetime


def month_bounds(at: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """[start, end) of the UTC calendar month containing ``at``."""
    at = at.astimezone(dt.UTC)
    start = at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    return start, end
