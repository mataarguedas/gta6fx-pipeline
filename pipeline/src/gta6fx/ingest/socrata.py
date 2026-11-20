"""Socrata (SODA 2.x) city adapter and verification probe.

Pages with ``$limit``/``$offset`` ordered by the system ``:id`` column (stable
across pages), filters by occurrence date with ``$where``, and selects only the
id, date, and offense columns.

Date window: the ``$where`` bounds are widened by one day on each side so that
UTC-stored or zone-aware timestamps near midnight are not lost; rows are then
kept only if their *local* occurrence date is in ``[start, end]`` (inclusive).
Date-only literals are used so the same filter works for calendar_date and for
text columns such as Dallas' ``date1``.
"""

import datetime as dt
from collections.abc import Iterator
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

DEFAULT_PAGE_SIZE = 50_000  # SODA 2.1 maximum per request
APP_TOKEN_HEADER = "X-App-Token"
GROUP_LIMIT = 50_000


def resource_url(domain: str, dataset_id: str) -> str:
    return f"https://{domain}/resource/{dataset_id}.json"


def _require_fields(city: CityConfig) -> tuple[str, str]:
    if city.date_field is None or city.offense_field is None:
        raise AdapterError(f"{city.slug}: date_field and offense_field are required")
    return city.date_field, city.offense_field


def build_query(
    city: CityConfig, start: dt.date, end: dt.date, *, id_field: str | None = None
) -> dict[str, str]:
    """SoQL parameters (without paging) for one dataset and an inclusive date window."""
    date_field, offense_field = _require_fields(city)
    id_field = id_field if id_field is not None else city.id_field
    lo, hi = widened_window(start, end)
    fields = [f for f in (id_field, date_field, offense_field) if f]
    where = f"{date_field} >= '{lo.isoformat()}' AND {date_field} < '{hi.isoformat()}'"
    return {"$select": ",".join(fields), "$where": where, "$order": ":id"}


def _exact_where(date_field: str, start: dt.date, end: dt.date) -> str:
    hi = end + dt.timedelta(days=1)
    return f"{date_field} >= '{start.isoformat()}' AND {date_field} < '{hi.isoformat()}'"


class SocrataAdapter:
    def __init__(
        self,
        http: HttpClient,
        *,
        app_token: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> None:
        if page_size < 1:
            raise ValueError("page_size must be positive")
        self._http = http
        self._headers = {APP_TOKEN_HEADER: app_token} if app_token else {}
        self._page_size = page_size

    def _check(self, city: CityConfig) -> None:
        if city.adapter != "socrata":
            raise AdapterError(f"{city.slug} uses the {city.adapter} adapter, not socrata")

    def _get(self, city: CityConfig, dataset_ref: str, params: dict[str, str]) -> list[Any]:
        ref = city.socrata_ref(dataset_ref)
        url = resource_url(ref.domain, ref.dataset_id)
        page = self._http.get_json(url, params=params, headers=self._headers)
        if not isinstance(page, list):
            raise AdapterError(f"{city.slug}: expected a JSON array from {url}")
        return page

    # -- CityAdapter --------------------------------------------------------------------
    def fetch(
        self,
        city: CityConfig,
        start: dt.date,
        end: dt.date,
        stats: FetchStats | None = None,
    ) -> Iterator[RawIncidentBatch]:
        self._check(city)
        stats = stats if stats is not None else FetchStats()
        for seg in city.segments(start):
            query = build_query(city, start, end, id_field=seg.id_field)
            offset = 0
            while True:
                params = {**query, "$limit": str(self._page_size), "$offset": str(offset)}
                page = self._get(city, seg.dataset_ref, params)
                stats.pages += 1
                stats.rows_seen += len(page)
                batch = rows_to_batch(
                    page, city=city, id_field=seg.id_field, start=start, end=end, stats=stats
                )
                if batch is not None:
                    yield batch
                if len(page) < self._page_size:
                    break
                offset += self._page_size

    # -- DatasetProbe -------------------------------------------------------------------
    def count(self, city: CityConfig, start: dt.date, end: dt.date) -> int:
        self._check(city)
        date_field, _ = _require_fields(city)
        total = 0
        for seg in city.segments(start):
            rows = self._get(
                city,
                seg.dataset_ref,
                {"$select": "count(*) AS n", "$where": _exact_where(date_field, start, end)},
            )
            total += int(rows[0]["n"]) if rows else 0
        return total

    def latest(self, city: CityConfig, as_of: dt.date) -> dt.date | None:
        self._check(city)
        date_field, _ = _require_fields(city)
        assert city.dataset_ref is not None
        hi = as_of + dt.timedelta(days=1)
        rows = self._get(
            city,
            city.dataset_ref,
            {"$select": f"max({date_field}) AS hi", "$where": f"{date_field} < '{hi.isoformat()}'"},
        )
        value = rows[0].get("hi") if rows else None
        return parse_local_date(value, city.tz, city.timestamp_kind)

    def offense_counts(self, city: CityConfig, start: dt.date, end: dt.date) -> dict[str, int]:
        self._check(city)
        date_field, offense_field = _require_fields(city)
        parts = []
        for seg in city.segments(start):
            rows = self._get(
                city,
                seg.dataset_ref,
                {
                    "$select": f"{offense_field} AS k, count(*) AS n",
                    "$where": _exact_where(date_field, start, end),
                    "$group": offense_field,
                    "$limit": str(GROUP_LIMIT),
                },
            )
            parts.append({text_or_none(r.get("k")) or "": int(r["n"]) for r in rows})
        return merge_counts(parts)
