"""`gta6fx ingest national`: RTCI (monthly cadence) + Census, and FBI CDE with ``--fbi``.

Each source records one ``source_freshness`` row per run (per city for FBI). A
failing source is recorded and reported but does not stop the others.
"""

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from gta6fx.config.registry import CityConfig, OffensesConfig
from gta6fx.db.records import FreshnessRecord, FreshnessStatusStr
from gta6fx.db.repositories import Repositories
from gta6fx.ingest.census import apply_population, load_population
from gta6fx.ingest.city_ingest import ensure_city_row
from gta6fx.ingest.fbi import FbiClient
from gta6fx.ingest.http import HttpClient
from gta6fx.ingest.rtci import download_latest, month_end, parse_national, should_fetch
from gta6fx.transform.sanity import (
    CityStatus,
    SanityRow,
    compare,
    complete_year_totals,
)

_MAX_ERROR_CHARS = 500
FBI_DEFAULT_FIRST_YEAR = 2021  # training window start (PRD §5.1)


def _err(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:_MAX_ERROR_CHARS]


@dataclass
class SourceOutcome:
    source: str
    status: FreshnessStatusStr | None  # None = skipped (cadence)
    detail: str = ""
    error: str | None = None


def ingest_rtci(
    http: HttpClient,
    repos: Repositories,
    offenses: OffensesConfig,
    *,
    now: dt.datetime,
    force: bool = False,
    stale_after_days: int = 75,
) -> SourceOutcome:
    """Monthly: skip if already fetched this UTC month unless ``force``."""
    if not should_fetch(repos.rtci.last_fetched(), now, force=force):
        return SourceOutcome("rtci", None, "already fetched this month (use --force)")
    try:
        dl = download_latest(http)
        parsed = parse_national(dl.text, offenses.aggregates, now)
        if not parsed.records:
            raise RuntimeError("no national rows in the Crime Index CSV")
        repos.rtci.upsert(parsed.records)
    except Exception as exc:
        repos.freshness.record(
            FreshnessRecord("rtci", None, None, 0, "error", now, error=_err(exc))
        )
        return SourceOutcome("rtci", "error", error=_err(exc))
    last = month_end(parsed.months[-1])
    # Published with a ~1-month lag (PRD §4.1), so stale means > ~2.5 months behind.
    status: FreshnessStatusStr = "stale" if (now.date() - last).days > stale_after_days else "ok"
    repos.freshness.record(FreshnessRecord("rtci", None, last, len(parsed.records), status, now))
    gaps = f", {len(parsed.missing_months)} missing months" if parsed.missing_months else ""
    return SourceOutcome(
        "rtci",
        status,
        f"{len(parsed.months)} months {parsed.months[0]:%Y-%m}..{parsed.months[-1]:%Y-%m}"
        f"{gaps} from {dl.url.rsplit('/', 1)[-1]}",
    )


def ingest_census(
    repos: Repositories, cities: Sequence[CityConfig], *, now: dt.datetime
) -> SourceOutcome:
    try:
        rows = load_population()
        res = apply_population(
            rows, cities=cities, cities_repo=repos.cities, states_repo=repos.states
        )
    except Exception as exc:
        repos.freshness.record(
            FreshnessRecord("census_pep", None, None, 0, "error", now, error=_err(exc))
        )
        return SourceOutcome("census_pep", "error", error=_err(exc))
    year = max(r.year for r in rows)
    status: FreshnessStatusStr = "stale" if res.missing_cities else "ok"
    repos.freshness.record(
        FreshnessRecord(
            "census_pep",
            None,
            dt.date(year, 7, 1),  # PEP estimates are for July 1
            res.states + res.cities,
            status,
            now,
            error=f"no population for {', '.join(res.missing_cities)}"
            if res.missing_cities
            else None,
        )
    )
    return SourceOutcome(
        "census_pep", status, f"vintage {year}: {res.states} states, {res.cities} cities"
    )


@dataclass
class FbiOutcome:
    outcomes: list[SourceOutcome] = field(default_factory=list)
    sanity: list[SanityRow] = field(default_factory=list)
    statuses: list[CityStatus] = field(default_factory=list)
    requests: int = 0


def ingest_fbi(
    client: FbiClient,
    repos: Repositories,
    cities: Sequence[CityConfig],
    offenses: OffensesConfig,
    *,
    first_year: int,
    last_year: int,
    now: dt.datetime,
    on_city: Callable[[SourceOutcome], None] | None = None,
) -> FbiOutcome:
    """Fetch annual counts per city ORI, store them, and compare with our daily counts."""
    out = FbiOutcome()
    groups = list(offenses.groups)
    for city in cities:
        if city.ori is None:
            out.statuses.append(CityStatus(city.slug, city.name, None, "no ORI configured"))
            continue
        try:
            res = client.agency_annual(
                city.ori,
                first_year,
                last_year,
                fetched_at=now,
                city_slug=city.slug,
                aggregates=offenses.aggregates,
            )
            out.requests += res.requests
            ensure_city_row(repos.cities, city, included=False)
            repos.fbi.upsert(res.records)
        except Exception as exc:
            ensure_city_row(repos.cities, city, included=False)
            repos.freshness.record(
                FreshnessRecord("fbi_cde", city.slug, None, 0, "error", now, error=_err(exc))
            )
            oc = SourceOutcome(f"fbi_cde:{city.slug}", "error", error=_err(exc))
            out.outcomes.append(oc)
            out.statuses.append(
                CityStatus(city.slug, city.name, city.ori, f"FBI error: {oc.error}")
            )
            if on_city:
                on_city(oc)
            continue

        years = sorted({r.year for r in res.records})
        last = dt.date(years[-1], 12, 31) if years else None
        status: FreshnessStatusStr = "ok" if years else "stale"
        repos.freshness.record(
            FreshnessRecord("fbi_cde", city.slug, last, len(res.records), status, now)
        )
        ours = complete_year_totals(repos.daily_counts, city.slug, groups, years)
        rows = compare(city.slug, ours, res.records)
        out.sanity.extend(rows)
        if not res.records:
            note = "no FBI data for this ORI"
        elif not rows:
            note = "no complete ingested year overlaps FBI years (backfill needed)"
        else:
            warns = sum(r.warn for r in rows)
            note = f"compared {len({r.year for r in rows})} year(s), {warns} warning(s)"
        name = f" ({res.agency_name})" if res.agency_name else ""
        out.statuses.append(CityStatus(city.slug, city.name, city.ori, note + name))
        oc = SourceOutcome(f"fbi_cde:{city.slug}", status, note)
        out.outcomes.append(oc)
        if on_city:
            on_city(oc)
    return out
