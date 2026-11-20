"""FBI CDE client + sanity check. Offline: respx + responses recorded on 2026-11-20."""

import datetime as dt
import json
from pathlib import Path

import httpx
import pytest
import respx
from adapter_helpers import http_client, params_of
from ingest_helpers import ingest_city

from gta6fx.config.registry import default_offenses
from gta6fx.db.memory import memory_repos
from gta6fx.db.records import DailyCount, FbiAnnualRecord
from gta6fx.ingest.fbi import (
    BASE_URL,
    FBI_CODES,
    FbiClient,
    FbiError,
    annual_totals,
    parse_agency_actuals,
    year_chunks,
)
from gta6fx.ingest.http import HttpRetryError, HttpStatusError
from gta6fx.ingest.national import ingest_fbi
from gta6fx.transform.sanity import CityStatus, compare, complete_year_totals, render_report

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "http" / "fbi"
NOW = dt.datetime(2026, 11, 20, 9, tzinfo=dt.UTC)
AGGS = default_offenses().aggregates
KEY = "test-not-a-real-key"


def load(name: str) -> object:
    return json.loads((FIXTURES / name).read_text())


def monthly_payload(name: str, months: dict[str, int]) -> dict[str, object]:
    return {"offenses": {"actuals": {f"{name} Offenses": months, f"{name} Clearances": {}}}}


def full_year(year: int, value: int) -> dict[str, int]:
    return {f"{m:02d}-{year}": value for m in range(1, 13)}


# ---------------------------------------------------------------- parsing


def test_parse_recorded_chicago_homicide() -> None:
    name, monthly = parse_agency_actuals(load("ILCPD0000_HOM_2023.json"))
    assert name == "Chicago Police Department"
    assert len(monthly) == 12
    assert monthly["01-2023"] == 37
    assert annual_totals(monthly) == {2023: sum(monthly.values())}


def test_parse_recorded_multi_year_and_county_agency() -> None:
    _, mvt = parse_agency_actuals(load("ILCPD0000_MVT_2021_2025.json"))
    # recorded data: Chicago reported only part of 2021 to the FBI, so that year is dropped
    assert len([k for k in mvt if k.endswith("-2021")]) < 12
    assert set(annual_totals(mvt)) == {2022, 2023, 2024, 2025}
    name, ass = parse_agency_actuals(load("MD0160400_ASS_2023_2024.json"))
    assert name == "Montgomery County Police Department"
    assert sum(annual_totals(ass).values()) == 1733


def test_unknown_ori_is_no_data() -> None:
    assert parse_agency_actuals(load("unknown_ori.json")) == (None, {})


def test_partial_years_are_dropped() -> None:
    monthly = {**full_year(2024, 2), "01-2025": 5, "02-2025": 6}
    assert annual_totals(monthly) == {2024: 24}


@pytest.mark.parametrize(
    "payload",
    [{}, {"offenses": {}}, {"offenses": {"actuals": []}}, monthly_payload("X", {"01-2024": "a"})],
)
def test_malformed_payloads(payload: object) -> None:
    with pytest.raises(FbiError):
        parse_agency_actuals(payload)


def test_bad_month_key() -> None:
    for key in ("2024-01", "13-2024", "1-2024"):
        with pytest.raises(FbiError, match="bad FBI month"):
            annual_totals({key: 3})


def test_year_chunks() -> None:
    assert list(year_chunks(2011, 2025, 5)) == [(2011, 2015), (2016, 2020), (2021, 2025)]
    assert list(year_chunks(2021, 2022, 5)) == [(2021, 2022)]
    with pytest.raises(ValueError, match="size"):
        list(year_chunks(2021, 2022, 0))


# ---------------------------------------------------------------- client


def test_client_requires_key() -> None:
    with pytest.raises(FbiError, match="FBI_API_KEY"):
        FbiClient(http_client(), "")


@respx.mock
def test_client_pages_by_year_chunk_and_sends_key_in_header_only() -> None:
    route = respx.get(f"{BASE_URL}/summarized/agency/ILCPD0000/HOM").mock(
        side_effect=[
            httpx.Response(200, json=monthly_payload("Chicago PD", full_year(2019, 1))),
            httpx.Response(200, json=monthly_payload("Chicago PD", full_year(2021, 2))),
        ]
    )
    client = FbiClient(http_client(), KEY, years_per_request=2)
    name, monthly, n = client.monthly("ILCPD0000", "HOM", 2019, 2021)
    assert n == 2
    assert name == "Chicago PD"
    assert annual_totals(monthly) == {2019: 12, 2021: 24}
    calls = route.calls
    assert [params_of(c) for c in calls] == [
        {"from": "01-2019", "to": "12-2020"},
        {"from": "01-2021", "to": "12-2021"},
    ]
    for c in calls:
        assert c.request.headers["X-Api-Key"] == KEY
        assert KEY not in str(c.request.url)


@respx.mock
def test_agency_annual_builds_groups_and_totals() -> None:
    for code in FBI_CODES:
        respx.get(f"{BASE_URL}/summarized/agency/TXDPD0000/{code}").mock(
            return_value=httpx.Response(
                200, json=monthly_payload("Dallas PD", {**full_year(2024, 1), "01-2025": 9})
            )
        )
    res = FbiClient(http_client(), KEY).agency_annual(
        "TXDPD0000", 2024, 2025, fetched_at=NOW, city_slug="dallas", aggregates=AGGS
    )
    counts = {(r.year, r.offense_group): r.count for r in res.records}
    assert counts[(2024, "robbery")] == 12
    assert counts[(2024, "violent_total")] == 36
    assert counts[(2024, "property_total")] == 36
    assert counts[(2024, "all_total")] == 72
    assert not any(y == 2025 for y, _ in counts)
    assert res.incomplete_years["homicide"] == [2025]
    assert res.requests == 6
    assert res.agency_name == "Dallas PD"


@respx.mock
def test_api_errors_are_typed_and_do_not_leak_key() -> None:
    respx.get(f"{BASE_URL}/summarized/agency/ILCPD0000/HOM").mock(
        return_value=httpx.Response(403, json={"error": {"code": "API_KEY_INVALID"}})
    )
    with pytest.raises(HttpStatusError) as err:
        FbiClient(http_client(), KEY).monthly("ILCPD0000", "HOM", 2024, 2024)
    assert err.value.status == 403
    assert KEY not in str(err.value)

    respx.get(f"{BASE_URL}/summarized/agency/ILCPD0000/ROB").mock(return_value=httpx.Response(429))
    with pytest.raises(HttpRetryError):
        FbiClient(http_client(max_retries=1), KEY).monthly("ILCPD0000", "ROB", 2024, 2024)


# ---------------------------------------------------------------- sanity check


def fbi(year: int, group: str, count: int) -> FbiAnnualRecord:
    return FbiAnnualRecord("ILCPD0000", year, group, count, NOW, "chicago")


def test_compare_ratio_math_and_thresholds() -> None:
    ours = {(2024, "robbery"): 70, (2024, "burglary"): 131, (2024, "homicide"): 0,
            (2024, "larceny_theft"): 130, (2024, "motor_vehicle_theft"): 3}  # fmt: skip
    rows = compare(
        "chicago",
        ours,
        [
            fbi(2024, "robbery", 100),  # 0.70: boundary, ok
            fbi(2024, "burglary", 100),  # 1.31: warn
            fbi(2024, "homicide", 0),  # 0/0: ok
            fbi(2024, "larceny_theft", 100),  # 1.30: boundary, ok
            fbi(2024, "motor_vehicle_theft", 0),  # ours > 0 but FBI 0: warn
            fbi(2023, "robbery", 100),  # no complete year on our side: skipped
        ],
    )
    got = {r.offense_group: (r.ratio, r.warn) for r in rows}
    assert got["robbery"] == (pytest.approx(0.70), False)
    assert got["burglary"] == (pytest.approx(1.31), True)
    assert got["homicide"] == (None, False)
    assert got["larceny_theft"] == (pytest.approx(1.30), False)
    assert got["motor_vehicle_theft"] == (None, True)
    assert len(rows) == 5


def test_complete_year_totals_needs_every_day() -> None:
    repos = memory_repos()
    repos.daily_counts.upsert(
        DailyCount("chicago", dt.date(2024, 1, 1) + dt.timedelta(days=i), "robbery", 2)
        for i in range(366)  # 2024 is a leap year
    )
    repos.daily_counts.upsert(
        DailyCount("chicago", dt.date(2025, 1, 1) + dt.timedelta(days=i), "robbery", 1)
        for i in range(364)  # one day short
    )
    totals = complete_year_totals(repos.daily_counts, "chicago", ["robbery"], [2024, 2025])
    assert totals == {(2024, "robbery"): 732}


def test_report_lists_cities_and_flags_warnings() -> None:
    rows = compare("chicago", {(2024, "burglary"): 200}, [fbi(2024, "burglary", 100)])
    text = render_report(
        rows,
        [
            CityStatus("chicago", "Chicago", "ILCPD0000", "compared 1 year(s), 1 warning(s)"),
            CityStatus("boston", "Boston", None, "no ORI configured"),
        ],
        as_of=dt.date(2026, 11, 20),
    )
    assert "**1 comparisons, 1 warnings.**" in text
    assert "| Boston | — | no ORI configured |" in text
    assert "| chicago | 2024 | burglary | 200 | 100 | 2.00 | ⚠️ review |" in text
    empty = render_report([], [], as_of=dt.date(2026, 11, 20))
    assert "No city-year has both" in empty


# ---------------------------------------------------------------- national FBI runner


class FakeFbi:
    def __init__(self, fail: set[str] | None = None) -> None:
        self.fail = fail or set()

    def agency_annual(self, ori, first_year, last_year, *, fetched_at, city_slug, aggregates):  # type: ignore[no-untyped-def]
        from gta6fx.ingest.fbi import AgencyResult

        if ori in self.fail:
            raise HttpRetryError(url="https://api.usa.gov/x", status=503, attempts=6)
        recs = [FbiAnnualRecord(ori, 2024, "robbery", 732, fetched_at, city_slug)]
        return AgencyResult(ori=ori, agency_name="Test PD", records=recs, requests=6)


def test_ingest_fbi_stores_compares_and_isolates_failures() -> None:
    repos = memory_repos()
    good = ingest_city("chicago", ori="ILCPD0000")
    bad = ingest_city("boston", ori="MA0130100")
    no_ori = ingest_city("tucson")
    repos.daily_counts.upsert(
        DailyCount("chicago", dt.date(2024, 1, 1) + dt.timedelta(days=i), "robbery", 2)
        for i in range(366)
    )
    out = ingest_fbi(
        FakeFbi(fail={"MA0130100"}),  # type: ignore[arg-type]
        repos,
        [good, bad, no_ori],
        default_offenses(),
        first_year=2021,
        last_year=2025,
        now=NOW,
    )
    assert [r.ratio for r in out.sanity] == [pytest.approx(1.0)]
    assert len(repos.fbi.list(city_slug="chicago")) == 1
    statuses = {s.slug: s.note for s in out.statuses}
    assert statuses["chicago"].startswith("compared 1 year(s), 0 warning(s)")
    assert statuses["boston"].startswith("FBI error")
    assert statuses["tucson"] == "no ORI configured"
    fresh = repos.freshness.latest("fbi_cde", "boston")
    assert fresh is not None
    assert fresh.status == "error"
    ok = repos.freshness.latest("fbi_cde", "chicago")
    assert ok is not None
    assert ok.last_occurrence_date == dt.date(2024, 12, 31)
    city = repos.cities.get("chicago")
    assert city is not None
    assert not city.included  # FBI rows never mark a city included
