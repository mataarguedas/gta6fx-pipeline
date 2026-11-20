"""CKAN datastore and Carto SQL API adapters (both speak PostgreSQL-flavoured SQL).

- CKAN: ``dataset_ref`` = ``host/<resource uuid>``; queried with
  ``/api/3/action/datastore_search_sql``; pages ordered by ``_id``.
- Carto: ``dataset_ref`` = ``host/<table>``; queried with ``/api/v2/sql``;
  pages ordered by ``cartodb_id``.

Only identifiers validated by the city registry (plain ``[A-Za-z_][A-Za-z0-9_]*``)
and ISO date literals are interpolated into SQL.
"""

import datetime as dt
from collections.abc import Iterator
from typing import Any

import httpx

from gta6fx.config.registry import CityConfig, split_ref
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


def q(identifier: str) -> str:
    """Double-quote an SQL identifier."""
    return '"' + identifier.replace('"', '""') + '"'


class _SqlPortalAdapter:
    kind: str = ""
    order_field: str = ""
    default_page_size: int = 10_000

    def __init__(self, http: HttpClient, *, page_size: int | None = None) -> None:
        size = page_size if page_size is not None else self.default_page_size
        if size < 1:
            raise ValueError("page_size must be positive")
        self._http = http
        self._page_size = size

    # -- portal specifics -----------------------------------------------------------
    def _endpoint(self, host: str) -> str:
        raise NotImplementedError

    def _params(self, sql: str) -> dict[str, str]:
        raise NotImplementedError

    def _rows(self, data: Any, url: str) -> list[Any]:
        raise NotImplementedError

    def _table(self, dataset_id: str) -> str:
        raise NotImplementedError

    # -- shared -----------------------------------------------------------------------
    def _check(self, city: CityConfig) -> tuple[str, str]:
        if city.adapter != self.kind:
            raise AdapterError(f"{city.slug} uses the {city.adapter} adapter, not {self.kind}")
        if city.date_field is None or city.offense_field is None:
            raise AdapterError(f"{city.slug}: date_field and offense_field are required")
        return city.date_field, city.offense_field

    def _transient(self, response: httpx.Response) -> bool:
        return False

    def _query(self, dataset_ref: str, sql: str) -> list[Any]:
        host, _ = split_ref(self.kind, dataset_ref)
        url = self._endpoint(host)
        data = self._http.get_json(url, params=self._params(sql), retry_if=self._transient)
        return self._rows(data, url)

    def _from(self, dataset_ref: str) -> str:
        _, dataset_id = split_ref(self.kind, dataset_ref)
        return self._table(dataset_id)

    @staticmethod
    def _between(date_field: str, lo: dt.date, hi_exclusive: dt.date) -> str:
        col = q(date_field)
        return f"{col} >= '{lo.isoformat()}' AND {col} < '{hi_exclusive.isoformat()}'"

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
            cols = ", ".join(q(f) for f in (seg.id_field, date_field, offense_field) if f)
            base = (
                f"SELECT {cols} FROM {self._from(seg.dataset_ref)} "
                f"WHERE {self._between(date_field, lo, hi)} ORDER BY {q(self.order_field)}"
            )
            offset = 0
            while True:
                rows = self._query(
                    seg.dataset_ref, f"{base} LIMIT {self._page_size} OFFSET {offset}"
                )
                stats.pages += 1
                stats.rows_seen += len(rows)
                batch = rows_to_batch(
                    rows, city=city, id_field=seg.id_field, start=start, end=end, stats=stats
                )
                if batch is not None:
                    yield batch
                if len(rows) < self._page_size:
                    break
                offset += self._page_size

    # -- DatasetProbe -------------------------------------------------------------------
    def count(self, city: CityConfig, start: dt.date, end: dt.date) -> int:
        date_field, _ = self._check(city)
        where = self._between(date_field, start, end + dt.timedelta(days=1))
        total = 0
        for seg in city.segments(start):
            rows = self._query(
                seg.dataset_ref,
                f"SELECT count(*) AS n FROM {self._from(seg.dataset_ref)} WHERE {where}",
            )
            total += int(rows[0]["n"]) if rows else 0
        return total

    def latest(self, city: CityConfig, as_of: dt.date) -> dt.date | None:
        date_field, _ = self._check(city)
        assert city.dataset_ref is not None
        hi = (as_of + dt.timedelta(days=1)).isoformat()
        rows = self._query(
            city.dataset_ref,
            f"SELECT max({q(date_field)}) AS hi FROM {self._from(city.dataset_ref)} "
            f"WHERE {q(date_field)} < '{hi}'",
        )
        value = rows[0].get("hi") if rows else None
        return parse_local_date(value, city.tz, city.timestamp_kind)

    def offense_counts(self, city: CityConfig, start: dt.date, end: dt.date) -> dict[str, int]:
        date_field, offense_field = self._check(city)
        where = self._between(date_field, start, end + dt.timedelta(days=1))
        parts = []
        for seg in city.segments(start):
            rows = self._query(
                seg.dataset_ref,
                f"SELECT {q(offense_field)} AS k, count(*) AS n FROM {self._from(seg.dataset_ref)} "
                f"WHERE {where} GROUP BY {q(offense_field)}",
            )
            parts.append({text_or_none(r.get("k")) or "": int(r["n"]) for r in rows})
        return merge_counts(parts)


class CkanAdapter(_SqlPortalAdapter):
    kind = "ckan"
    order_field = "_id"
    default_page_size = 10_000  # CKAN's default ckan.datastore.search.rows_max is 32000

    def _endpoint(self, host: str) -> str:
        return f"https://{host}/api/3/action/datastore_search_sql"

    def _params(self, sql: str) -> dict[str, str]:
        return {"sql": sql}

    def _table(self, dataset_id: str) -> str:
        return q(dataset_id)

    def _rows(self, data: Any, url: str) -> list[Any]:
        if not isinstance(data, dict) or not data.get("success"):
            raise AdapterError(f"CKAN query failed at {url}")
        records = data.get("result", {}).get("records")
        if not isinstance(records, list):
            raise AdapterError(f"CKAN response has no records list ({url})")
        return records


class CartoAdapter(_SqlPortalAdapter):
    kind = "carto"
    order_field = "cartodb_id"
    default_page_size = 10_000

    def _endpoint(self, host: str) -> str:
        return f"https://{host}/api/v2/sql"

    def _params(self, sql: str) -> dict[str, str]:
        return {"q": sql}

    def _table(self, dataset_id: str) -> str:
        return dataset_id  # validated identifier; Carto tables are unquoted lowercase

    def _transient(self, response: httpx.Response) -> bool:
        # Carto reports statement timeouts as HTTP 400 {"error": ["query_wait_timeout"]}.
        return response.status_code == 400 and b"timeout" in response.content

    def _rows(self, data: Any, url: str) -> list[Any]:
        if not isinstance(data, dict) or "error" in data:
            raise AdapterError(f"Carto query failed at {url}")
        rows = data.get("rows")
        if not isinstance(rows, list):
            raise AdapterError(f"Carto response has no rows list ({url})")
        return rows
