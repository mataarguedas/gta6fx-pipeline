"""ArcGIS FeatureServer/MapServer layer adapter and verification probe.

- ``dataset_ref`` is the full layer URL (``.../FeatureServer/<n>``).
- The layer's ``objectIdField`` and ``maxRecordCount`` are read once from the
  layer metadata (``?f=json``) and cached; pages are ordered by the object id
  so ``resultOffset`` paging is stable.
- Dates come back as epoch milliseconds. ``timestamp_kind`` says whether they
  are true UTC instants (``utc``) or local wall-clock time stored as if UTC
  (``wallclock``).
- ArcGIS reports query errors as HTTP 200 with an ``error`` object; those are
  raised as ``AdapterError``.
"""

import datetime as dt
import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from gta6fx.config.registry import CityConfig
from gta6fx.ingest.base import (
    AdapterError,
    FetchStats,
    RawIncidentBatch,
    merge_counts,
    parse_local_date,
    rows_to_batch,
    text_or_none,
    widened_window,
)
from gta6fx.ingest.http import HttpClient

DEFAULT_PAGE_SIZE = 2000


@dataclass(frozen=True)
class LayerInfo:
    oid_field: str
    max_records: int


def _ts(day: dt.date) -> str:
    return f"TIMESTAMP '{day.isoformat()} 00:00:00'"


def _stat(kind: str, field: str, out: str) -> dict[str, str]:
    return {"statisticType": kind, "onStatisticField": field, "outStatisticFieldName": out}


def date_where(date_field: str, lo: dt.date, hi_exclusive: dt.date) -> str:
    return f"{date_field} >= {_ts(lo)} AND {date_field} < {_ts(hi_exclusive)}"


class ArcGisAdapter:
    def __init__(self, http: HttpClient, *, page_size: int = DEFAULT_PAGE_SIZE) -> None:
        if page_size < 1:
            raise ValueError("page_size must be positive")
        self._http = http
        self._page_size = page_size
        self._layers: dict[str, LayerInfo] = {}

    def _check(self, city: CityConfig) -> tuple[str, str]:
        if city.adapter != "arcgis":
            raise AdapterError(f"{city.slug} uses the {city.adapter} adapter, not arcgis")
        if city.date_field is None or city.offense_field is None:
            raise AdapterError(f"{city.slug}: date_field and offense_field are required")
        return city.date_field, city.offense_field

    def _json(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        data = self._http.get_json(url, params={**params, "f": "json"})
        if not isinstance(data, dict):
            raise AdapterError(f"expected a JSON object from {url}")
        if "error" in data:
            err = data["error"] if isinstance(data["error"], dict) else {}
            raise AdapterError(f"ArcGIS error {err.get('code')}: {err.get('message')} ({url})")
        return data

    def layer(self, url: str) -> LayerInfo:
        if url not in self._layers:
            info = self._json(url, {})
            oid = info.get("objectIdField") or next(
                (f["name"] for f in info.get("fields", []) if f.get("type") == "esriFieldTypeOID"),
                None,
            )
            if not oid:
                raise AdapterError(f"layer has no object id field: {url}")
            max_records = int(info.get("maxRecordCount") or DEFAULT_PAGE_SIZE)
            self._layers[url] = LayerInfo(oid_field=str(oid), max_records=max_records)
        return self._layers[url]

    # -- CityAdapter --------------------------------------------------------------------
    def fetch(
        self,
        city: CityConfig,
        start: dt.date,
        end: dt.date,
        stats: FetchStats | None = None,
    ) -> Iterator[RawIncidentBatch]:
        date_field, offense_field = self._check(city)
        stats = stats if stats is not None else FetchStats()
        lo, hi = widened_window(start, end)
        for seg in city.segments(start):
            info = self.layer(seg.dataset_ref)
            size = min(self._page_size, info.max_records)
            fields = [f for f in (seg.id_field, date_field, offense_field) if f]
            offset = 0
            while True:
                data = self._json(
                    f"{seg.dataset_ref}/query",
                    {
                        "where": date_where(date_field, lo, hi),
                        "outFields": ",".join(fields),
                        "returnGeometry": "false",
                        "orderByFields": info.oid_field,
                        "resultOffset": str(offset),
                        "resultRecordCount": str(size),
                    },
                )
                features = data.get("features")
                if not isinstance(features, list):
                    raise AdapterError(f"{city.slug}: query returned no feature list")
                rows = [f.get("attributes") if isinstance(f, dict) else None for f in features]
                stats.pages += 1
                stats.rows_seen += len(rows)
                batch = rows_to_batch(
                    rows,
                    city=city,
                    id_field=seg.id_field,
                    start=start,
                    end=end,
                    stats=stats,
                )
                if batch is not None:
                    yield batch
                if not data.get("exceededTransferLimit") or not rows:
                    break
                offset += len(rows)

    # -- DatasetProbe -------------------------------------------------------------------
    def count(self, city: CityConfig, start: dt.date, end: dt.date) -> int:
        date_field, _ = self._check(city)
        where = date_where(date_field, start, end + dt.timedelta(days=1))
        total = 0
        for seg in city.segments(start):
            data = self._json(
                f"{seg.dataset_ref}/query", {"where": where, "returnCountOnly": "true"}
            )
            total += int(data.get("count", 0))
        return total

    def latest(self, city: CityConfig, as_of: dt.date) -> dt.date | None:
        date_field, _ = self._check(city)
        assert city.dataset_ref is not None
        stats = [
            {"statisticType": "max", "onStatisticField": date_field, "outStatisticFieldName": "hi"}
        ]
        data = self._json(
            f"{city.dataset_ref}/query",
            {
                "where": f"{date_field} < {_ts(as_of + dt.timedelta(days=2))}",
                "outStatistics": json.dumps(stats),
            },
        )
        features = data.get("features") or []
        if not features:
            return None
        attrs = {k.lower(): v for k, v in features[0].get("attributes", {}).items()}
        latest = parse_local_date(attrs.get("hi"), city.tz, city.timestamp_kind)
        # The +2 day bound tolerates UTC storage; never report a date after as_of.
        return min(latest, as_of) if latest else None

    def offense_counts(self, city: CityConfig, start: dt.date, end: dt.date) -> dict[str, int]:
        date_field, offense_field = self._check(city)
        where = date_where(date_field, start, end + dt.timedelta(days=1))
        stats = [
            {
                "statisticType": "count",
                "onStatisticField": offense_field,
                "outStatisticFieldName": "n",
            }
        ]
        parts = []
        for seg in city.segments(start):
            data = self._json(
                f"{seg.dataset_ref}/query",
                {
                    "where": where,
                    "outStatistics": json.dumps(stats),
                    "groupByFieldsForStatistics": offense_field,
                },
            )
            part: dict[str, int] = {}
            for feat in data.get("features") or []:
                attrs = feat.get("attributes", {})
                lowered = {k.lower(): v for k, v in attrs.items()}
                key = text_or_none(attrs.get(offense_field)) or ""
                part[key] = part.get(key, 0) + int(lowered.get("n") or 0)
            parts.append(part)
        return merge_counts(parts)
