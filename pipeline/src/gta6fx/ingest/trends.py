"""Google Trends exposure index: interest by US state (PRD §4.5).

Access method, verified live on 2026-11-20:

- the official Google Trends API is an invite-only alpha and was not available,
  and ``pytrends`` is unmaintained; the same public web endpoints it wraps work
  with plain httpx, so we call them directly behind the ``TrendsClient`` Protocol
- flow per window: one cookie request to ``trends.google.com`` (once per run),
  ``/trends/api/explore`` (returns widget tokens), then
  ``/trends/api/widgetdata/comparedgeo`` with the GEO_MAP widget's token, which
  returns 0-100 interest for all 50 states + DC (``hasData: false`` = no data)
- responses start with the anti-XSSI prefix ``)]}'``
- topics (autocomplete): Grand Theft Auto VI ``/g/11tfwwbjts``, Grand Theft
  Auto V ``/m/0hgnzjh``; search-term fallbacks "GTA 6" / "GTA 5"

Windows: ``pre`` = the 8 weeks before launch; ``post`` = launch day through the
latest complete Sunday-Saturday week, capped at 12 weeks. Values are relative
within one request (the top state is 100), so each window is one request.

States without data are stored as ``None`` and excluded from the exposure
z-scores; they are never imputed as 0.
"""

import csv
import datetime as dt
import io
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from gta6fx.db.records import FreshnessRecord, TrendsRecord, TrendsWindow
from gta6fx.db.repositories import FreshnessRepo, TrendsRepo
from gta6fx.ingest.census import STATES
from gta6fx.ingest.http import HttpClient

GameId = Literal["GTA6", "GTAV"]

HOME_URL = "https://trends.google.com/trends/?geo=US"
EXPLORE_URL = "https://trends.google.com/trends/api/explore"
GEO_URL = "https://trends.google.com/trends/api/widgetdata/comparedgeo"

PRE_WEEKS = 8
POST_MAX_WEEKS = 12
CACHE_DAYS = 6
MAX_REQUESTS = 10
#: Fewer states with data than this means the topic is too sparse: try the search term.
MIN_STATES_WITH_DATA = 10


@dataclass(frozen=True)
class GameTrends:
    game: GameId
    launch: dt.date
    topic: str
    term: str


GAMES: dict[str, GameTrends] = {
    "GTA6": GameTrends("GTA6", dt.date(2026, 11, 19), "/g/11tfwwbjts", "GTA 6"),
    "GTAV": GameTrends("GTAV", dt.date(2013, 9, 17), "/m/0hgnzjh", "GTA 5"),
}

_ABBR_BY_NAME = {name.casefold(): abbr for abbr, (_, name) in STATES.items()}


class TrendsError(RuntimeError):
    """Unexpected response shape or unusable CSV."""


class TrendsBudgetError(TrendsError):
    """The per-run request budget is spent."""


# --------------------------------------------------------------------------------------
# windows
# --------------------------------------------------------------------------------------


def last_complete_week_end(today: dt.date) -> dt.date:
    """The most recent Saturday strictly before ``today`` (Trends weeks run Sun-Sat)."""
    back = (today.weekday() - 5) % 7 or 7
    return today - dt.timedelta(days=back)


@dataclass(frozen=True)
class WindowPlan:
    game: GameId
    window: TrendsWindow
    start: dt.date
    end: dt.date
    available: bool
    reason: str = ""


def plan_windows(game: GameTrends, today: dt.date) -> list[WindowPlan]:
    launch = game.launch
    pre_start = launch - dt.timedelta(weeks=PRE_WEEKS)
    pre_end = launch - dt.timedelta(days=1)
    pre_ok = pre_end < today
    post_cap = launch + dt.timedelta(weeks=POST_MAX_WEEKS, days=-1)
    post_end = min(last_complete_week_end(today), post_cap)
    post_ok = post_end >= launch + dt.timedelta(days=6)
    return [
        WindowPlan(game.game, "pre", pre_start, pre_end, pre_ok, "" if pre_ok else "before launch"),
        WindowPlan(
            game.game,
            "post",
            launch,
            post_end if post_ok else launch + dt.timedelta(days=6),
            post_ok,
            "" if post_ok else "no complete week after launch yet",
        ),
    ]


# --------------------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------------------


def strip_xssi(text: str) -> Any:
    start = text.find("{")
    if start < 0:
        raise TrendsError("Trends response has no JSON body")
    try:
        return json.loads(text[start:])
    except ValueError as exc:
        raise TrendsError("Trends response is not valid JSON") from exc


def empty_states() -> dict[str, int | None]:
    return dict.fromkeys(sorted(STATES), None)


def parse_geo_map(text: str) -> dict[str, int | None]:
    """comparedgeo response -> {state abbr: 0-100 or None}, all 51 keys present."""
    payload = strip_xssi(text)
    try:
        rows = payload["default"]["geoMapData"]
    except (KeyError, TypeError) as exc:
        raise TrendsError("Trends response has no default.geoMapData") from exc
    out = empty_states()
    for row in rows:
        code = str(row.get("geoCode", ""))
        abbr = code.removeprefix("US-")
        if abbr not in out:
            continue  # not a state (or outside the 50 + DC)
        has = row.get("hasData") or [False]
        values = row.get("value") or []
        if not has[0] or not values:
            continue
        value = values[0]
        if not isinstance(value, int) or not 0 <= value <= 100:
            raise TrendsError(f"bad Trends value for {abbr}: {value!r}")
        out[abbr] = value
    return out


def geo_widget(explore_text: str) -> tuple[dict[str, Any], str]:
    payload = strip_xssi(explore_text)
    for w in payload.get("widgets", []):
        if w.get("id") == "GEO_MAP":
            return w["request"], w["token"]
    raise TrendsError("Trends explore response has no GEO_MAP widget")


_CSV_VALUE = re.compile(r"^\s*(<1|\d{1,3})\s*$")


def parse_trends_csv(text: str) -> dict[str, int | None]:
    """A website "Interest by subregion" export -> {state abbr: value or None}.

    Accepts the preamble lines Trends adds ("Category: ...", blank lines), a
    header row whose first cell is "Region", and values that are blank (no data
    -> None), "<1" (-> 0), or 0-100.
    """
    lines = text.lstrip("﻿").splitlines()
    try:
        header_idx = next(
            i for i, ln in enumerate(lines) if ln.split(",", 1)[0].strip().casefold() == "region"
        )
    except StopIteration as exc:
        raise TrendsError(
            "CSV has no 'Region' header row (see docs/trends-manual-import.md)"
        ) from exc
    out = empty_states()
    seen = 0
    for row in csv.reader(io.StringIO("\n".join(lines[header_idx + 1 :]))):
        if not row or not row[0].strip():
            continue
        if len(row) < 2:
            raise TrendsError(f"CSV row has no value: {row}")
        abbr = _ABBR_BY_NAME.get(row[0].strip().casefold())
        if abbr is None:
            raise TrendsError(f"unknown state name in CSV: {row[0]!r}")
        cell = row[1].strip()
        if not cell:
            out[abbr] = None
        else:
            m = _CSV_VALUE.match(cell)
            if not m or (m[1] != "<1" and int(m[1]) > 100):
                raise TrendsError(f"bad CSV value for {row[0]}: {cell!r}")
            out[abbr] = 0 if m[1] == "<1" else int(m[1])
        seen += 1
    if seen == 0:
        raise TrendsError("CSV has no state rows")
    return out


# --------------------------------------------------------------------------------------
# z-scores (Model C exposure)
# --------------------------------------------------------------------------------------


def exposure_z(values: Mapping[str, int | None]) -> dict[str, float | None]:
    """Z-score across states with data (population SD); states without data stay None."""
    present = {k: v for k, v in values.items() if v is not None}
    out: dict[str, float | None] = dict.fromkeys(values, None)
    if len(present) < 2:
        return out
    mean = sum(present.values()) / len(present)
    sd = math.sqrt(sum((v - mean) ** 2 for v in present.values()) / len(present))
    if sd == 0:
        return out
    for k, v in present.items():
        out[k] = (v - mean) / sd
    return out


# --------------------------------------------------------------------------------------
# clients
# --------------------------------------------------------------------------------------


@runtime_checkable
class TrendsClient(Protocol):
    def interest_by_state(
        self, keyword: str, start: dt.date, end: dt.date
    ) -> dict[str, int | None]:
        """{state abbr: 0-100 or None} for all 50 states + DC over [start, end]."""
        ...


@dataclass
class RequestBudget:
    limit: int = MAX_REQUESTS
    used: int = 0

    def spend(self, n: int = 1) -> None:
        if self.used + n > self.limit:
            raise TrendsBudgetError(f"Trends request budget of {self.limit} is spent")
        self.used += n


class GoogleTrendsWebClient:
    """The public web endpoints (see module docstring). Every request counts toward ``budget``."""

    def __init__(self, http: HttpClient, budget: RequestBudget) -> None:
        self._http = http
        self.budget = budget
        self._warmed = False

    def _get(self, url: str, params: Mapping[str, str] | None = None) -> str:
        self.budget.spend()
        return self._http.get(url, params=params).text

    def interest_by_state(
        self, keyword: str, start: dt.date, end: dt.date
    ) -> dict[str, int | None]:
        if not self._warmed:
            self._get(HOME_URL)  # sets the NID cookie the API expects
            self._warmed = True
        req = {
            "comparisonItem": [
                {"keyword": keyword, "geo": "US", "time": f"{start.isoformat()} {end.isoformat()}"}
            ],
            "category": 0,
            "property": "",
        }
        explore = self._get(
            EXPLORE_URL,
            {"hl": "en-US", "tz": "0", "req": json.dumps(req, separators=(",", ":"))},
        )
        widget_req, token = geo_widget(explore)
        geo = self._get(
            GEO_URL,
            {
                "hl": "en-US",
                "tz": "0",
                "req": json.dumps(widget_req, separators=(",", ":")),
                "token": token,
            },
        )
        return parse_geo_map(geo)


def fetch_window(
    client: TrendsClient, game: GameTrends, start: dt.date, end: dt.date
) -> tuple[dict[str, int | None], str]:
    """Topic first; fall back to the search term when the topic has too little data."""
    values = client.interest_by_state(game.topic, start, end)
    if sum(v is not None for v in values.values()) >= MIN_STATES_WITH_DATA:
        return values, "topic"
    fallback = client.interest_by_state(game.term, start, end)
    if sum(v is not None for v in fallback.values()) > sum(v is not None for v in values.values()):
        return fallback, "term"
    return values, "topic"


# --------------------------------------------------------------------------------------
# runner
# --------------------------------------------------------------------------------------


@dataclass
class WindowOutcome:
    game: str
    window: str
    status: Literal["stored", "cached", "pending", "error"]
    detail: str = ""
    values: dict[str, int | None] = field(default_factory=dict)


def freshness_source(game: str, window: str) -> str:
    return f"google_trends:{game}:{window}"


def _store(
    repo: TrendsRepo,
    freshness: FreshnessRepo,
    game: str,
    window: TrendsWindow,
    end: dt.date,
    values: Mapping[str, int | None],
    now: dt.datetime,
) -> None:
    repo.upsert(TrendsRecord(game, window, s, v, now) for s, v in sorted(values.items()))
    n = sum(v is not None for v in values.values())
    freshness.record(FreshnessRecord(freshness_source(game, window), None, end, n, "ok", now))


def last_fetched(repo: TrendsRepo, game: str, window: TrendsWindow) -> dt.datetime | None:
    return max((r.fetched_at for r in repo.get(game, window)), default=None)


def ingest_trends(
    client: TrendsClient,
    repo: TrendsRepo,
    freshness: FreshnessRepo,
    games: Sequence[str],
    *,
    now: dt.datetime,
    force: bool = False,
    on_window: Callable[[WindowOutcome], None] | None = None,
) -> list[WindowOutcome]:
    """Fetch every available window not fetched in the last 6 days (unless ``force``)."""
    outcomes: list[WindowOutcome] = []
    budget_spent = False

    def emit(o: WindowOutcome) -> None:
        outcomes.append(o)
        if on_window:
            on_window(o)

    for game_id in games:
        game = GAMES[game_id]
        for plan in plan_windows(game, now.date()):
            span = f"{plan.start}..{plan.end}"
            if not plan.available:
                emit(WindowOutcome(game_id, plan.window, "pending", f"{span}: {plan.reason}"))
                continue
            last = last_fetched(repo, game_id, plan.window)
            if not force and last is not None and now - last < dt.timedelta(days=CACHE_DAYS):
                emit(WindowOutcome(game_id, plan.window, "cached", f"fetched {last:%Y-%m-%d}"))
                continue
            if budget_spent:
                emit(WindowOutcome(game_id, plan.window, "error", "request budget spent"))
                continue
            try:
                values, used = fetch_window(client, game, plan.start, plan.end)
            except TrendsBudgetError as exc:
                budget_spent = True
                emit(WindowOutcome(game_id, plan.window, "error", str(exc)))
                continue
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}"[:500]
                freshness.record(
                    FreshnessRecord(
                        freshness_source(game_id, plan.window), None, None, 0, "error", now,
                        error=msg,
                    )
                )  # fmt: skip
                emit(WindowOutcome(game_id, plan.window, "error", msg))
                continue
            _store(repo, freshness, game_id, plan.window, plan.end, values, now)
            n = sum(v is not None for v in values.values())
            emit(
                WindowOutcome(
                    game_id, plan.window, "stored", f"{span} via {used}: {n}/51 states", values
                )
            )
    return outcomes


def import_csv(
    text: str,
    *,
    game: str,
    window: TrendsWindow,
    repo: TrendsRepo,
    freshness: FreshnessRepo,
    now: dt.datetime,
    today: dt.date | None = None,
) -> WindowOutcome:
    """Manual fallback: store a website CSV export for one (game, window)."""
    if game not in GAMES:
        raise TrendsError(f"unknown game {game!r}")
    values = parse_trends_csv(text)
    plans = {p.window: p for p in plan_windows(GAMES[game], today or now.date())}
    _store(repo, freshness, game, window, plans[window].end, values, now)
    n = sum(v is not None for v in values.values())
    return WindowOutcome(game, window, "stored", f"CSV import: {n}/51 states", values)


def stored_values(repo: TrendsRepo, game: str, window: TrendsWindow) -> dict[str, int | None]:
    return {r.state: r.interest for r in repo.get(game, window)}


def top_states(values: Mapping[str, int | None], n: int = 5) -> list[tuple[str, int]]:
    present = [(k, v) for k, v in values.items() if v is not None]
    return sorted(present, key=lambda kv: (-kv[1], kv[0]))[:n]


def missing_states(values: Mapping[str, int | None]) -> list[str]:
    return sorted(k for k, v in values.items() if v is None)
