"""Crime Index (RTCI) parser and fetch. Offline: respx + files recorded on 2026-11-20."""

import datetime as dt
from pathlib import Path

import httpx
import pytest
import respx
from adapter_helpers import http_client

from gta6fx.config.registry import default_offenses
from gta6fx.db.memory import memory_repos
from gta6fx.ingest.national import ingest_rtci
from gta6fx.ingest.rtci import (
    DOWNLOAD_PAGE,
    RtciError,
    download_latest,
    latest_crime_csv_url,
    month_end,
    parse_national,
    should_fetch,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "http" / "rtci"
PAGE = (FIXTURES / "download.html").read_text()
CSV = (FIXTURES / "crime_202609.csv").read_text()
LATEST = (
    "https://crimeindex-data.s3.us-east-1.amazonaws.com/downloads/archive/"
    "crime_202609_1794938977.csv"
)
AGGS = default_offenses().aggregates
NOW = dt.datetime(2026, 11, 20, 9, tzinfo=dt.UTC)
D = dt.date


def by_key(records):  # type: ignore[no-untyped-def]
    return {(r.month, r.offense_group): r for r in records}


def test_latest_url_prefers_newest_month_then_timestamp() -> None:
    assert latest_crime_csv_url(PAGE) == LATEST
    base = "https://crimeindex-data.s3.us-east-1.amazonaws.com/downloads/archive/"
    html = f'<a href="{base}crime_202609_100.csv"></a><a href="{base}crime_202609_200.csv"></a>'
    assert latest_crime_csv_url(html).endswith("crime_202609_200.csv")
    assert latest_crime_csv_url(f'<a href="{base}crime_202610.csv">').endswith("202610.csv")


def test_latest_url_ignores_clearance_and_historical_and_fails_cleanly() -> None:
    with pytest.raises(RtciError, match="no crime CSV"):
        latest_crime_csv_url('<a href="https://x.example/clearance_202609.csv">')


def test_parse_national_recorded_fixture() -> None:
    res = parse_national(CSV, AGGS, NOW)
    assert res.months[0] == D(2025, 1, 1)
    assert res.months[-1] == D(2026, 9, 1)
    assert len(res.months) == 21
    assert res.missing_months == []
    recs = by_key(res.records)
    sep = D(2026, 9, 1)
    # values from the recorded CSV (us, all, 2026-09)
    assert recs[(sep, "homicide")].count == 466
    assert recs[(sep, "robbery")].count == 7691
    assert recs[(sep, "aggravated_assault")].count == 30507
    assert recs[(sep, "burglary")].count == 20117
    assert recs[(sep, "larceny_theft")].count == 129530
    assert recs[(sep, "motor_vehicle_theft")].count == 25449
    assert recs[(sep, "homicide")].n_agencies == 588
    # our violent_total excludes rape (RTCI's own violent_total, 42467, includes it)
    assert recs[(sep, "violent_total")].count == 466 + 7691 + 30507
    assert recs[(sep, "property_total")].count == 20117 + 129530 + 25449
    assert (
        recs[(sep, "all_total")].count
        == sum(
            recs[(sep, g)].count
            for g in ("homicide", "robbery", "aggravated_assault", "burglary", "larceny_theft")
        )
        + recs[(sep, "motor_vehicle_theft")].count
    )
    assert len(res.records) == 21 * 9
    # other ids and size classes are ignored
    assert all(r.n_agencies == 588 for r in res.records)


def test_missing_months_and_blank_values() -> None:
    lines = CSV.splitlines()
    header, rows = lines[0], lines[1:]
    dropped = [r for r in rows if not r.startswith("us,all,2026,3,")]
    cols = header.split(",")
    blanked = []
    for r in dropped:
        if r.startswith("us,all,2026,4,"):
            parts = r.split(",")
            parts[cols.index("murder_total")] = ""
            r = ",".join(parts)
        blanked.append(r)
    res = parse_national("\n".join([header, *blanked]), AGGS, NOW)
    assert res.missing_months == [D(2026, 3, 1)]
    assert res.blank_values == 1
    recs = by_key(res.records)
    apr = D(2026, 4, 1)
    assert (apr, "homicide") not in recs
    assert (apr, "violent_total") not in recs  # a component is missing
    assert (apr, "all_total") not in recs
    assert (apr, "property_total") in recs
    assert (D(2026, 3, 1), "robbery") not in recs


def test_parse_errors() -> None:
    with pytest.raises(RtciError, match="missing columns"):
        parse_national("id,size,year,month\nus,all,2026,1\n", AGGS, NOW)
    header = CSV.splitlines()[0]
    row = next(r for r in CSV.splitlines() if r.startswith("us,all,2026,9,"))
    with pytest.raises(RtciError, match="duplicate"):
        parse_national("\n".join([header, row, row]), AGGS, NOW)
    with pytest.raises(RtciError, match="bad year/month"):
        parse_national(
            "\n".join([header, row.replace("us,all,2026,9,", "us,all,2026,13,")]), AGGS, NOW
        )


def test_month_end_and_cadence() -> None:
    assert month_end(D(2024, 2, 1)) == D(2024, 2, 29)
    assert month_end(D(2026, 12, 1)) == D(2026, 12, 31)
    assert should_fetch(None, NOW, force=False)
    assert not should_fetch(dt.datetime(2026, 11, 2, tzinfo=dt.UTC), NOW, force=False)
    assert should_fetch(dt.datetime(2026, 10, 31, 23, tzinfo=dt.UTC), NOW, force=False)
    assert should_fetch(dt.datetime(2026, 11, 2, tzinfo=dt.UTC), NOW, force=True)


@respx.mock
def test_download_latest_follows_page_link() -> None:
    respx.get(DOWNLOAD_PAGE).mock(return_value=httpx.Response(200, text=PAGE))
    respx.get(LATEST).mock(return_value=httpx.Response(200, text=CSV))
    dl = download_latest(http_client())
    assert dl.url == LATEST
    assert dl.text == CSV


@respx.mock
def test_ingest_rtci_stores_records_freshness_and_respects_cadence() -> None:
    page = respx.get(DOWNLOAD_PAGE).mock(return_value=httpx.Response(200, text=PAGE))
    respx.get(LATEST).mock(return_value=httpx.Response(200, text=CSV))
    repos = memory_repos()
    out = ingest_rtci(http_client(), repos, default_offenses(), now=NOW)
    assert out.status == "ok"
    assert repos.rtci.latest_month() == D(2026, 9, 1)
    assert len(repos.rtci.series("all_total", D(2025, 1, 1), D(2026, 12, 1))) == 21
    fresh = repos.freshness.latest("rtci", None)
    assert fresh is not None
    assert fresh.last_occurrence_date == D(2026, 9, 30)
    assert fresh.rows == 21 * 9

    again = ingest_rtci(http_client(), repos, default_offenses(), now=NOW)
    assert again.status is None  # skipped: fetched this month already
    assert page.call_count == 1
    forced = ingest_rtci(http_client(), repos, default_offenses(), now=NOW, force=True)
    assert forced.status == "ok"
    assert page.call_count == 2


@respx.mock
def test_ingest_rtci_failure_is_recorded_not_raised() -> None:
    respx.get(DOWNLOAD_PAGE).mock(return_value=httpx.Response(404))
    repos = memory_repos()
    out = ingest_rtci(http_client(), repos, default_offenses(), now=NOW)
    assert out.status == "error"
    fresh = repos.freshness.latest("rtci", None)
    assert fresh is not None
    assert fresh.status == "error"
    assert repos.rtci.latest_month() is None
