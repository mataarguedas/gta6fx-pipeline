"""FBI Crime Data Explorer API: annual agency counts for sanity checks (PRD §4.1).

Verified live on 2026-11-20 (with the public DEMO_KEY):

- ``GET https://api.usa.gov/crime/fbi/cde/summarized/agency/{ORI}/{CODE}?from=MM-YYYY&to=MM-YYYY``
- the api.data.gov key is sent as the ``X-Api-Key`` header, never in the URL, so
  it cannot leak through logged URLs or error messages
- ``offenses.actuals`` maps ``"<Agency name> Offenses"`` (and ``... Clearances``)
  to ``{"MM-YYYY": count}``; a multi-year range comes back in one response
- an unknown ORI returns HTTP 200 with no agency series (treated as "no data")
- codes used: HOM, ASS (aggravated assault), ROB, BUR, LAR, MVT

Annual counts are only stored for years with all 12 months reported, so partial
years never look like drops.
"""

import datetime as dt
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from gta6fx.db.records import FbiAnnualRecord
from gta6fx.ingest.http import HttpClient

BASE_URL = "https://api.usa.gov/crime/fbi/cde"

#: FBI CDE summarized offense code -> our base offense group
FBI_CODES: dict[str, str] = {
    "HOM": "homicide",
    "ASS": "aggravated_assault",
    "ROB": "robbery",
    "BUR": "burglary",
    "LAR": "larceny_theft",
    "MVT": "motor_vehicle_theft",
}


class FbiError(RuntimeError):
    """Missing key or an unexpected response shape."""


def year_chunks(first: int, last: int, size: int) -> Iterator[tuple[int, int]]:
    """Split [first, last] into inclusive year ranges of at most ``size`` years."""
    if size < 1:
        raise ValueError("size must be >= 1")
    y = first
    while y <= last:
        yield y, min(y + size - 1, last)
        y += size


def parse_agency_actuals(payload: Any) -> tuple[str | None, dict[str, int]]:
    """(agency name, {"MM-YYYY": count}) from a summarized/agency response."""
    try:
        actuals = payload["offenses"]["actuals"]
    except (KeyError, TypeError) as exc:
        raise FbiError("FBI CDE response has no offenses.actuals") from exc
    if actuals is None:  # unknown ORI or no submissions: HTTP 200 with null actuals
        return None, {}
    if not isinstance(actuals, Mapping):
        raise FbiError("FBI CDE offenses.actuals is not an object")
    for key, series in actuals.items():
        if not isinstance(key, str) or not key.endswith(" Offenses"):
            continue
        if not isinstance(series, Mapping):
            raise FbiError(f"FBI CDE series {key!r} is not an object")
        out: dict[str, int] = {}
        for month, value in series.items():
            if value is None:
                continue
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise FbiError(f"non-numeric FBI count for {month}: {value!r}")
            out[str(month)] = int(value)
        return key.removesuffix(" Offenses"), out
    return None, {}


def annual_totals(monthly: Mapping[str, int]) -> dict[int, int]:
    """Sum ``MM-YYYY`` counts by year, keeping only years with all 12 months."""
    by_year: dict[int, dict[int, int]] = {}
    for key, value in monthly.items():
        mm, _, yyyy = key.partition("-")
        if not (len(mm) == 2 and len(yyyy) == 4 and mm.isdigit() and yyyy.isdigit()):
            raise FbiError(f"bad FBI month key {key!r}")
        month, year = int(mm), int(yyyy)
        if not 1 <= month <= 12:
            raise FbiError(f"bad FBI month key {key!r}")
        by_year.setdefault(year, {})[month] = value
    return {y: sum(m.values()) for y, m in sorted(by_year.items()) if len(m) == 12}


@dataclass
class AgencyResult:
    ori: str
    agency_name: str | None = None
    records: list[FbiAnnualRecord] = field(default_factory=list)
    requests: int = 0
    incomplete_years: dict[str, list[int]] = field(default_factory=dict)


class FbiClient:
    def __init__(
        self,
        http: HttpClient,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        years_per_request: int = 5,
    ) -> None:
        if not api_key:
            raise FbiError("FBI_API_KEY is not set")
        self._http = http
        self._headers = {"X-Api-Key": api_key}
        self._base = base_url.rstrip("/")
        self._chunk = years_per_request

    def monthly(
        self, ori: str, code: str, first_year: int, last_year: int
    ) -> tuple[str | None, dict[str, int], int]:
        """All monthly counts for one agency x offense code, chunked by year range."""
        name: str | None = None
        out: dict[str, int] = {}
        requests = 0
        for lo, hi in year_chunks(first_year, last_year, self._chunk):
            payload = self._http.get_json(
                f"{self._base}/summarized/agency/{ori}/{code}",
                params={"from": f"01-{lo}", "to": f"12-{hi}"},
                headers=self._headers,
            )
            requests += 1
            chunk_name, series = parse_agency_actuals(payload)
            name = name or chunk_name
            out.update(series)
        return name, out, requests

    def agency_annual(
        self,
        ori: str,
        first_year: int,
        last_year: int,
        *,
        fetched_at: dt.datetime,
        city_slug: str | None,
        aggregates: Mapping[str, Iterable[str]],
    ) -> AgencyResult:
        result = AgencyResult(ori=ori)
        per_group: dict[str, dict[int, int]] = {}
        for code, group in FBI_CODES.items():
            name, monthly, n = self.monthly(ori, code, first_year, last_year)
            result.requests += n
            result.agency_name = result.agency_name or name
            totals = annual_totals(monthly)
            per_group[group] = totals
            seen_years = {int(k.split("-")[1]) for k in monthly}
            partial = sorted(seen_years - set(totals))
            if partial:
                result.incomplete_years[group] = partial
        for agg, comps in aggregates.items():
            comps = tuple(comps)
            years = set.intersection(*(set(per_group.get(c, {})) for c in comps))
            per_group[agg] = {y: sum(per_group[c][y] for c in comps) for y in sorted(years)}
        result.records = [
            FbiAnnualRecord(
                ori=ori,
                year=year,
                offense_group=group,
                count=count,
                fetched_at=fetched_at,
                city_slug=city_slug,
            )
            for group, years in sorted(per_group.items())
            for year, count in years.items()
        ]
        return result
