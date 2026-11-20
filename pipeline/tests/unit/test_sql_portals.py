"""CKAN and Carto adapter tests. Offline only: respx + responses recorded on 2026-11-20."""

import datetime as dt
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from adapter_helpers import http_client, make_city, params_of

from gta6fx.config.registry import load_cities
from gta6fx.ingest.base import AdapterError, CityAdapter, DatasetProbe, FetchStats
from gta6fx.ingest.http import HttpStatusError
from gta6fx.ingest.sql_portals import CartoAdapter, CkanAdapter, q
from gta6fx.transform.mapping import OffenseMapper

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "http"
D = dt.date
UUID = "0123abcd-0000-1111-2222-333344445555"
OLD_UUID = "aaaabbbb-0000-1111-2222-333344445555"
CKAN_URL = "https://data.example.gov/api/3/action/datastore_search_sql"
CARTO_URL = "https://carto.example.com/api/v2/sql"


def ckan_city(**kw: Any) -> Any:
    return make_city(
        **{
            "adapter": "ckan",
            "dataset_ref": f"data.example.gov/{UUID}",
            "timestamp_kind": "wallclock",
            **kw,
        }
    )


def carto_city(**kw: Any) -> Any:
    return make_city(**{"adapter": "carto", "dataset_ref": "carto.example.com/incidents", **kw})


def ckan_ok(records: list[dict[str, Any]]) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "result": {"records": records}})


def rec(case: str, when: str, code: str | None = "120") -> dict[str, Any]:
    return {"case_id": case, "occurred": when, "code": code}


def test_identifier_quoting() -> None:
    assert q("OCCURRED_ON_DATE") == '"OCCURRED_ON_DATE"'
    assert q('a"b') == '"a""b"'


# --------------------------------------------------------------------------------------
# CKAN
# --------------------------------------------------------------------------------------


@respx.mock
def test_ckan_paging_and_sql() -> None:
    route = respx.get(CKAN_URL).mock(
        side_effect=[
            ckan_ok([rec(f"a{i}", "2026-11-19 10:00:00+00") for i in range(2)]),
            ckan_ok([rec("b0", "2026-11-19 11:00:00+00")]),
        ]
    )
    stats = FetchStats()
    batches = list(
        CkanAdapter(http_client(), page_size=2).fetch(
            ckan_city(), D(2026, 11, 19), D(2026, 11, 19), stats
        )
    )
    assert sum(b.num_rows for b in batches) == 3
    sqls = [params_of(c)["sql"] for c in route.calls]
    assert sqls[0] == (
        f'SELECT "case_id", "occurred", "code" FROM "{UUID}" '
        "WHERE \"occurred\" >= '2026-11-18' AND \"occurred\" < '2026-11-21' "
        'ORDER BY "_id" LIMIT 2 OFFSET 0'
    )
    assert sqls[1].endswith("LIMIT 2 OFFSET 2")
    assert stats.pages == 2


@respx.mock
def test_ckan_wallclock_ignores_bogus_utc_suffix() -> None:
    # Boston: "23:30:00+00" is 23:30 local, not UTC (which would be 18:30 EST).
    respx.get(CKAN_URL).mock(
        return_value=ckan_ok(
            [rec("x", "2026-11-19 23:30:00+00"), rec("y", "2026-11-20 00:30:00+00")]
        )
    )
    (batch,) = CkanAdapter(http_client()).fetch(ckan_city(), D(2026, 11, 19), D(2026, 11, 19))
    assert batch.column("source_id").to_pylist() == ["x"]


@respx.mock
def test_ckan_failure_raises() -> None:
    respx.get(CKAN_URL).mock(return_value=httpx.Response(200, json={"success": False}))
    with pytest.raises(AdapterError, match="CKAN"):
        list(CkanAdapter(http_client()).fetch(ckan_city(), D(2026, 1, 1), D(2026, 1, 1)))


@respx.mock
def test_ckan_http_error_is_typed() -> None:
    respx.get(CKAN_URL).mock(return_value=httpx.Response(409, json={"success": False}))
    with pytest.raises(HttpStatusError):
        list(CkanAdapter(http_client()).fetch(ckan_city(), D(2026, 1, 1), D(2026, 1, 1)))


@respx.mock
def test_ckan_archives_and_probes() -> None:
    city = ckan_city(
        archives=[{"dataset_ref": f"data.example.gov/{OLD_UUID}", "covers_until": "2022-12-31"}]
    )

    def respond(request: httpx.Request) -> httpx.Response:
        sql = request.url.params["sql"]
        table_old = OLD_UUID in sql
        if "count(*) AS n FROM" in sql and "GROUP BY" not in sql:
            return ckan_ok([{"n": 3 if table_old else 10}])
        if "max(" in sql:
            return ckan_ok([{"hi": "2026-11-18 22:00:00+00"}])
        return ckan_ok([{"k": "120", "n": 1 if table_old else 4}, {"k": None, "n": 2}])

    respx.get(CKAN_URL).mock(side_effect=respond)
    adapter = CkanAdapter(http_client())
    assert adapter.count(city, D(2022, 7, 1), D(2022, 7, 31)) == 13
    assert adapter.count(city, D(2023, 7, 1), D(2023, 7, 31)) == 10
    assert adapter.latest(city, D(2026, 11, 20)) == D(2026, 11, 18)
    assert adapter.offense_counts(city, D(2022, 1, 1), D(2022, 12, 31)) == {"120": 5, "": 4}


# --------------------------------------------------------------------------------------
# Carto
# --------------------------------------------------------------------------------------


@respx.mock
def test_carto_paging_and_sql() -> None:
    route = respx.get(CARTO_URL).mock(
        side_effect=[
            httpx.Response(200, json={"rows": [rec("a", "2026-11-19"), rec("b", "2026-11-19")]}),
            httpx.Response(200, json={"rows": []}),
        ]
    )
    batches = list(
        CartoAdapter(http_client(), page_size=2).fetch(
            carto_city(), D(2026, 11, 19), D(2026, 11, 19)
        )
    )
    assert sum(b.num_rows for b in batches) == 2
    sqls = [params_of(c)["q"] for c in route.calls]
    assert 'FROM incidents WHERE "occurred"' in sqls[0]
    assert 'ORDER BY "cartodb_id" LIMIT 2 OFFSET 0' in sqls[0]
    assert sqls[1].endswith("LIMIT 2 OFFSET 2")


@respx.mock
def test_carto_timeout_400_is_retried() -> None:
    route = respx.get(CARTO_URL).mock(
        side_effect=[
            httpx.Response(400, json={"error": ["query_wait_timeout"]}),
            httpx.Response(200, json={"rows": [{"n": 7}]}),
        ]
    )
    assert CartoAdapter(http_client()).count(carto_city(), D(2026, 1, 1), D(2026, 1, 31)) == 7
    assert route.call_count == 2


@respx.mock
def test_carto_other_400_is_not_retried() -> None:
    route = respx.get(CARTO_URL).mock(
        return_value=httpx.Response(400, json={"error": ['column "x" does not exist']})
    )
    with pytest.raises(HttpStatusError):
        CartoAdapter(http_client()).count(carto_city(), D(2026, 1, 1), D(2026, 1, 31))
    assert route.call_count == 1


@respx.mock
def test_carto_error_body_raises() -> None:
    respx.get(CARTO_URL).mock(return_value=httpx.Response(200, json={"error": ["nope"]}))
    with pytest.raises(AdapterError, match="Carto"):
        list(CartoAdapter(http_client()).fetch(carto_city(), D(2026, 1, 1), D(2026, 1, 1)))


def test_wrong_adapter_kind() -> None:
    with pytest.raises(AdapterError, match="not carto"):
        list(CartoAdapter(http_client()).fetch(ckan_city(), D(2026, 1, 1), D(2026, 1, 1)))


def test_protocols() -> None:
    for adapter in (CkanAdapter(http_client()), CartoAdapter(http_client())):
        assert isinstance(adapter, CityAdapter)
        assert isinstance(adapter, DatasetProbe)


# --------------------------------------------------------------------------------------
# recorded responses
# --------------------------------------------------------------------------------------

RECORDED = sorted([*FIXTURES.glob("ckan/*.json"), *FIXTURES.glob("carto/*.json")])


@pytest.mark.parametrize("path", RECORDED, ids=lambda p: f"{p.parent.name}-{p.stem}")
@respx.mock
def test_recorded_city_response_parses(path: Path) -> None:
    doc = json.loads(path.read_text())
    c = load_cities().get(path.stem)
    respx.get(doc["url"]).mock(return_value=httpx.Response(200, json=doc["body"]))
    sql = next(iter(doc["params"].values()))
    day = dt.date.fromisoformat(sql.split("'")[1])
    adapter = CkanAdapter(http_client()) if c.adapter == "ckan" else CartoAdapter(http_client())
    stats = FetchStats()
    batches = list(adapter.fetch(c, day, day, stats))
    n = len(doc["body"]["result"]["records"] if c.adapter == "ckan" else doc["body"]["rows"])
    assert stats.rows_seen == n > 0
    assert stats.rows_bad_date == 0
    assert stats.rows_kept == n
    rows = [r for b in batches for r in b.to_pylist()]
    assert all(r["occurred_date"] == day for r in rows)
    assert all(r["source_id"] for r in rows)
    mapper = OffenseMapper(c.offense_map)
    for b in batches:
        _, report = mapper.map_table(b)
        assert sum(report.mapped.values()) + report.unmapped == report.total
