"""Raw incidents -> deduplicated daily counts per offense group (PRD §4.2, §4.4).

Steps for one city and one covered date range:

1. map ``raw_offense`` to a base group; unmapped rows are counted and reported
   and never enter any group or total
2. deduplicate on ``(city, source_id, offense_group)``; rows without a source id
   get a stable synthetic id (see ``synthetic_ids``)
3. count per (date, group) and emit an explicit row for *every* day in the
   covered range, zeros included, for each base group the city maps and each
   aggregate with at least one mapped component
4. aggregates (violent_total, property_total, all_total) are the sum of their
   mapped components, never mapped directly

Only these counts ever reach the database (privacy, PRD §9).
"""

import datetime as dt
import hashlib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import pyarrow as pa

from gta6fx.db.records import DailyCount
from gta6fx.transform.mapping import MappingReport, OffenseMapper


def synthetic_ids(
    city_slug: str, dates: Sequence[dt.date], offenses: Sequence[str | None]
) -> list[str]:
    """Stable SHA-256 ids for rows that have no source id.

    The normalized row is only (date, raw offense), so two genuine incidents can
    look identical. The k-th identical row gets ordinal k: identical re-pulls
    produce identical ids (idempotent), and genuine repeats are not collapsed.
    """
    seen: Counter[tuple[dt.date, str | None]] = Counter()
    out = []
    for d, o in zip(dates, offenses, strict=True):
        k = seen[(d, o)]
        seen[(d, o)] += 1
        payload = f"{city_slug}\x1f{d.isoformat()}\x1f{o if o is not None else ''}\x1f{k}"
        out.append("h:" + hashlib.sha256(payload.encode()).hexdigest())
    return out


@dataclass(frozen=True)
class DedupResult:
    dates: list[dt.date]
    groups: list[str]
    duplicates: int


def dedup_mapped(
    city_slug: str,
    source_ids: Sequence[str | None],
    dates: Sequence[dt.date],
    raw_offenses: Sequence[str | None],
    groups: Sequence[str | None],
) -> DedupResult:
    """Keep one row per (source_id, offense_group); unmapped rows are dropped here
    (they were already counted in the mapping report)."""
    null_idx = [i for i, s in enumerate(source_ids) if s is None]
    synth = synthetic_ids(
        city_slug, [dates[i] for i in null_idx], [raw_offenses[i] for i in null_idx]
    )
    ids: list[str] = [s if s is not None else "" for s in source_ids]
    for i, s in zip(null_idx, synth, strict=True):
        ids[i] = s

    seen: set[tuple[str, str]] = set()
    out_dates: list[dt.date] = []
    out_groups: list[str] = []
    dupes = 0
    for sid, d, g in zip(ids, dates, groups, strict=True):
        if g is None:
            continue
        key = (sid, g)
        if key in seen:
            dupes += 1
            continue
        seen.add(key)
        out_dates.append(d)
        out_groups.append(g)
    return DedupResult(out_dates, out_groups, dupes)


def output_groups(
    mapped_groups: Iterable[str], aggregates: Mapping[str, Sequence[str]]
) -> list[str]:
    """Base groups the city maps + aggregates with at least one mapped component."""
    base = sorted(set(mapped_groups))
    aggs = sorted(a for a, comps in aggregates.items() if set(comps) & set(base))
    return base + aggs


@dataclass(frozen=True)
class AggregateResult:
    counts: list[DailyCount]
    mapping: MappingReport
    duplicates: int
    rows_out_of_range: int
    max_date: dt.date | None = None
    group_totals: dict[str, int] = field(default_factory=dict)


def aggregate_daily(
    city_slug: str,
    table: pa.Table,
    mapper: OffenseMapper,
    *,
    mapped_groups: Iterable[str],
    aggregates: Mapping[str, Sequence[str]],
    cover_start: dt.date,
    cover_end: dt.date,
) -> AggregateResult:
    """Daily counts for every day in [cover_start, cover_end] (explicit zeros)."""
    if cover_start > cover_end:
        raise ValueError("cover_start must be <= cover_end")
    mapped_table, report = mapper.map_table(table)
    raw_dates: list[dt.date] = mapped_table.column("occurred_date").to_pylist()
    in_range = [cover_start <= d <= cover_end for d in raw_dates]

    def pick(col: str) -> list[object]:
        values: list[object] = mapped_table.column(col).to_pylist()
        return [v for v, keep in zip(values, in_range, strict=True) if keep]

    dedup = dedup_mapped(
        city_slug,
        pick("source_id"),  # type: ignore[arg-type]
        pick("occurred_date"),  # type: ignore[arg-type]
        pick("raw_offense"),  # type: ignore[arg-type]
        pick("offense_group"),  # type: ignore[arg-type]
    )

    groups = output_groups(mapped_groups, aggregates)
    base = [g for g in groups if g not in aggregates]
    per_day: Counter[tuple[dt.date, str]] = Counter(
        (d, g) for d, g in zip(dedup.dates, dedup.groups, strict=True) if g in base
    )

    counts: list[DailyCount] = []
    totals: Counter[str] = Counter()
    day = cover_start
    one = dt.timedelta(days=1)
    while day <= cover_end:
        today: dict[str, int] = {g: per_day.get((day, g), 0) for g in base}
        for agg in groups:
            if agg in aggregates:
                today[agg] = sum(today.get(c, 0) for c in aggregates[agg])
        for g in groups:
            counts.append(DailyCount(city_slug, day, g, today[g]))
            totals[g] += today[g]
        day += one

    return AggregateResult(
        counts=counts,
        mapping=report,
        duplicates=dedup.duplicates,
        rows_out_of_range=len(raw_dates) - sum(in_range),
        max_date=max(dedup.dates) if dedup.dates else None,
        group_totals=dict(totals),
    )
