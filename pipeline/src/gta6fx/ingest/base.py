"""City adapter contract and the normalized raw-incident batch (PRD §4.4).

Batches are pyarrow tables with exactly three columns. Nothing else from the
source (addresses, coordinates, narratives) is ever selected or carried.
"""

import datetime as dt
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, cast, runtime_checkable
from zoneinfo import ZoneInfo

import pyarrow as pa

from gta6fx.config.registry import CityConfig, TimestampKind

RAW_SCHEMA = pa.schema(
    [
        pa.field("source_id", pa.string(), nullable=True),
        pa.field("occurred_date", pa.date32(), nullable=False),
        pa.field("raw_offense", pa.string(), nullable=True),
    ]
)

#: A pyarrow Table with ``RAW_SCHEMA``.
type RawIncidentBatch = pa.Table


class AdapterError(RuntimeError):
    """A source returned data the adapter cannot use (bad config, wrong shape)."""


@dataclass
class FetchStats:
    """Counters an adapter fills while fetching; rows are never dropped silently."""

    pages: int = 0
    rows_seen: int = 0
    rows_kept: int = 0
    rows_bad_date: int = 0
    rows_out_of_window: int = 0


@runtime_checkable
class CityAdapter(Protocol):
    def fetch(
        self,
        city: CityConfig,
        start: dt.date,
        end: dt.date,
        stats: FetchStats | None = None,
    ) -> Iterator[RawIncidentBatch]:
        """Yield batches of incidents whose local occurrence date is in [start, end]."""
        ...


def make_batch(
    source_ids: Sequence[str | None],
    dates: Sequence[dt.date],
    offenses: Sequence[str | None],
) -> RawIncidentBatch:
    table = pa.Table.from_arrays(
        [
            pa.array(source_ids, type=pa.string()),
            pa.array(dates, type=pa.date32()),
            pa.array(offenses, type=pa.string()),
        ],
        schema=RAW_SCHEMA,
    )
    return cast(RawIncidentBatch, table)


def parse_local_date(value: object, tz: ZoneInfo, kind: TimestampKind) -> dt.date | None:
    """Convert a source timestamp to the city's local *occurrence* date.

    Accepts ISO dates/datetimes, ``T`` or space separators, ``Z``/offsets, and
    over-long fractional seconds (e.g. Dallas' ``.0000000``). Returns ``None``
    for anything unparseable.

    - ``floating``: naive values are local time; zone-aware values are converted
    - ``utc``: naive values are UTC; everything is converted to ``tz``
    - ``wallclock``: the value is local wall-clock time even if it carries a zone
      suffix (some portals append ``+00``/``Z`` to local times, or encode local
      time as epoch milliseconds); the zone is ignored
    - integers/floats are epoch milliseconds (ArcGIS)
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return epoch_ms_to_local_date(value, tz, kind)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if len(text) == 10:
        try:
            return dt.date.fromisoformat(text)
        except ValueError:
            return None
    text = text.replace(" ", "T", 1)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # Trim fractional seconds beyond microseconds: 2026-11-01T00:00:00.0000000[+hh:mm]
    if "." in text:
        head, frac = text.split(".", 1)
        digits = "".join(ch for ch in frac if ch.isdigit())
        suffix = frac[len(digits) :]
        text = f"{head}.{digits[:6].ljust(6, '0')}{suffix}" if digits else head + suffix
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if kind == "wallclock":
        return parsed.date()
    if parsed.tzinfo is not None:
        return parsed.astimezone(tz).date()
    if kind == "utc":
        return parsed.replace(tzinfo=dt.UTC).astimezone(tz).date()
    return parsed.date()


def epoch_ms_to_local_date(value: float, tz: ZoneInfo, kind: TimestampKind) -> dt.date | None:
    """Epoch milliseconds -> local date. ``wallclock`` means the epoch encodes local time."""
    try:
        instant = dt.datetime.fromtimestamp(value / 1000, dt.UTC)
    except (OverflowError, OSError, ValueError):
        return None
    if kind == "wallclock":
        return instant.date()
    return instant.astimezone(tz).date()


def text_or_none(value: object) -> str | None:
    """Normalize ids/offense values: sources omit nulls and mix numbers and strings."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # ArcGIS Double ids: 20260262691.0 -> "20260262691"
    text = str(value).strip()
    return text or None


def rows_to_batch(
    rows: Iterable[object],
    *,
    city: CityConfig,
    id_field: str | None,
    start: dt.date,
    end: dt.date,
    stats: FetchStats,
) -> RawIncidentBatch | None:
    """Normalize one page of source rows; returns ``None`` when nothing is kept."""
    assert city.date_field is not None
    assert city.offense_field is not None
    tz = city.tz
    ids: list[str | None] = []
    dates: list[dt.date] = []
    offenses: list[str | None] = []
    for row in rows:
        if not isinstance(row, Mapping):
            stats.rows_bad_date += 1
            continue
        local = parse_local_date(row.get(city.date_field), tz, city.timestamp_kind)
        if local is None:
            stats.rows_bad_date += 1
            continue
        if not start <= local <= end:
            stats.rows_out_of_window += 1
            continue
        ids.append(text_or_none(row.get(id_field)) if id_field else None)
        dates.append(local)
        offenses.append(text_or_none(row.get(city.offense_field)))
    if not ids:
        return None
    stats.rows_kept += len(ids)
    return make_batch(ids, dates, offenses)


def widened_window(start: dt.date, end: dt.date) -> tuple[dt.date, dt.date]:
    """Server-side bounds [lo, hi) one day wider than [start, end] on each side.

    Rows are filtered to the exact local window after timestamps are converted,
    so UTC-stored values near midnight are never lost.
    """
    if start > end:
        raise ValueError("start must be <= end")
    return start - dt.timedelta(days=1), end + dt.timedelta(days=2)


# --------------------------------------------------------------------------------------
# verification probes (PRD §4.3): cheap server-side aggregates, no incident rows
# --------------------------------------------------------------------------------------


@runtime_checkable
class DatasetProbe(Protocol):
    def count(self, city: CityConfig, start: dt.date, end: dt.date) -> int:
        """Rows with occurrence date in [start, end] across all relevant datasets."""
        ...

    def latest(self, city: CityConfig, as_of: dt.date) -> dt.date | None:
        """Most recent local occurrence date on or before ``as_of`` (current dataset)."""
        ...

    def offense_counts(self, city: CityConfig, start: dt.date, end: dt.date) -> dict[str, int]:
        """Row counts by raw offense value for [start, end]."""
        ...


def merge_counts(parts: Iterable[Mapping[str, int]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for part in parts:
        for k, v in part.items():
            out[k] = out.get(k, 0) + v
    return out
