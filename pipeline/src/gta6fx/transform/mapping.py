"""Map raw source offense values to offense groups (PRD §4.2).

Rules come from a city's ``offense_map`` in cities.yaml and are tried in order
(first match wins). Values that match no rule are *unmapped*: they are kept out
of every group and total, but counted and reported by value so taxonomy drift
is visible. Nothing is dropped silently.
"""

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import pyarrow as pa
import pyarrow.compute as pc

from gta6fx.config.registry import OffenseRule

NULL_LABEL = "<null>"


@dataclass(frozen=True)
class MappingReport:
    total: int
    mapped: dict[str, int]
    unmapped: int
    unmapped_values: Counter[str] = field(default_factory=Counter)

    def top_unmapped(self, n: int = 10) -> list[tuple[str, int]]:
        return self.unmapped_values.most_common(n)


class OffenseMapper:
    def __init__(self, rules: Sequence[OffenseRule]) -> None:
        self._exact: list[tuple[int, str, str]] = []
        self._regex: list[tuple[int, re.Pattern[str], str]] = []
        for i, r in enumerate(rules):
            if r.match is not None:
                self._exact.append((i, r.match.strip().casefold(), r.group))
            else:
                assert r.regex is not None
                self._regex.append((i, re.compile(r.regex, re.IGNORECASE), r.group))
        self._cache: dict[str | None, str | None] = {}

    def map_value(self, raw: str | None) -> str | None:
        if raw in self._cache:
            return self._cache[raw]
        result: str | None = None
        if raw is not None:
            value = raw.strip()
            folded = value.casefold()
            candidates: list[tuple[int, str]] = [
                (i, g) for i, m, g in self._exact if m == folded
            ] + [(i, g) for i, rx, g in self._regex if rx.fullmatch(value)]
            if candidates:
                result = min(candidates)[1]  # earliest rule in file order wins
        self._cache[raw] = result
        return result

    def map_values(self, raws: Iterable[str | None]) -> list[str | None]:
        return [self.map_value(r) for r in raws]

    def map_table(
        self, table: pa.Table, column: str = "raw_offense"
    ) -> tuple[pa.Table, MappingReport]:
        """Return ``table`` with an ``offense_group`` column (null when unmapped) + report."""
        raws = table.column(column)
        uniques = pc.unique(raws).to_pylist()
        lookup = {u: self.map_value(u) for u in uniques}
        groups = pa.array([lookup[v] for v in raws.to_pylist()], type=pa.string())
        out = table.append_column("offense_group", groups)

        mapped: Counter[str] = Counter()
        unmapped_values: Counter[str] = Counter()
        counts = pc.value_counts(raws).to_pylist()
        for item in counts:
            value, n = item["values"], item["counts"]
            group = lookup[value]
            if group is None:
                unmapped_values[NULL_LABEL if value is None else value] += n
            else:
                mapped[group] += n
        report = MappingReport(
            total=table.num_rows,
            mapped=dict(sorted(mapped.items())),
            unmapped=sum(unmapped_values.values()),
            unmapped_values=unmapped_values,
        )
        return out, report
