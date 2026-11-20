"""Socrata (SODA 2.x) city adapter.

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
    make_batch,
    parse_local_date,
)
from gta6fx.ingest.http import HttpClient

DEFAULT_PAGE_SIZE = 50_000  # SODA 2.1 maximum per request
APP_TOKEN_HEADER = "X-App-Token"


def resource_url(domain: str, dataset_id: str) -> str:
    return f"https://{domain}/resource/{dataset_id}.json"


def build_query(city: CityConfig, start: dt.date, end: dt.date) -> dict[str, str]:
    """SoQL parameters (without paging) for one city and inclusive date window."""
    if start > end:
        raise ValueError("start must be <= end")
    if city.date_field is None or city.offense_field is None:
        raise AdapterError(f"{city.slug}: date_field and offense_field are required")
    fields = [f for f in (city.id_field, city.date_field, city.offense_field) if f]
    lo = start - dt.timedelta(days=1)
    hi = end + dt.timedelta(days=2)  # exclusive upper bound
    where = f"{city.date_field} >= '{lo.isoformat()}' AND {city.date_field} < '{hi.isoformat()}'"
    return {"$select": ",".join(fields), "$where": where, "$order": ":id"}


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

    def fetch(
        self,
        city: CityConfig,
        start: dt.date,
        end: dt.date,
        stats: FetchStats | None = None,
    ) -> Iterator[RawIncidentBatch]:
        if city.adapter != "socrata":
            raise AdapterError(f"{city.slug} uses the {city.adapter} adapter, not socrata")
        ref = city.socrata_ref()
        url = resource_url(ref.domain, ref.dataset_id)
        query = build_query(city, start, end)
        stats = stats if stats is not None else FetchStats()
        tz = city.tz
        assert city.date_field is not None
        assert city.offense_field is not None

        offset = 0
        while True:
            params = {**query, "$limit": str(self._page_size), "$offset": str(offset)}
            page = self._http.get_json(url, params=params, headers=self._headers)
            if not isinstance(page, list):
                raise AdapterError(f"{city.slug}: expected a JSON array from {url}")
            stats.pages += 1
            stats.rows_seen += len(page)

            ids: list[str | None] = []
            dates: list[dt.date] = []
            offenses: list[str | None] = []
            for row in page:
                if not isinstance(row, dict):
                    stats.rows_bad_date += 1
                    continue
                local = parse_local_date(row.get(city.date_field), tz, city.timestamp_kind)
                if local is None:
                    stats.rows_bad_date += 1
                    continue
                if not start <= local <= end:
                    stats.rows_out_of_window += 1
                    continue
                ids.append(_text(row.get(city.id_field)) if city.id_field else None)
                dates.append(local)
                offenses.append(_text(row.get(city.offense_field)))

            if ids:
                stats.rows_kept += len(ids)
                yield make_batch(ids, dates, offenses)
            if len(page) < self._page_size:
                return
            offset += self._page_size


def _text(value: Any) -> str | None:
    """Socrata omits null fields and returns numbers as strings; normalize to str | None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None
