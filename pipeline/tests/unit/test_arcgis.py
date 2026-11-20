"""ArcGIS adapter tests. Offline only: respx + responses recorded on 2026-11-20."""

import datetime as dt
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from adapter_helpers import http_client, make_city, params_of

from gta6fx.config.registry import load_cities
from gta6fx.ingest.arcgis import ArcGisAdapter, date_where
from gta6fx.ingest.base import RAW_SCHEMA, AdapterError, CityAdapter, DatasetProbe, FetchStats
from gta6fx.transform.mapping import OffenseMapper

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "http" / "arcgis"
D = dt.date
LAYER = "https://gis.example.gov/arcgis/rest/services/Crime/FeatureServer/0"
OLD = "https://gis.example.gov/arcgis/rest/services/Crime2021/FeatureServer/0"


def city(**kw: Any) -> Any:
    return make_city(
        **{
            "adapter": "arcgis",
            "dataset_ref": LAYER,
            "date_field": "OCCURRED",
            "offense_field": "CODE",
            "id_field": "CASE_ID",
            "timestamp_kind": "utc",
            **kw,
        }
    )


def ms(iso: str) -> int:
    return int(dt.datetime.fromisoformat(iso).replace(tzinfo=dt.UTC).timestamp() * 1000)


def feat(case: str, iso: str | None, code: str | None = "120") -> dict[str, Any]:
    return {"attributes": {"CASE_ID": case, "OCCURRED": ms(iso) if iso else None, "CODE": code}}


def mock_layer(url: str = LAYER, max_records: int = 2000) -> respx.Route:
    return respx.get(url).mock(
        return_value=httpx.Response(
            200, json={"objectIdField": "OBJECTID", "maxRecordCount": max_records}
        )
    )


@respx.mock
def test_paging_follows_exceeded_transfer_limit() -> None:
    meta = mock_layer(max_records=3)
    query = respx.get(f"{LAYER}/query").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "features": [feat(f"a{i}", "2026-11-19T18:00:00") for i in range(3)],
                    "exceededTransferLimit": True,
                },
            ),
            httpx.Response(
                200, json={"features": [feat(f"b{i}", "2026-11-19T18:00:00") for i in range(2)]}
            ),
        ]
    )
    adapter = ArcGisAdapter(http_client(), page_size=10)
    stats = FetchStats()
    batches = list(adapter.fetch(city(), D(2026, 11, 19), D(2026, 11, 19), stats))

    assert sum(b.num_rows for b in batches) == 5
    assert all(b.schema.equals(RAW_SCHEMA) for b in batches)
    assert [params_of(c)["resultOffset"] for c in query.calls] == ["0", "3"]
    first = params_of(query.calls[0])
    assert first["resultRecordCount"] == "3", "page size is capped at maxRecordCount"
    assert first["orderByFields"] == "OBJECTID"
    assert first["outFields"] == "CASE_ID,OCCURRED,CODE", "only id, date, and offense columns"
    assert first["returnGeometry"] == "false"
    assert first["where"] == date_where("OCCURRED", D(2026, 11, 18), D(2026, 11, 21))

    query.mock(return_value=httpx.Response(200, json={"features": []}))
    list(adapter.fetch(city(), D(2026, 11, 19), D(2026, 11, 19)))  # cached layer metadata
    assert meta.call_count == 1


@respx.mock
def test_empty_result() -> None:
    mock_layer()
    respx.get(f"{LAYER}/query").mock(return_value=httpx.Response(200, json={"features": []}))
    assert list(ArcGisAdapter(http_client()).fetch(city(), D(2026, 1, 1), D(2026, 1, 1))) == []


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("utc", ["late-18th"]), ("wallclock", ["early-19th"])],
)
@respx.mock
def test_epoch_dates_utc_vs_wallclock(kind: str, expected: list[str]) -> None:
    mock_layer()
    respx.get(f"{LAYER}/query").mock(
        return_value=httpx.Response(
            200,
            json={
                "features": [
                    # 05:30Z: 23:30 CST on the 18th if UTC; 05:30 on the 19th if wall clock
                    feat("late-18th" if kind == "utc" else "early-19th", "2026-11-19T05:30:00"),
                ]
            },
        )
    )
    target = D(2026, 11, 18) if kind == "utc" else D(2026, 11, 19)
    (batch,) = ArcGisAdapter(http_client()).fetch(city(timestamp_kind=kind), target, target)
    assert batch.column("source_id").to_pylist() == expected
    assert batch.column("occurred_date").to_pylist() == [target]


@respx.mock
def test_malformed_features_are_counted() -> None:
    mock_layer()
    respx.get(f"{LAYER}/query").mock(
        return_value=httpx.Response(
            200,
            json={
                "features": [
                    feat("ok", "2026-11-19T18:00:00"),
                    feat("no-date", None),
                    {"attributes": {"CASE_ID": "str-date", "OCCURRED": "garbage", "CODE": "1"}},
                    "not a feature",
                    feat("null-code", "2026-11-19T19:00:00", code=None),
                ]
            },
        )
    )
    stats = FetchStats()
    (batch,) = ArcGisAdapter(http_client()).fetch(city(), D(2026, 11, 19), D(2026, 11, 19), stats)
    assert batch.column("source_id").to_pylist() == ["ok", "null-code"]
    assert stats.rows_seen == 5
    assert stats.rows_bad_date == 3


@respx.mock
def test_arcgis_error_object_raises() -> None:
    mock_layer()
    respx.get(f"{LAYER}/query").mock(
        return_value=httpx.Response(200, json={"error": {"code": 400, "message": "bad where"}})
    )
    with pytest.raises(AdapterError, match="bad where"):
        list(ArcGisAdapter(http_client()).fetch(city(), D(2026, 1, 1), D(2026, 1, 1)))


@respx.mock
def test_layer_without_oid_raises() -> None:
    respx.get(LAYER).mock(return_value=httpx.Response(200, json={"fields": []}))
    with pytest.raises(AdapterError, match="object id"):
        list(ArcGisAdapter(http_client()).fetch(city(), D(2026, 1, 1), D(2026, 1, 1)))


def test_rejects_other_adapters() -> None:
    with pytest.raises(AdapterError, match="socrata"):
        list(ArcGisAdapter(http_client()).fetch(make_city(), D(2026, 1, 1), D(2026, 1, 1)))


def test_protocols() -> None:
    adapter = ArcGisAdapter(http_client())
    assert isinstance(adapter, CityAdapter)
    assert isinstance(adapter, DatasetProbe)


# --------------------------------------------------------------------------------------
# archives (one layer per year) and probes
# --------------------------------------------------------------------------------------

ARCHIVED = {"archives": [{"dataset_ref": OLD, "covers_until": "2021-12-31", "id_field": "OLD_ID"}]}


@respx.mock
def test_archive_layers_are_queried_only_when_they_can_hold_the_window() -> None:
    mock_layer()
    mock_layer(OLD)
    new_q = respx.get(f"{LAYER}/query").mock(
        return_value=httpx.Response(200, json={"features": []})
    )
    old_q = respx.get(f"{OLD}/query").mock(return_value=httpx.Response(200, json={"features": []}))
    adapter = ArcGisAdapter(http_client())

    list(adapter.fetch(city(**ARCHIVED), D(2022, 3, 1), D(2022, 3, 31)))
    assert old_q.call_count == 0
    assert new_q.call_count == 1

    list(adapter.fetch(city(**ARCHIVED), D(2021, 7, 1), D(2021, 7, 31)))
    assert old_q.call_count == 1
    assert params_of(old_q.calls[0])["outFields"].startswith("OLD_ID,"), "per-archive id_field"
    assert new_q.call_count == 2, "later (report-year) layers can hold earlier occurrences"


@respx.mock
def test_probe_count_sums_segments() -> None:
    respx.get(f"{LAYER}/query").mock(return_value=httpx.Response(200, json={"count": 40}))
    old = respx.get(f"{OLD}/query").mock(return_value=httpx.Response(200, json={"count": 2}))
    n = ArcGisAdapter(http_client()).count(city(**ARCHIVED), D(2021, 7, 1), D(2021, 7, 31))
    assert n == 42
    p = params_of(old.calls[0])
    assert p["returnCountOnly"] == "true"
    assert p["where"] == date_where("OCCURRED", D(2021, 7, 1), D(2021, 8, 1))


@respx.mock
def test_probe_latest_converts_and_caps() -> None:
    route = respx.get(f"{LAYER}/query").mock(
        return_value=httpx.Response(
            200, json={"features": [{"attributes": {"HI": ms("2026-11-19T04:00:00")}}]}
        )
    )
    adapter = ArcGisAdapter(http_client())
    assert adapter.latest(city(), D(2026, 11, 20)) == D(2026, 11, 18)  # 22:00 CST on the 18th
    assert adapter.latest(city(timestamp_kind="wallclock"), D(2026, 11, 18)) == D(2026, 11, 18)
    stats = json.loads(params_of(route.calls[0])["outStatistics"])
    assert stats[0]["statisticType"] == "max"


@respx.mock
def test_probe_latest_empty() -> None:
    respx.get(f"{LAYER}/query").mock(return_value=httpx.Response(200, json={"features": []}))
    assert ArcGisAdapter(http_client()).latest(city(), D(2026, 11, 20)) is None


@respx.mock
def test_probe_offense_counts_merge_segments() -> None:
    respx.get(f"{LAYER}/query").mock(
        return_value=httpx.Response(
            200,
            json={
                "features": [
                    {"attributes": {"CODE": "120", "n": 5}},
                    {"attributes": {"CODE": "13A ", "N": 2}},
                ]
            },
        )
    )
    respx.get(f"{OLD}/query").mock(
        return_value=httpx.Response(
            200, json={"features": [{"attributes": {"CODE": "120", "n": 1}}]}
        )
    )
    counts = ArcGisAdapter(http_client()).offense_counts(
        city(**ARCHIVED), D(2021, 1, 1), D(2021, 12, 31)
    )
    assert counts == {"120": 6, "13A": 2}


# --------------------------------------------------------------------------------------
# recorded responses, one per verified ArcGIS city
# --------------------------------------------------------------------------------------

RECORDED = sorted(FIXTURES.glob("*.json"))


@pytest.mark.parametrize("path", RECORDED, ids=lambda p: p.stem)
@respx.mock
def test_recorded_city_response_parses(path: Path) -> None:
    doc = json.loads(path.read_text())
    c = load_cities().get(path.stem)
    assert doc["layer_url"] == c.dataset_ref
    assert doc["params"]["outFields"] == ",".join(
        f for f in (c.id_field, c.date_field, c.offense_field) if f
    )
    respx.get(c.dataset_ref).mock(return_value=httpx.Response(200, json=doc["layer"]))
    respx.get(f"{c.dataset_ref}/query").mock(return_value=httpx.Response(200, json=doc["body"]))

    day = dt.date.fromisoformat(doc["params"]["where"].split("'")[1][:10])
    # UTC instants in [day 00:00Z, day+1 00:00Z) fall on day-1 or day in US time zones.
    stats = FetchStats()
    batches = list(ArcGisAdapter(http_client()).fetch(c, day - dt.timedelta(days=1), day, stats))
    assert stats.rows_seen == len(doc["body"]["features"]) > 0
    assert stats.rows_bad_date == 0
    assert stats.rows_kept == stats.rows_seen
    rows = [r for b in batches for r in b.to_pylist()]
    assert all(r["source_id"] for r in rows)
    if c.timestamp_kind == "wallclock":
        assert all(r["occurred_date"] == day for r in rows)

    mapper = OffenseMapper(c.offense_map)
    for b in batches:
        _, report = mapper.map_table(b)
        assert sum(report.mapped.values()) + report.unmapped == report.total
