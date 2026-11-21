"""`gta6fx ingest cities`: pull, archive, aggregate, and store daily counts (PRD §4.4).

Per city, a run has two phases:

1. **Fetch** whole calendar months from the portal and atomically replace each
   ``raw/{city}/{yyyy}/{mm}.parquet``. Incremental runs start at the last
   ingested date minus the 60-day re-pull window (rounded down to the month
   start, so every touched month is replaced in full); backfill runs start at
   ``history_start`` (or 2011-01-01 for GTA V-eligible cities) and skip months
   already archived outside the re-pull window, so they resume after a crash.
2. **Aggregate** every month in the window from the archive (no network) and
   upsert daily counts. Days between the window start and the latest observed
   occurrence date are stored as explicit zeros; days after it are not stored,
   so a city's reporting lag never turns into fake zeros.

One ``source_freshness`` row is written per city per run. A failing city never
stops the others.
"""

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from importlib import resources
from typing import Literal

from gta6fx.cities_verify import VerifiedCities, VerifiedCity
from gta6fx.config.registry import CitiesConfig, CityConfig, OffensesConfig
from gta6fx.db.records import CityRecord, FreshnessRecord, FreshnessStatusStr
from gta6fx.db.repositories import CitiesRepo, DailyCountsRepo, FreshnessRepo
from gta6fx.ingest.archive import RawArchive, concat_batches, iter_months, month_end
from gta6fx.ingest.base import CityAdapter, FetchStats
from gta6fx.transform.aggregation import aggregate_daily
from gta6fx.transform.mapping import OffenseMapper

FRESHNESS_SOURCE = "city_portal"
REPULL_DAYS = 60
GTAV_HISTORY_START = dt.date(2011, 1, 1)
STALE_AFTER_DAYS = 14  # PRD §7.4
MAX_FAILURE_SHARE = 0.30
_MAX_ERROR_CHARS = 500

Mode = Literal["incremental", "backfill"]


@dataclass(frozen=True)
class IngestOptions:
    today: dt.date
    mode: Mode = "incremental"
    since: dt.date | None = None
    until: dt.date | None = None  # bounded (historical) pull, e.g. the GTA V window
    repull_days: int = REPULL_DAYS
    stale_after_days: int = STALE_AFTER_DAYS


@dataclass
class CityIngestResult:
    slug: str
    ok: bool
    start: dt.date | None = None
    end: dt.date | None = None
    months_fetched: int = 0
    months_skipped: int = 0
    rows: int = 0
    unmapped: int = 0
    duplicates: int = 0
    counts_upserted: int = 0
    last_occurrence: dt.date | None = None
    status: FreshnessStatusStr = "ok"
    error: str | None = None
    top_unmapped: list[tuple[str, int]] = field(default_factory=list)


@dataclass(frozen=True)
class IngestSummary:
    results: list[CityIngestResult]

    @property
    def failed(self) -> list[CityIngestResult]:
        return [r for r in self.results if not r.ok]

    @property
    def failure_share(self) -> float:
        return len(self.failed) / len(self.results) if self.results else 0.0

    @property
    def exit_code(self) -> int:
        return 1 if self.failure_share > MAX_FAILURE_SHARE else 0


def load_packaged_verified() -> VerifiedCities:
    from gta6fx.cities_verify import load_verified

    path = resources.files("gta6fx.config").joinpath("cities.verified.yaml")
    with resources.as_file(path) as p:
        return load_verified(p)


def included_cities(
    cities: CitiesConfig, verified: VerifiedCities, only: Sequence[str] | None = None
) -> list[tuple[CityConfig, VerifiedCity]]:
    """Included cities in verified order; unknown ``only`` slugs raise ``KeyError``."""
    by_slug = {v.slug: v for v in verified.included}
    if only:
        missing = [s for s in only if s not in by_slug]
        if missing:
            raise KeyError(f"not an included city: {', '.join(missing)}")
    wanted = set(only) if only else None
    return [
        (cities.get(v.slug), v) for v in verified.included if wanted is None or v.slug in wanted
    ]


def plan_window(
    city: CityConfig,
    gtav_eligible: bool,
    opts: IngestOptions,
    last_ingested: dt.date | None,
) -> tuple[dt.date, dt.date]:
    """[start, end] of the pull. Incremental starts are rounded down to a month start;
    ``until`` caps the end (never later than today)."""
    end = min(opts.today, opts.until) if opts.until is not None else opts.today
    if opts.mode == "backfill":
        start = GTAV_HISTORY_START if gtav_eligible else (city.history_start or GTAV_HISTORY_START)
        if opts.since is not None:
            start = max(start, opts.since)
        return start, end
    if opts.since is not None:
        anchor = opts.since
    elif last_ingested is not None:
        anchor = last_ingested - dt.timedelta(days=opts.repull_days)
    else:
        # Nothing ingested yet: pull only the re-pull window; history needs --backfill.
        anchor = end - dt.timedelta(days=opts.repull_days)
    return anchor.replace(day=1), end


def ensure_city_row(repo: CitiesRepo, city: CityConfig, *, included: bool = True) -> None:
    """Tables reference cities: create the row if missing. ``included=True`` also marks an
    existing row included; ``included=False`` never changes an existing row."""
    existing = repo.get(city.slug)
    if existing is None:
        repo.upsert(
            [
                CityRecord(
                    slug=city.slug,
                    name=city.name,
                    state=city.state,
                    fips=city.fips,
                    lat=city.lat,
                    lon=city.lon,
                    adapter=city.adapter,
                    dataset_ref=city.dataset_ref,
                    history_start=city.history_start,
                    included=included,
                )
            ]
        )
    elif included and not existing.included:
        repo.upsert([replace(existing, included=True)])


def ingest_city(
    city: CityConfig,
    verified: VerifiedCity,
    *,
    adapter: CityAdapter,
    archive: RawArchive,
    cities_repo: CitiesRepo,
    counts_repo: DailyCountsRepo,
    offenses: OffensesConfig,
    opts: IngestOptions,
) -> CityIngestResult:
    """Fetch + archive + aggregate one city. Raises on failure (the caller records it)."""
    result = CityIngestResult(slug=city.slug, ok=False)
    start, end = plan_window(city, verified.gtav_eligible, opts, counts_repo.last_date(city.slug))
    result.start, result.end = start, end
    repull_from = (opts.today - dt.timedelta(days=opts.repull_days)).replace(day=1)

    # Phase 1: fetch whole months, replace archive files atomically.
    months = list(iter_months(start, end))
    latest: dt.date | None = None
    for m in months:
        lo, hi = max(m, start), min(month_end(m), end)
        if opts.mode == "backfill" and m < repull_from and archive.exists(city.slug, m):
            result.months_skipped += 1
            month_latest = archive.max_date(city.slug, m)
        else:
            stats = FetchStats()
            table = concat_batches(adapter.fetch(city, lo, hi, stats))
            archive.write_month(city.slug, m, table)
            result.months_fetched += 1
            result.rows += table.num_rows
            col = table.column("occurred_date").to_pylist()
            month_latest = max(col) if col else None
        if month_latest is not None and (latest is None or month_latest > latest):
            latest = month_latest
    result.last_occurrence = latest

    # Phase 2: aggregate from the archive and upsert. Nothing incident-level is stored.
    ensure_city_row(cities_repo, city)
    mapper = OffenseMapper(city.offense_map)
    unmapped_values: dict[str, int] = {}
    if latest is not None:
        for m in months:
            lo, hi = max(m, start), min(month_end(m), end, latest)
            if lo > hi:
                continue
            agg = aggregate_daily(
                city.slug,
                archive.read_month(city.slug, m),
                mapper,
                mapped_groups=city.mapped_groups,
                aggregates=offenses.aggregates,
                cover_start=lo,
                cover_end=hi,
            )
            result.counts_upserted += counts_repo.upsert(agg.counts)
            result.unmapped += agg.mapping.unmapped
            result.duplicates += agg.duplicates
            for value, n in agg.mapping.unmapped_values.items():
                unmapped_values[value] = unmapped_values.get(value, 0) + n
    result.top_unmapped = sorted(unmapped_values.items(), key=lambda kv: (-kv[1], kv[0]))[:10]

    stale = latest is None or (opts.today - latest).days > opts.stale_after_days
    result.status = "stale" if stale else "ok"
    result.ok = True
    return result


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:_MAX_ERROR_CHARS]


def ingest_cities(
    targets: Sequence[tuple[CityConfig, VerifiedCity]],
    *,
    adapter_for: Callable[[CityConfig], CityAdapter],
    archive: RawArchive,
    cities_repo: CitiesRepo,
    counts_repo: DailyCountsRepo,
    freshness_repo: FreshnessRepo,
    offenses: OffensesConfig,
    opts: IngestOptions,
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    on_result: Callable[[CityIngestResult], None] | None = None,
) -> IngestSummary:
    results: list[CityIngestResult] = []
    for city, verified in targets:
        try:
            res = ingest_city(
                city,
                verified,
                adapter=adapter_for(city),
                archive=archive,
                cities_repo=cities_repo,
                counts_repo=counts_repo,
                offenses=offenses,
                opts=opts,
            )
        except Exception as exc:  # one city must never abort the others
            res = CityIngestResult(slug=city.slug, ok=False, status="error", error=_error_text(exc))
        if opts.until is None or opts.until >= opts.today:
            # A bounded historical pull says nothing about current freshness: recording it
            # would make the city look stale to the live analysis.
            _record_freshness(freshness_repo, cities_repo, city, res, now())
        results.append(res)
        if on_result is not None:
            on_result(res)
    return IngestSummary(results)


def _record_freshness(
    freshness_repo: FreshnessRepo,
    cities_repo: CitiesRepo,
    city: CityConfig,
    res: CityIngestResult,
    checked_at: dt.datetime,
) -> None:
    if res.status == "error":
        # Keep the last known occurrence date so freshness stays meaningful after a failure.
        prev = freshness_repo.latest(FRESHNESS_SOURCE, city.slug)
        res.last_occurrence = prev.last_occurrence_date if prev else None
        try:
            ensure_city_row(cities_repo, city)  # source_freshness references cities too
        except Exception as exc:  # pragma: no cover - storage down: nothing more to do
            res.error = f"{res.error}; {_error_text(exc)}"[:_MAX_ERROR_CHARS]
            return
    freshness_repo.record(
        FreshnessRecord(
            source=FRESHNESS_SOURCE,
            city_slug=city.slug,
            last_occurrence_date=res.last_occurrence,
            rows=res.rows,
            unmapped=res.unmapped,
            status=res.status,
            error=res.error,
            checked_at=checked_at,
        )
    )
