"""Game-agnostic analysis: Models A, B, C, placebos, pooling, and verdicts for one game.

``analyze_game`` reads daily counts (and Trends exposure for Model C) from the
repositories, runs every model, and writes the results to ``ResultsRepo`` under the
game. It is used by ``gta6fx analyze --game GTAV`` (historical) and by the nightly
orchestrator for GTA 6 (PRD §8).

Per city x offense cell:

1. the series from ``training_start`` to ``GameConfig.analysis_end`` (lag buffer and
   the 12-week cap applied), cut at the longest evaluation window that fits;
2. daily or weekly granularity (PRD §4.2 rule; homicide always weekly);
3. Model A (BSTS) and Model B (ITS); Model A placebos on dates shared by the whole game;

then the city x offense grid gets BH q-values and verdicts, each offense gets a
DerSimonian-Laird national estimate (with pooled placebos and pooled Model B for the
methods badge), and Model C runs per offense on the city panel.

Cells run in parallel (joblib, one job per cell). Before an evaluation window fits
(``collecting``), Model A still runs on the days collected so far, for the
observed-vs-counterfactual chart, but placebos and verdicts are skipped.

Results (``ResultRecord.model``): per cell ``effect`` (contract Effect), ``bsts``,
``its``, ``placebo``, ``series``; per offense at scope ``national``: ``effect``,
``pooled``, ``did``; and one ``meta`` record at scope ``_run`` with the status, day
count, data-through date, cities, and the placebo summary.
"""

import datetime as dt
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pandas as pd
from joblib import Parallel, delayed
from pydantic import BaseModel, ConfigDict, Field

from gta6fx.config.games import GameConfig
from gta6fx.db.records import ResultRecord
from gta6fx.db.repositories import Repositories
from gta6fx.models.bsts import BstsConfig, BstsResult, fit_bsts
from gta6fx.models.did import DidConfig, fit_did
from gta6fx.models.its import ItsConfig, ItsResult, fit_its
from gta6fx.models.placebo import (
    PlaceboDate,
    PlaceboOutcome,
    false_positive_rate,
    histogram,
    placebo_dates,
    run_placebos,
)
from gta6fx.models.pooling import CityEstimate, pool_city_effects, pool_placebo_effects
from gta6fx.models.verdict import (
    GridCell,
    PooledCell,
    VerdictConfig,
    assemble_grid,
    assemble_pooled,
)
from gta6fx.transform.calendar import app_status, make_features, make_weekly_features
from gta6fx.transform.did_panel import load_did_panel
from gta6fx.transform.granularity import choose_granularity, to_weekly
from gta6fx_contracts import AppStatus, DidResult, Effect, OffenseGroup, PlaceboSummary, Verdict

if TYPE_CHECKING:
    from gta6fx.cities_verify import VerifiedCities
    from gta6fx.config.registry import CitiesConfig
    from gta6fx.db.repositories import FreshnessRepo

__all__ = [
    "ALL_OFFENSES",
    "AnalysisCity",
    "AnalyzeConfig",
    "CellResult",
    "GameAnalysis",
    "analysis_cities",
    "analyze_game",
    "new_run_id",
]

ALL_OFFENSES: tuple[str, ...] = tuple(o.value for o in OffenseGroup)
NATIONAL = "national"
RUN_SCOPE = "_run"


class AnalyzeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    offenses: tuple[str, ...] = ALL_OFFENSES
    bsts: BstsConfig = BstsConfig()
    its: ItsConfig = ItsConfig()
    did: DidConfig = DidConfig()
    verdict: VerdictConfig = VerdictConfig()
    placebo_n_random: int = Field(default=20, ge=0)
    placebo_min_lead_days: int = Field(default=365, ge=28)
    placebo_seed: int = 0
    granularity_threshold: float = Field(default=5.0, gt=0)
    min_pool_cities: int = Field(default=2, ge=1)
    n_jobs: int = -1

    def digest(self) -> str:
        blob = json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()[:16]


@dataclass(frozen=True)
class AnalysisCity:
    slug: str
    state: str
    stale: bool = False


@dataclass(frozen=True)
class CellResult:
    slug: str
    offense: str
    data_through: dt.date
    bsts: BstsResult
    its: ItsResult | None = None
    placebos: tuple[PlaceboOutcome, ...] = ()
    granularity: str | None = None
    window_days: int = 0
    stale: bool = False
    post_days: int = 0  # post-launch days available (before the window cut)


@dataclass
class GameAnalysis:
    run_id: str
    game: GameConfig
    status: AppStatus
    days_post_launch: int
    data_through: dt.date
    cells: dict[tuple[str, str], CellResult]
    effects: dict[tuple[str, str], Effect]
    national: dict[str, Effect]
    did: dict[str, DidResult]
    placebo: PlaceboSummary | None
    records: list[ResultRecord] = field(default_factory=list)


# --------------------------------------------------------------------------------------
# one cell (runs in a worker)
# --------------------------------------------------------------------------------------


def _load_series(
    repos: Repositories, slug: str, offense: str, start: dt.date, end: dt.date
) -> pd.Series:
    rows = repos.daily_counts.series(slug, offense, start, end)
    if not rows:
        return pd.Series(dtype=float)
    s = pd.Series({r.date: float(r.count) for r in rows}).sort_index()
    s.index = pd.DatetimeIndex(s.index)
    return s


def _fit_cell(
    slug: str,
    offense: str,
    daily: pd.Series,
    game: GameConfig,
    config: AnalyzeConfig,
    dates_by_window: dict[int, list[PlaceboDate]],
    stale: bool,
    fallback_through: dt.date,
) -> CellResult:
    launch = game.launch_date
    if daily.empty:
        failed = BstsResult(failed=True, reason="no data")
        return CellResult(slug, offense, fallback_through, failed, stale=stale)
    post_days = int((daily.index >= pd.Timestamp(launch)).sum())
    window = game.window_for(post_days)
    # cut at the evaluation window; while collecting, model the days seen so far
    cut = launch + dt.timedelta(days=window - 1) if window else None
    series = daily[daily.index <= pd.Timestamp(cut)] if cut else daily
    try:
        gran = choose_granularity(
            series,
            config.granularity_threshold,
            offense=offense,
            training_end=launch - dt.timedelta(days=1),
        )
    except ValueError:
        gran = "daily"
    cal = game.calendar()
    if gran == "weekly":
        series = to_weekly(series).series
        features = make_weekly_features(pd.DatetimeIndex(series.index), cal)
    else:
        features = make_features(pd.DatetimeIndex(series.index), cal)
    through = (
        (pd.Timestamp(series.index[-1]) + pd.Timedelta(days=6 if gran == "weekly" else 0)).date()
        if len(series)
        else fallback_through
    )

    bsts = fit_bsts(series, features, launch, config.bsts)
    if window == 0:
        return CellResult(
            slug, offense, through, bsts, granularity=gran, stale=stale, post_days=post_days
        )
    its = fit_its(series, features, launch, config.its)
    placebos = tuple(
        run_placebos(
            series, features, dates_by_window[window], window, config.bsts, launch_date=launch
        )
    )
    return CellResult(slug, offense, through, bsts, its, placebos, gran, window, stale, post_days)


# --------------------------------------------------------------------------------------
# game
# --------------------------------------------------------------------------------------


def _effect_estimate(slug: str, e: Effect | None, stale: bool) -> CityEstimate:
    if e is None:
        return CityEstimate(slug, None, None, None, stale=stale, insufficient=True)
    return CityEstimate(
        slug,
        e.effect_pct,
        e.ci_low,
        e.ci_high,
        stale=stale,
        insufficient=e.verdict is Verdict.insufficient_data,
    )


def _its_estimate(slug: str, e: Effect | None, stale: bool) -> CityEstimate:
    its = e.its if e is not None and e.verdict is not Verdict.insufficient_data else None
    if its is None:
        return CityEstimate(slug, None, None, None, stale=stale, insufficient=True)
    return CityEstimate(slug, its.level_pct, its.ci_low, its.ci_high, stale=stale)


def _status(game: GameConfig, today: dt.date, cells: Sequence[CellResult]) -> tuple[AppStatus, int]:
    if game.historical:
        return AppStatus.estimating, game.max_window_days
    if today < game.launch_date:
        return AppStatus.pre_launch, 0
    live = [c for c in cells if not c.stale]
    collected = min(max((c.post_days for c in live), default=0), game.max_window_days)
    status = app_status(today, game.launch_date, collected, game.min_window_days)
    return status, collected


def analyze_game(
    repos: Repositories,
    game: GameConfig,
    cities: Sequence[AnalysisCity],
    *,
    today: dt.date,
    run_id: str,
    config: AnalyzeConfig | None = None,
    save: bool = True,
) -> GameAnalysis:
    """Run the full analysis for one game and (by default) save it to ``repos.results``."""
    config = config or AnalyzeConfig()
    end = game.analysis_end(today)
    start = game.training_start
    placebo_cfg = game.placebo(
        n_random=config.placebo_n_random,
        min_lead_days=config.placebo_min_lead_days,
        seed=config.placebo_seed,
    )
    dates_by_window = {
        w: placebo_dates(game.launch_date, start, w, placebo_cfg) for w in game.windows_days
    }

    jobs = [
        delayed(_fit_cell)(
            c.slug,
            offense,
            _load_series(repos, c.slug, offense, start, end),
            game,
            config,
            dates_by_window,
            c.stale,
            end,
        )
        for c in cities
        for offense in config.offenses
    ]
    results: list[CellResult] = list(Parallel(n_jobs=config.n_jobs, backend="loky")(jobs))
    cells = {(r.slug, r.offense): r for r in results}
    status, days_post = _status(game, today, results)

    # --- grid verdicts: every cell once estimating (cells without a window or data become
    # insufficient_data, so gaps are shown rather than dropped, PRD §4.2); none before
    grid = {
        k: GridCell(
            c.bsts,
            c.data_through,
            [o.effect_pct for o in c.placebos if not o.failed and o.effect_pct is not None],
            c.its,
            c.stale,
        )
        for k, c in cells.items()
        if status is AppStatus.estimating
    }
    effects = assemble_grid(grid, config.verdict)

    # --- national pooled estimates
    pooled_cells: dict[str, PooledCell] = {}
    pooled_effects: dict[str, Any] = {}
    pooled_placebos: dict[str, list[float]] = {}
    for offense in config.offenses:
        members = [c for c in cities if (c.slug, offense) in cells]
        ests = [_effect_estimate(c.slug, effects.get((c.slug, offense)), c.stale) for c in members]
        pooled = pool_city_effects(ests)
        its = pool_city_effects(
            _its_estimate(c.slug, effects.get((c.slug, offense)), c.stale) for c in members
        )
        by_date: dict[dt.date, list[CityEstimate]] = {}
        for c in members:
            cell = cells[(c.slug, offense)]
            if c.stale or effects.get((c.slug, offense)) is None:
                continue
            for o in cell.placebos:
                if not o.failed:
                    by_date.setdefault(o.date, []).append(
                        CityEstimate(c.slug, o.effect_pct, o.ci_low, o.ci_high)
                    )
        placebos = pool_placebo_effects(by_date, min_cities=config.min_pool_cities)
        used = [cells[(s, offense)] for s in (pooled.cities if pooled else ())]
        window = min((u.window_days for u in used), default=0)
        through = min((u.data_through for u in used), default=end)
        pooled_cells[offense] = PooledCell(pooled, window, through, placebos, its)
        pooled_effects[offense] = pooled
        pooled_placebos[offense] = placebos
    national = (
        assemble_pooled(pooled_cells, config.verdict) if status is AppStatus.estimating else {}
    )

    # --- Model C
    did: dict[str, DidResult] = {}
    if status is AppStatus.estimating:
        stale = frozenset(c.slug for c in cities if c.stale)
        only = frozenset(c.slug for c in cities)
        for offense in config.offenses:
            panel = load_did_panel(
                repos, game.game.value, offense, start, end, exclude=stale, only=only
            )
            did[offense] = fit_did(panel, game.launch_date, config.did).to_contract(
                panel.data_through or end
            )

    # --- placebo summary (headline offense)
    placebo_summary: PlaceboSummary | None = None
    head = "all_total" if "all_total" in config.offenses else config.offenses[0]
    if status is AppStatus.estimating and pooled_placebos.get(head):
        fits = [o for c in cells.values() for o in c.placebos]
        hist = histogram(pooled_placebos[head])
        placebo_summary = PlaceboSummary(
            fpr_model_a=false_positive_rate(fits) or 0.0,
            n_placebos=sum(b.n for b in hist),
            histogram=hist,
        )

    through_all = [c.data_through for c in cells.values() if not c.stale and c.post_days]
    out = GameAnalysis(
        run_id=run_id,
        game=game,
        status=status,
        days_post_launch=days_post,
        data_through=min(through_all, default=end),
        cells=cells,
        effects=effects,
        national=national,
        did=did,
        placebo=placebo_summary,
    )
    out.records = _records(out, cities, pooled_effects, config)
    if save:
        repos.results.save(out.records)
    return out


# --------------------------------------------------------------------------------------
# persistence
# --------------------------------------------------------------------------------------


def _jsonable(obj: Any) -> Any:
    return json.loads(json.dumps(obj, default=str))


def _records(
    a: GameAnalysis,
    cities: Sequence[AnalysisCity],
    pooled: dict[str, Any],
    config: AnalyzeConfig,
) -> list[ResultRecord]:
    game = a.game.game.value
    recs: list[ResultRecord] = []

    def add(scope: str, offense: str, model: str, payload: Any) -> None:
        recs.append(ResultRecord(a.run_id, game, scope, offense, model, _jsonable(payload)))

    for (slug, offense), c in sorted(a.cells.items()):
        meta = {"granularity": c.granularity, "window_days": c.window_days, "stale": c.stale,
                "data_through": c.data_through.isoformat()}  # fmt: skip
        add(slug, offense, "bsts", {**c.bsts.model_dump(mode="json", exclude={"series"}), **meta})
        add(slug, offense, "series", {"points": [p.model_dump(mode="json") for p in c.bsts.series]})
        if c.its is not None:
            add(slug, offense, "its", c.its.model_dump(mode="json"))
        if c.placebos:
            add(slug, offense, "placebo", {"outcomes": [o.__dict__ for o in c.placebos]})
        effect = a.effects.get((slug, offense))
        if effect is not None:
            add(slug, offense, "effect", effect.model_dump(mode="json"))
    for offense in config.offenses:
        if offense in a.national:
            add(NATIONAL, offense, "effect", a.national[offense].model_dump(mode="json"))
        p = pooled.get(offense)
        if p is not None:
            add(NATIONAL, offense, "pooled", {**p.__dict__, "cities": list(p.cities)})
        if offense in a.did:
            add(NATIONAL, offense, "did", a.did[offense].model_dump(mode="json"))
    add(
        RUN_SCOPE,
        "all_total",
        "meta",
        {
            "status": a.status.value,
            "launch_date": a.game.launch_date.isoformat(),
            "days_post_launch": a.days_post_launch,
            "min_days_required": a.game.min_window_days,
            "data_through": a.data_through.isoformat(),
            "cities": [c.__dict__ for c in cities],
            "offenses": list(config.offenses),
            "config_hash": config.digest(),
            "placebo": a.placebo.model_dump(mode="json") if a.placebo else None,
        },
    )
    return recs


# --------------------------------------------------------------------------------------
# city selection and run ids
# --------------------------------------------------------------------------------------

#: A city whose latest occurrence is older than this is stale (PRD §7.4).
STALE_DAYS = 14


def analysis_cities(
    game: GameConfig,
    verified: "VerifiedCities",
    registry: "CitiesConfig",
    freshness: "FreshnessRepo | None" = None,
    *,
    today: dt.date,
    only: Sequence[str] | None = None,
) -> list[AnalysisCity]:
    """Included cities for a game, in verified order (GTA V: ``gtav_eligible`` only).

    Live games mark a city stale when its freshness record is older than
    ``STALE_DAYS``; historical games never have stale cities."""
    from gta6fx.ingest.city_ingest import FRESHNESS_SOURCE

    wanted = set(only) if only else None
    out: list[AnalysisCity] = []
    for v in verified.included:
        if game.historical and not v.gtav_eligible:
            continue
        if wanted is not None and v.slug not in wanted:
            continue
        stale = False
        if not game.historical and freshness is not None:
            rec = freshness.latest(FRESHNESS_SOURCE, v.slug)
            last = rec.last_occurrence_date if rec else None
            stale = last is None or (today - last).days > STALE_DAYS
        out.append(AnalysisCity(v.slug, registry.get(v.slug).state, stale))
    if wanted is not None:
        missing = wanted - {c.slug for c in out}
        if missing:
            raise KeyError(
                f"not an analysis city for {game.game.value}: {', '.join(sorted(missing))}"
            )
    return out


def new_run_id(now: dt.datetime, salt: str = "") -> str:
    """``2026-12-22T09:00:00Z-ab12cd`` (PRD §8.2)."""
    stamp = now.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{stamp}-{hashlib.sha256(f'{stamp}{salt}'.encode()).hexdigest()[:6]}"
