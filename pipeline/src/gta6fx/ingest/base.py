"""City adapter contract and the normalized raw-incident batch (PRD §4.4).

Batches are pyarrow tables with exactly three columns. Nothing else from the
source (addresses, coordinates, narratives) is ever selected or carried.
"""

import datetime as dt
from collections.abc import Iterator, Sequence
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

    - zone-aware values are converted to ``tz``
    - naive values are local time when ``kind == "floating"``, UTC when ``"utc"``
    """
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
    if parsed.tzinfo is not None:
        return parsed.astimezone(tz).date()
    if kind == "utc":
        return parsed.replace(tzinfo=dt.UTC).astimezone(tz).date()
    return parsed.date()
