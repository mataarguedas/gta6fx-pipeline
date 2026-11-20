"""Socrata adapter tests. Offline only: respx + responses recorded on 2026-11-20."""

import datetime as dt
import json
import random
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx

from gta6fx.config.registry import CityConfig, load_cities
from gta6fx.ingest.base import RAW_SCHEMA, AdapterError, CityAdapter, FetchStats, parse_local_date
from gta6fx.ingest.http import HttpClient, HttpConfig
from gta6fx.ingest.socrata import APP_TOKEN_HEADER, SocrataAdapter, build_query
from gta6fx.transform.mapping import OffenseMapper

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "http" / "socrata"
CITIES = load_cities()
D = dt.date
URL = "https://data.example.gov/resource/abcd-1234.json"


def test_city(**overrides: Any) -> CityConfig:
    base: dict[str, Any] = {
        "slug": "testville",
        "name": "Testville",
        "state": "IL",
        "fips": "17",
        "lat": 41.0,
        "lon": -87.0,
        "timezone": "America/Chicago",
        "adapter": "socrata",
        "status": "verified",
        "dataset_ref": "data.example.gov/abcd-1234",
        "date_field": "occurred",
        "offense_field": "code",
        "id_field": "case_id",
        "history_start": "2020-01-01",
        "offense_map": [{"match": "120", "group": "robbery"}],
    }
    return CityConfig.model_validate({**base, **overrides})


test_city.__test__ = False  # type: ignore[attr-defined]  # helper, not a test


def adapter(**kw: Any) -> SocrataAdapter:
    http = HttpClient(HttpConfig(max_retries=2), sleep=lambda _s: None, rng=random.Random(0))
    return SocrataAdapter(http, **kw)


def row(case_id: str, when: str, code: str | None = "120") -> dict[str, str]:
    out = {"case_id": case_id, "occurred": when}
    if code is not None:
        out["code"] = code
    return out


def params_of(call: Any) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(str(call.request.url)).query).items()}


# --------------------------------------------------------------------------------------
# query building
# --------------------------------------------------------------------------------------


def test_query_selects_only_needed_columns_and_widens_window() -> None:
    q = build_query(test_city(), D(2026, 11, 19), D(2026, 11, 30))
    assert q["$select"] == "case_id,occurred,code", "no addresses or coordinates are selected"
    assert q["$where"] == "occurred >= '2026-11-18' AND occurred < '2026-12-02'"
    assert q["$order"] == ":id"


def test_query_without_id_field() -> None:
    assert build_query(test_city(id_field=None), D(2026, 1, 1), D(2026, 1, 1))["$select"] == (
        "occurred,code"
    )


def test_query_rejects_inverted_window() -> None:
    with pytest.raises(ValueError, match="start"):
        build_query(test_city(), D(2026, 2, 1), D(2026, 1, 1))


# --------------------------------------------------------------------------------------
# paging
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("pages", "expected_calls"), [([3, 3, 1], 3), ([3, 3, 0], 3), ([2], 1)])
@respx.mock
def test_paging_stops_on_short_page(pages: list[int], expected_calls: int) -> None:
    bodies = [
        [row(f"{p}-{i}", "2026-11-20T12:00:00.000") for i in range(n)] for p, n in enumerate(pages)
    ]
    route = respx.get(URL).mock(side_effect=[httpx.Response(200, json=b) for b in bodies])
    stats = FetchStats()
    batches = list(adapter(page_size=3).fetch(test_city(), D(2026, 11, 20), D(2026, 11, 20), stats))

    assert route.call_count == expected_calls
    assert [params_of(c)["$offset"] for c in route.calls] == [
        str(3 * i) for i in range(expected_calls)
    ]
    assert all(params_of(c)["$limit"] == "3" for c in route.calls)
    assert sum(b.num_rows for b in batches) == sum(pages)
    assert stats.pages == expected_calls
    assert stats.rows_kept == sum(pages)
    assert all(b.schema.equals(RAW_SCHEMA) for b in batches)


@respx.mock
def test_empty_result_yields_nothing() -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, json=[]))
    assert list(adapter().fetch(test_city(), D(2026, 11, 20), D(2026, 11, 20))) == []


# --------------------------------------------------------------------------------------
# date window and time zones
# --------------------------------------------------------------------------------------


@respx.mock
def test_date_filter_is_inclusive_on_local_dates() -> None:
    respx.get(URL).mock(
        return_value=httpx.Response(
            200,
            json=[
                row("a", "2026-11-18T23:59:59.000"),  # day before start: excluded
                row("b", "2026-11-19T00:00:00.000"),  # start: included
                row("c", "2026-11-25T23:59:59.999"),  # end: included
                row("d", "2026-11-26T00:00:00.000"),  # day after end: excluded
            ],
        )
    )
    stats = FetchStats()
    (batch,) = adapter().fetch(test_city(), D(2026, 11, 19), D(2026, 11, 25), stats)
    assert batch.column("source_id").to_pylist() == ["b", "c"]
    assert batch.column("occurred_date").to_pylist() == [D(2026, 11, 19), D(2026, 11, 25)]
    assert stats.rows_out_of_window == 2


CHI = ZoneInfo("America/Chicago")


@pytest.mark.parametrize(
    ("value", "kind", "expected"),
    [
        # floating local timestamps (Socrata calendar_date)
        ("2026-11-19T00:00:00.000", "floating", D(2026, 11, 19)),
        ("2026-11-19T23:59:59.999", "floating", D(2026, 11, 19)),
        ("2026-11-19", "floating", D(2026, 11, 19)),
        ("2026-11-01 00:00:00.0000000", "floating", D(2026, 11, 1)),  # Dallas text column
        # UTC-stored naive timestamps around local midnight (CST = UTC-6)
        ("2026-11-19T05:59:00.000", "utc", D(2026, 11, 18)),
        ("2026-11-19T06:00:00.000", "utc", D(2026, 11, 19)),
        # DST start 2026-03-08 (02:00 CST -> 03:00 CDT == 08:00Z)
        ("2026-03-08T05:30:00", "utc", D(2026, 3, 7)),  # 23:30 CST on the 7th
        ("2026-03-08T07:30:00", "utc", D(2026, 3, 8)),  # 01:30 CST
        ("2026-03-09T04:30:00", "utc", D(2026, 3, 8)),  # 23:30 CDT (UTC-5)
        ("2026-03-09T05:30:00", "utc", D(2026, 3, 9)),  # 00:30 CDT
        # DST end 2026-11-01 (02:00 CDT -> 01:00 CST == 07:00Z)
        ("2026-11-01T04:30:00", "utc", D(2026, 10, 31)),  # 23:30 CDT
        ("2026-11-01T06:30:00", "utc", D(2026, 11, 1)),  # 01:30 CDT (first 01:30)
        ("2026-11-02T05:30:00", "utc", D(2026, 11, 1)),  # 23:30 CST
        ("2026-11-02T06:00:00", "utc", D(2026, 11, 2)),  # 00:00 CST
        # zone-aware values are converted even for floating datasets
        ("2026-11-19T05:30:00Z", "floating", D(2026, 11, 18)),
        ("2026-11-19T00:30:00-08:00", "floating", D(2026, 11, 19)),  # 02:30 CST
        ("2026-11-19T23:30:00-08:00", "floating", D(2026, 11, 20)),  # 01:30 CST next day
        # unparseable
        ("", "floating", None),
        ("not a date", "floating", None),
        ("2026-13-45", "floating", None),
    ],
)
def test_parse_local_date(value: str, kind: str, expected: dt.date | None) -> None:
    assert parse_local_date(value, CHI, kind) == expected  # type: ignore[arg-type]


def test_parse_local_date_non_string() -> None:
    assert parse_local_date(None, CHI, "floating") is None
    assert parse_local_date(True, CHI, "floating") is None
    assert parse_local_date([2026, 11, 19], CHI, "floating") is None


def test_parse_local_date_epoch_millis() -> None:
    ms = int(dt.datetime(2026, 11, 19, 5, 30, tzinfo=dt.UTC).timestamp() * 1000)
    assert parse_local_date(ms, CHI, "utc") == D(2026, 11, 18)  # 23:30 CST
    assert parse_local_date(ms, CHI, "floating") == D(2026, 11, 18)  # epochs are instants
    assert parse_local_date(ms, CHI, "wallclock") == D(2026, 11, 19)
    assert parse_local_date(float(ms), CHI, "utc") == D(2026, 11, 18)
    assert parse_local_date(10**20, CHI, "utc") is None  # out of range


@respx.mock
def test_utc_city_converts_and_filters_across_midnight() -> None:
    respx.get(URL).mock(
        return_value=httpx.Response(
            200,
            json=[
                row("late-on-18th", "2026-11-19T05:30:00.000"),
                row("early-19th", "2026-11-19T06:30:00.000"),
                row("late-on-19th", "2026-11-20T05:59:00.000"),
                row("early-20th", "2026-11-20T06:00:00.000"),
            ],
        )
    )
    (batch,) = adapter().fetch(test_city(timestamp_kind="utc"), D(2026, 11, 19), D(2026, 11, 19))
    assert batch.column("source_id").to_pylist() == ["early-19th", "late-on-19th"]


# --------------------------------------------------------------------------------------
# malformed rows, headers, errors
# --------------------------------------------------------------------------------------


@respx.mock
def test_malformed_rows_are_counted_not_silently_dropped() -> None:
    respx.get(URL).mock(
        return_value=httpx.Response(
            200,
            json=[
                row("ok", "2026-11-19T10:00:00"),
                {"case_id": "no-date", "code": "120"},
                row("bad-date", "yesterday"),
                row("no-offense", "2026-11-19T11:00:00", code=None),
                "not an object",
            ],
        )
    )
    stats = FetchStats()
    (batch,) = adapter().fetch(test_city(), D(2026, 11, 19), D(2026, 11, 19), stats)
    assert batch.column("source_id").to_pylist() == ["ok", "no-offense"]
    assert batch.column("raw_offense").to_pylist() == ["120", None]
    assert stats.rows_seen == 5
    assert stats.rows_bad_date == 3
    assert stats.rows_kept == 2


@respx.mock
def test_missing_id_field_gives_null_source_ids() -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, json=[row("x", "2026-11-19T10:00:00")]))
    (batch,) = adapter().fetch(test_city(id_field=None), D(2026, 11, 19), D(2026, 11, 19))
    assert batch.column("source_id").to_pylist() == [None]


@pytest.mark.parametrize("token", ["tok-test-123", None])
@respx.mock
def test_app_token_header(token: str | None) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=[]))
    list(adapter(app_token=token).fetch(test_city(), D(2026, 11, 19), D(2026, 11, 19)))
    headers = route.calls.last.request.headers
    if token:
        assert headers[APP_TOKEN_HEADER] == token
    else:
        assert APP_TOKEN_HEADER not in headers


@respx.mock
def test_non_array_response_is_an_error() -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, json={"error": "bad query"}))
    with pytest.raises(AdapterError, match="JSON array"):
        list(adapter().fetch(test_city(), D(2026, 11, 19), D(2026, 11, 19)))


def test_rejects_non_socrata_city() -> None:
    with pytest.raises(AdapterError, match="arcgis"):
        list(
            adapter().fetch(
                test_city(adapter="arcgis", dataset_ref="https://g.example.gov/x/FeatureServer/0"),
                D(2026, 1, 1),
                D(2026, 1, 1),
            )
        )


def test_adapter_satisfies_protocol() -> None:
    assert isinstance(adapter(), CityAdapter)


# --------------------------------------------------------------------------------------
# recorded responses, one per verified Socrata city
# --------------------------------------------------------------------------------------

RECORDED = sorted(FIXTURES.glob("*.json"))


@pytest.mark.parametrize("path", RECORDED, ids=lambda p: p.stem)
@respx.mock
def test_recorded_city_response_parses(path: Path) -> None:
    doc = json.loads(path.read_text())
    city = CITIES.get(path.stem)
    assert doc["url"].endswith(f"{city.socrata_ref().dataset_id}.json")
    assert doc["params"]["$select"] == ",".join(
        f for f in (city.id_field, city.date_field, city.offense_field) if f
    ), "fixture was recorded with the configured fields"

    respx.get(doc["url"]).mock(return_value=httpx.Response(200, json=doc["body"]))
    day = dt.date.fromisoformat(doc["params"]["$where"].split("'")[1])
    stats = FetchStats()
    batches = list(adapter().fetch(city, day, day, stats))

    assert stats.rows_seen == len(doc["body"])
    assert stats.rows_bad_date == 0
    assert stats.rows_kept == len(doc["body"])
    rows = [r for b in batches for r in b.to_pylist()]
    assert all(r["occurred_date"] == day for r in rows)
    assert all(r["source_id"] for r in rows)

    # Mapping never raises; anything unmatched is reported, not lost.
    mapper = OffenseMapper(city.offense_map)
    for b in batches:
        mapped, report = mapper.map_table(b)
        assert report.total == b.num_rows
        assert sum(report.mapped.values()) + report.unmapped == report.total
        assert set(mapped.column("offense_group").to_pylist()) <= set(city.mapped_groups) | {None}
