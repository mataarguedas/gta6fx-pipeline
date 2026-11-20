"""Google Trends exposure index. Offline: respx + responses recorded on 2026-11-20."""

import datetime as dt
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from adapter_helpers import http_client

from gta6fx.db.memory import memory_repos
from gta6fx.ingest.census import STATES
from gta6fx.ingest.trends import (
    EXPLORE_URL,
    GAMES,
    GEO_URL,
    HOME_URL,
    MIN_STATES_WITH_DATA,
    GoogleTrendsWebClient,
    RequestBudget,
    TrendsBudgetError,
    TrendsError,
    exposure_z,
    fetch_window,
    freshness_source,
    geo_widget,
    import_csv,
    ingest_trends,
    last_complete_week_end,
    parse_geo_map,
    parse_trends_csv,
    plan_windows,
    stored_values,
)

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "http" / "trends"
D = dt.date
NOW = dt.datetime(2026, 11, 20, 9, tzinfo=dt.UTC)


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- windows


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (D(2026, 11, 20), D(2026, 11, 14)),  # Friday
        (D(2026, 11, 21), D(2026, 11, 14)),  # Saturday: this week is not complete yet
        (D(2026, 11, 22), D(2026, 11, 21)),  # Sunday
    ],
)
def test_last_complete_week_end(today: dt.date, expected: dt.date) -> None:
    assert last_complete_week_end(today) == expected


def test_gta6_windows_today_pre_ready_post_pending() -> None:
    pre, post = plan_windows(GAMES["GTA6"], D(2026, 11, 20))
    assert (pre.start, pre.end, pre.available) == (D(2026, 9, 24), D(2026, 11, 18), True)
    assert not post.available
    assert post.reason == "no complete week after launch yet"


def test_gta6_post_window_grows_then_caps_at_12_weeks() -> None:
    _, post = plan_windows(GAMES["GTA6"], D(2026, 11, 29))  # Sunday after launch week
    assert (post.start, post.end, post.available) == (D(2026, 11, 19), D(2026, 11, 28), True)
    _, late = plan_windows(GAMES["GTA6"], D(2027, 6, 1))
    assert late.end == D(2026, 11, 19) + dt.timedelta(weeks=12, days=-1)


def test_gta6_pre_window_not_available_before_launch() -> None:
    pre, _ = plan_windows(GAMES["GTA6"], D(2026, 11, 1))
    assert not pre.available


def test_gtav_windows() -> None:
    pre, post = plan_windows(GAMES["GTAV"], D(2026, 11, 20))
    assert (pre.start, pre.end) == (D(2013, 7, 23), D(2013, 9, 16))
    assert (post.start, post.end) == (D(2013, 9, 17), D(2013, 12, 9))
    assert pre.available
    assert post.available


# ---------------------------------------------------------------- parsing


def test_parse_recorded_geo_map() -> None:
    values = parse_geo_map(fx("comparedgeo_gta6_pre.txt"))
    assert set(values) == set(STATES)  # 50 states + DC
    assert values["WV"] == 100
    assert values["DC"] == 65
    assert values["HI"] == 54
    assert all(v is not None for v in values.values())


def test_no_data_states_are_none_not_zero() -> None:
    payload = strip(fx("comparedgeo_gta6_pre.txt"))
    for row in payload["default"]["geoMapData"]:
        if row["geoCode"] in ("US-WY", "US-VT"):
            row["value"], row["hasData"] = [0], [False]
    payload["default"]["geoMapData"].append(
        {"geoCode": "US-PR", "value": [50], "hasData": [True]}
    )  # not one of the 50 states + DC: ignored
    values = parse_geo_map(")]}',\n" + json.dumps(payload))
    assert values["WY"] is None
    assert values["VT"] is None
    assert "PR" not in values


def test_states_missing_from_response_are_none() -> None:
    values = parse_geo_map(
        ')]}\',\n{"default":{"geoMapData":[{"geoCode":"US-TX","value":[100],"hasData":[true]}]}}'
    )
    assert values["TX"] == 100
    assert sum(v is None for v in values.values()) == 50


@pytest.mark.parametrize(
    "text",
    [
        "<html>blocked</html>",
        ")]}',\n{not json",
        ')]}\',\n{"default":{}}',
        ')]}\',\n{"default":{"geoMapData":[{"geoCode":"US-TX","value":[101],"hasData":[true]}]}}',
    ],
)
def test_malformed_geo_responses(text: str) -> None:
    with pytest.raises(TrendsError):
        parse_geo_map(text)


def strip(text: str) -> dict:  # type: ignore[type-arg]
    return json.loads(text[text.index("{") :])  # type: ignore[no-any-return]


def test_geo_widget_from_recorded_explore() -> None:
    req, token = geo_widget(fx("explore_gta6_pre.txt"))
    assert req["resolution"] == "REGION"
    assert req["comparisonItem"][0]["time"] == "2026-09-24 2026-11-18"
    assert token
    with pytest.raises(TrendsError, match="GEO_MAP"):
        geo_widget(')]}\',\n{"widgets":[]}')


def test_parse_website_csv_export() -> None:
    values = parse_trends_csv(fx("website_export_gtav_post.csv"))
    recorded = parse_geo_map(fx("comparedgeo_gtav_post.txt"))
    assert values == recorded


def test_csv_blank_is_none_and_less_than_one_is_zero() -> None:
    text = "Region,GTA 6: (9/24/26 - 11/18/26)\nTexas,100\nWyoming,\nVermont,<1\n"
    values = parse_trends_csv(text)
    assert values["TX"] == 100
    assert values["WY"] is None
    assert values["VT"] == 0
    assert values["CA"] is None  # absent from the file


@pytest.mark.parametrize(
    "text",
    [
        "State,Value\nTexas,100\n",
        "Region,v\nAtlantis,10\n",
        "Region,v\nTexas,abc\n",
        "Region,v\nTexas,150\n",
        "Region,v\n",
        "Region,v\nTexas\n",
    ],
)
def test_bad_csv(text: str) -> None:
    with pytest.raises(TrendsError):
        parse_trends_csv(text)


# ---------------------------------------------------------------- z-scores


def test_exposure_z_scores() -> None:
    z = exposure_z({"TX": 80, "CA": 60, "NY": 70, "WY": None})
    assert z["NY"] == pytest.approx(0.0)
    assert z["TX"] == pytest.approx(1.2247449, rel=1e-6)  # population SD
    assert z["CA"] == pytest.approx(-1.2247449, rel=1e-6)
    assert z["WY"] is None  # excluded, never imputed
    present = [v for v in z.values() if v is not None]
    assert sum(present) == pytest.approx(0.0, abs=1e-12)


def test_exposure_z_degenerate() -> None:
    assert exposure_z({"TX": 50, "CA": 50}) == {"TX": None, "CA": None}
    assert exposure_z({"TX": 50, "CA": None}) == {"TX": None, "CA": None}


def test_exposure_z_on_recorded_data_is_bounded() -> None:
    z = exposure_z(parse_geo_map(fx("comparedgeo_gtav_post.txt")))
    vals = [v for v in z.values() if v is not None]
    assert len(vals) == 51
    assert max(vals) == z["WV"]
    assert all(-5 < v < 5 for v in vals)


# ---------------------------------------------------------------- web client


def mock_web(geo_text: str) -> dict[str, respx.Route]:
    return {
        "home": respx.get(HOME_URL).mock(return_value=httpx.Response(200, text="<html/>")),
        "explore": respx.get(EXPLORE_URL).mock(
            return_value=httpx.Response(200, text=fx("explore_gta6_pre.txt"))
        ),
        "geo": respx.get(GEO_URL).mock(return_value=httpx.Response(200, text=geo_text)),
    }


@respx.mock
def test_web_client_flow_and_params() -> None:
    routes = mock_web(fx("comparedgeo_gta6_pre.txt"))
    client = GoogleTrendsWebClient(http_client(), RequestBudget(10))
    values = client.interest_by_state("/g/11tfwwbjts", D(2026, 9, 24), D(2026, 11, 18))
    assert values["WV"] == 100
    q = parse_qs(urlsplit(str(routes["explore"].calls[0].request.url)).query)
    req = json.loads(q["req"][0])
    assert req["comparisonItem"][0] == {
        "keyword": "/g/11tfwwbjts",
        "geo": "US",
        "time": "2026-09-24 2026-11-18",
    }
    g = parse_qs(urlsplit(str(routes["geo"].calls[0].request.url)).query)
    assert g["token"][0] == geo_widget(fx("explore_gta6_pre.txt"))[1]
    assert client.budget.used == 3
    client.interest_by_state("/g/11tfwwbjts", D(2026, 9, 24), D(2026, 11, 18))
    assert routes["home"].call_count == 1  # cookie warm-up once per run
    assert client.budget.used == 5


@respx.mock
def test_budget_is_enforced_before_requests_are_sent() -> None:
    routes = mock_web(fx("comparedgeo_gta6_pre.txt"))
    client = GoogleTrendsWebClient(http_client(), RequestBudget(4))
    client.interest_by_state("/g/x", D(2026, 1, 1), D(2026, 1, 7))
    with pytest.raises(TrendsBudgetError):
        client.interest_by_state("/g/x", D(2026, 1, 1), D(2026, 1, 7))
    assert routes["explore"].call_count == 2
    assert routes["geo"].call_count == 1  # 4th request would exceed: not sent


@respx.mock
def test_rate_limit_backs_off_then_succeeds() -> None:
    respx.get(HOME_URL).mock(return_value=httpx.Response(200))
    respx.get(EXPLORE_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(200, text=fx("explore_gta6_pre.txt")),
        ]
    )
    respx.get(GEO_URL).mock(return_value=httpx.Response(200, text=fx("comparedgeo_gta6_pre.txt")))
    slept: list[float] = []
    http = http_client()
    http._sleep = slept.append  # type: ignore[method-assign]
    client = GoogleTrendsWebClient(http, RequestBudget(10))
    assert client.interest_by_state("/g/x", D(2026, 1, 1), D(2026, 1, 7))["WV"] == 100
    assert slept
    assert slept[0] >= 1.0  # honoured Retry-After


# ---------------------------------------------------------------- fallback + runner


class FakeClient:
    def __init__(self, by_keyword: dict[str, dict[str, int | None]], fail: bool = False) -> None:
        self.by_keyword = by_keyword
        self.fail = fail
        self.calls: list[tuple[str, dt.date, dt.date]] = []

    def interest_by_state(
        self, keyword: str, start: dt.date, end: dt.date
    ) -> dict[str, int | None]:
        self.calls.append((keyword, start, end))
        if self.fail:
            raise httpx.ConnectError("blocked")
        return dict(self.by_keyword[keyword])


FULL = parse_geo_map(fx("comparedgeo_gta6_pre.txt"))
SPARSE = {s: (100 if s == "TX" else None) for s in STATES}


def test_fallback_to_search_term_when_topic_sparse() -> None:
    game = GAMES["GTA6"]
    client = FakeClient({game.topic: SPARSE, game.term: FULL})
    values, used = fetch_window(client, game, D(2026, 9, 24), D(2026, 11, 18))
    assert used == "term"
    assert values == FULL
    client2 = FakeClient({game.topic: FULL})
    assert fetch_window(client2, game, D(2026, 9, 24), D(2026, 11, 18))[1] == "topic"
    assert len(client2.calls) == 1
    assert sum(v is not None for v in SPARSE.values()) < MIN_STATES_WITH_DATA


def test_ingest_stores_available_windows_and_caches() -> None:
    repos = memory_repos()
    client = FakeClient({GAMES["GTA6"].topic: FULL, GAMES["GTAV"].topic: FULL})
    out = ingest_trends(client, repos.trends, repos.freshness, ["GTA6", "GTAV"], now=NOW)
    status = {(o.game, o.window): o.status for o in out}
    assert status == {
        ("GTA6", "pre"): "stored",
        ("GTA6", "post"): "pending",
        ("GTAV", "pre"): "stored",
        ("GTAV", "post"): "stored",
    }
    stored = stored_values(repos.trends, "GTAV", "post")
    assert len(stored) == 51
    assert stored["WV"] == 100
    fresh = repos.freshness.latest(freshness_source("GTAV", "post"), None)
    assert fresh is not None
    assert fresh.last_occurrence_date == D(2013, 12, 9)
    assert fresh.rows == 51

    # within 6 days: cached, no calls
    client.calls.clear()
    later = NOW + dt.timedelta(days=5)
    again = ingest_trends(client, repos.trends, repos.freshness, ["GTAV"], now=later)
    assert {o.status for o in again} == {"cached"}
    assert client.calls == []
    # forced, or after 6 days: fetched again
    ingest_trends(client, repos.trends, repos.freshness, ["GTAV"], now=later, force=True)
    assert len(client.calls) == 2
    client.calls.clear()
    ingest_trends(client, repos.trends, repos.freshness, ["GTAV"], now=later + dt.timedelta(days=6))
    assert len(client.calls) == 2


def test_ingest_null_states_stored_as_null() -> None:
    repos = memory_repos()
    values = dict(FULL)
    values["WY"] = None
    client = FakeClient({GAMES["GTAV"].topic: values})
    ingest_trends(client, repos.trends, repos.freshness, ["GTAV"], now=NOW)
    rows = {r.state: r.interest for r in repos.trends.get("GTAV", "pre")}
    assert rows["WY"] is None
    assert exposure_z(rows)["WY"] is None


def test_ingest_errors_are_recorded_and_budget_stops_the_rest() -> None:
    repos = memory_repos()
    out = ingest_trends(FakeClient({}, fail=True), repos.trends, repos.freshness, ["GTAV"], now=NOW)
    assert [o.status for o in out] == ["error", "error"]
    fresh = repos.freshness.latest(freshness_source("GTAV", "pre"), None)
    assert fresh is not None
    assert fresh.status == "error"

    class Broke:
        calls = 0

        def interest_by_state(
            self, keyword: str, start: dt.date, end: dt.date
        ) -> dict[str, int | None]:
            Broke.calls += 1
            raise TrendsBudgetError("spent")

    out = ingest_trends(Broke(), repos.trends, repos.freshness, ["GTAV"], now=NOW)
    assert [o.status for o in out] == ["error", "error"]
    assert Broke.calls == 1  # no further requests once the budget is spent


def test_csv_import_stores_window() -> None:
    repos = memory_repos()
    out = import_csv(
        fx("website_export_gtav_post.csv"),
        game="GTAV",
        window="post",
        repo=repos.trends,
        freshness=repos.freshness,
        now=NOW,
    )
    assert out.status == "stored"
    assert stored_values(repos.trends, "GTAV", "post")["WV"] == 100
    fresh = repos.freshness.latest(freshness_source("GTAV", "post"), None)
    assert fresh is not None
    assert fresh.last_occurrence_date == D(2013, 12, 9)
    with pytest.raises(TrendsError, match="unknown game"):
        import_csv("Region,v\nTexas,1\n", game="GTA4", window="pre", repo=repos.trends,
                   freshness=repos.freshness, now=NOW)  # fmt: skip


def test_cli_validates_csv_arguments() -> None:
    from typer.testing import CliRunner

    from gta6fx.cli import app

    r = CliRunner().invoke(app, ["ingest", "trends", "--from-csv", "x.csv", "--game", "GTAV"])
    assert r.exit_code == 2
    assert "--window" in r.output
    r = CliRunner().invoke(app, ["ingest", "trends", "--game", "GTA4"])
    assert r.exit_code == 2
