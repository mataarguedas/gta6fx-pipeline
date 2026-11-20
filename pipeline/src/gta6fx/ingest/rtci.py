"""Real-Time Crime Index (now "Crime Index", AH Datalytics): national monthly counts.

Verified live on 2026-11-20:

- the project moved from realtimecrimeindex.com to https://crimeindex.org
- https://crimeindex.org/download links one CSV per release on S3, e.g.
  ``.../downloads/archive/crime_202609_1794938977.csv``; newer releases carry an
  upload timestamp, so the latest URL is discovered from the page every time
- each CSV holds the full history (2017-01 onward) for every agency (ORI ids)
  and aggregates (``us``, states, regions) by size class; the national full
  sample is ``id == "us"`` and ``size == "all"``
- ``<offense>_total`` columns are monthly counts; ``agencies`` is the sample size
- terms: credit the Crime Index and the agencies / state UCR programs, with the
  timeframe (see ``gta6fx.sources.RTCI``)

The RTCI ``violent_total`` includes rape, which is not in our taxonomy
(PRD §4.2), so our aggregates are recomputed from the mapped components.
"""

import csv
import datetime as dt
import io
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from gta6fx.db.records import RtciMonthlyRecord
from gta6fx.ingest.http import HttpClient

DOWNLOAD_PAGE = "https://crimeindex.org/download"

#: RTCI column prefix -> our base offense group
RTCI_COLUMNS: dict[str, str] = {
    "murder": "homicide",
    "assault": "aggravated_assault",
    "robbery": "robbery",
    "burglary": "burglary",
    "theft": "larceny_theft",
    "motor": "motor_vehicle_theft",
}

_CRIME_CSV = re.compile(
    r"https://crimeindex-data\.s3\.[a-z0-9-]+\.amazonaws\.com/downloads/archive/"
    r"crime_(?P<ym>\d{6})(?:_(?P<ts>\d+))?\.csv"
)


class RtciError(RuntimeError):
    """The download page or CSV did not have the expected shape."""


def latest_crime_csv_url(page_html: str) -> str:
    """Newest monthly crime CSV linked from the download page (by month, then upload ts)."""
    best: tuple[str, int, str] | None = None
    for m in _CRIME_CSV.finditer(page_html):
        key = (m["ym"], int(m["ts"] or 0), m.group(0))
        if best is None or key[:2] > best[:2]:
            best = key
    if best is None:
        raise RtciError("no crime CSV link found on the Crime Index download page")
    return best[2]


@dataclass
class RtciParseResult:
    records: list[RtciMonthlyRecord]
    months: list[dt.date]
    missing_months: list[dt.date] = field(default_factory=list)
    blank_values: int = 0


def _int_or_none(value: str | None) -> int | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def parse_national(
    csv_text: str,
    aggregates: Mapping[str, Iterable[str]],
    fetched_at: dt.datetime,
    *,
    area_id: str = "us",
    size: str = "all",
) -> RtciParseResult:
    """National full-sample rows -> one record per month x offense group.

    Blank component values are skipped (and counted); an aggregate is only
    written when all its components are present that month. Gaps between the
    first and last month are reported as ``missing_months``.
    """
    reader = csv.DictReader(io.StringIO(csv_text))
    needed = {"id", "size", "year", "month", "agencies"} | {f"{c}_total" for c in RTCI_COLUMNS}
    missing_cols = needed - set(reader.fieldnames or [])
    if missing_cols:
        raise RtciError(f"Crime Index CSV is missing columns: {sorted(missing_cols)}")

    records: list[RtciMonthlyRecord] = []
    months: set[dt.date] = set()
    blanks = 0
    for row in reader:
        if row["id"] != area_id or row["size"] != size:
            continue
        year, month = _int_or_none(row["year"]), _int_or_none(row["month"])
        if year is None or month is None or not 1 <= month <= 12:
            raise RtciError(f"bad year/month in Crime Index row: {row['year']!r}/{row['month']!r}")
        first = dt.date(year, month, 1)
        if first in months:
            raise RtciError(f"duplicate national row for {first:%Y-%m}")
        months.add(first)
        agencies = _int_or_none(row["agencies"])
        base: dict[str, int] = {}
        for col, group in RTCI_COLUMNS.items():
            value = _int_or_none(row[f"{col}_total"])
            if value is None:
                blanks += 1
                continue
            base[group] = value
        values: dict[str, int] = dict(base)
        for agg, comps in aggregates.items():
            comps = tuple(comps)
            if all(c in base for c in comps):
                values[agg] = sum(base[c] for c in comps)
        records.extend(
            RtciMonthlyRecord(
                month=first,
                offense_group=g,
                count=float(v),
                fetched_at=fetched_at,
                n_agencies=agencies,
            )
            for g, v in sorted(values.items())
        )

    ordered = sorted(months)
    missing: list[dt.date] = []
    if ordered:
        m = ordered[0]
        while m < ordered[-1]:
            if m not in months:
                missing.append(m)
            m = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return RtciParseResult(records, ordered, missing, blanks)


@dataclass(frozen=True)
class RtciDownload:
    url: str
    text: str


def download_latest(http: HttpClient, page_url: str = DOWNLOAD_PAGE) -> RtciDownload:
    page = http.get(page_url).text
    url = latest_crime_csv_url(page)
    return RtciDownload(url=url, text=http.get(url).text)


def month_end(first: dt.date) -> dt.date:
    nxt = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return nxt - dt.timedelta(days=1)


def should_fetch(last_fetched: dt.datetime | None, now: dt.datetime, *, force: bool) -> bool:
    """Monthly cadence: fetch at most once per UTC calendar month unless forced."""
    if force or last_fetched is None:
        return True
    last, cur = last_fetched.astimezone(dt.UTC), now.astimezone(dt.UTC)
    return (last.year, last.month) != (cur.year, cur.month)
