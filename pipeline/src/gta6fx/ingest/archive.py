"""Raw Parquet archive: ``{raw_dir}/{city}/{yyyy}/{mm}.parquet`` (PRD §4.4).

Each file holds the normalized raw rows (``RAW_SCHEMA``: source_id,
occurred_date, raw_offense) pulled for one city-month, exactly as the adapter
returned them. It is the replay source for aggregation and disaster recovery,
and never leaves the VPS. A re-pull replaces the whole month file atomically
(write to a temp file in the same directory, then ``os.replace``), so readers
never see a half-written month.
"""

import datetime as dt
import os
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from gta6fx.ingest.base import RAW_SCHEMA, RawIncidentBatch


def month_start(day: dt.date) -> dt.date:
    return day.replace(day=1)


def month_end(day: dt.date) -> dt.date:
    if day.month == 12:
        return day.replace(day=31)
    return day.replace(month=day.month + 1, day=1) - dt.timedelta(days=1)


def iter_months(start: dt.date, end: dt.date) -> Iterator[dt.date]:
    """First day of every calendar month that overlaps [start, end]."""
    m = month_start(start)
    while m <= end:
        yield m
        m = month_end(m) + dt.timedelta(days=1)


def concat_batches(batches: Iterable[RawIncidentBatch]) -> pa.Table:
    tables = [b.cast(RAW_SCHEMA) for b in batches]
    if not tables:
        return RAW_SCHEMA.empty_table()
    return pa.concat_tables(tables)


class RawArchive:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, city_slug: str, month: dt.date) -> Path:
        return self.root / city_slug / f"{month.year:04d}" / f"{month.month:02d}.parquet"

    def exists(self, city_slug: str, month: dt.date) -> bool:
        return self.path(city_slug, month).is_file()

    def write_month(self, city_slug: str, month: dt.date, table: pa.Table) -> Path:
        """Atomically replace the month file. An empty table still marks the month as pulled."""
        if table.schema != RAW_SCHEMA:
            table = table.select(RAW_SCHEMA.names).cast(RAW_SCHEMA)
        target = self.path(city_slug, month)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}.", suffix=".tmp")
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            pq.write_table(table, tmp, compression="zstd")
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
        return target

    def read_month(self, city_slug: str, month: dt.date) -> pa.Table:
        table = pq.read_table(self.path(city_slug, month), schema=RAW_SCHEMA)
        return table

    def max_date(self, city_slug: str, month: dt.date) -> dt.date | None:
        col = pq.read_table(self.path(city_slug, month), columns=["occurred_date"]).column(0)
        value = pc.max(col).as_py() if len(col) else None
        return value if isinstance(value, dt.date) else None

    def months(self, city_slug: str) -> list[dt.date]:
        base = self.root / city_slug
        if not base.is_dir():
            return []
        out = []
        for f in base.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9].parquet"):
            out.append(dt.date(int(f.parent.name), int(f.stem), 1))
        return sorted(out)
