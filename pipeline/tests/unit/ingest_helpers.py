"""Fake portal adapters and city fixtures for ingest tests (no network)."""

import datetime as dt
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from adapter_helpers import make_city

from gta6fx.cities_verify import VerifiedCity
from gta6fx.config.registry import CityConfig
from gta6fx.ingest.base import FetchStats, RawIncidentBatch, make_batch

D = dt.date

#: Maps four base groups (enough to pass PRD §4.3); burglary/MVT are unmapped on purpose.
OFFENSE_MAP = [
    {"match": "HOM", "group": "homicide"},
    {"match": "ASLT", "group": "aggravated_assault"},
    {"match": "ROB", "group": "robbery"},
    {"regex": "THEFT.*", "group": "larceny_theft"},
]

type Row = tuple[str | None, dt.date, str | None]


def ingest_city(slug: str = "testville", **kw: Any) -> CityConfig:
    return make_city(slug=slug, name=slug.title(), offense_map=OFFENSE_MAP, **kw)


def verified(city: CityConfig, gtav: bool = False) -> VerifiedCity:
    return VerifiedCity(
        slug=city.slug,
        name=city.name,
        adapter=city.adapter,
        latest_occurrence=D(2026, 11, 15),
        history_ratio=1.0,
        groups=sorted(city.mapped_groups),
        gtav_eligible=gtav,
    )


@dataclass
class FakeAdapter:
    """Serves ``rows`` filtered to the requested window, in small pages."""

    rows: list[Row] = field(default_factory=list)
    page_size: int = 3
    fail: Exception | None = None
    calls: list[tuple[dt.date, dt.date]] = field(default_factory=list)

    def fetch(
        self,
        city: CityConfig,
        start: dt.date,
        end: dt.date,
        stats: FetchStats | None = None,
    ) -> Iterator[RawIncidentBatch]:
        self.calls.append((start, end))
        if self.fail is not None:
            raise self.fail
        hits = [r for r in self.rows if start <= r[1] <= end]
        for i in range(0, len(hits), self.page_size):
            page = hits[i : i + self.page_size]
            if stats is not None:
                stats.pages += 1
                stats.rows_kept += len(page)
            yield make_batch([r[0] for r in page], [r[1] for r in page], [r[2] for r in page])
