"""Build the published JSON documents (PRD §8.2) from one run's ``ResultsRepo`` records.

For each game: a ``ResultsBundle`` plus series files (``series/{scope}/{offense}.json``,
under ``gtav/`` for GTA V); then one ``Manifest`` for the whole tree. Every document is
validated against the contract while it is built (pydantic models) and again as JSON
before it is written (``PublishTree.validate``).

Series files merge observed daily counts (``DailyCountsRepo``) with Model A's
counterfactual band, over a display window that starts ``series_lookback_days`` before
launch. Live games also include the lag-buffer days (observed only, no band,
``is_lag_buffer``). The national series is the sum over non-stale cities; its band
combines city half-widths in quadrature. That is a display aid only: the published
national *estimate* is the DerSimonian-Laird pooled effect.

Only aggregated counts are published (CLAUDE.md §1 rule 8): no incident rows.
"""

import datetime as dt
import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from gta6fx.config.games import GameConfig
from gta6fx.config.registry import CitiesConfig, CityConfig, split_ref
from gta6fx.db.records import ResultRecord
from gta6fx.db.repositories import Repositories
from gta6fx.ingest.census import STATES, load_population
from gta6fx.ingest.trends import exposure_z
from gta6fx.sources import SOURCES
from gta6fx.summarize.units import SummaryUnit, UnitKind
from gta6fx_contracts import (
    SCHEMA_VERSION,
    AppStatus,
    City,
    CityOffense,
    DidResult,
    Effect,
    ExposureState,
    FreshnessStatus,
    Game,
    Headline,
    Manifest,
    OffenseEffect,
    OffenseGroup,
    PlaceboSummary,
    ResultsBundle,
    RtciBlock,
    SeriesFile,
    SeriesPoint,
    Source,
    SourceFreshness,
    Summary,
    Verdict,
)

NATIONAL = "national"
RUN_SCOPE = "_run"
HEADLINE_OFFENSE = OffenseGroup.all_total.value
BASE_SOURCES = ("city_portals", "rtci", "fbi_cde", "google_trends", "census_pep")

Summarizer = Callable[[SummaryUnit], Summary]


class PublishError(RuntimeError):
    """The results cannot be turned into contract-valid documents."""


@dataclass
class GamePublication:
    game: GameConfig
    bundle: ResultsBundle
    series: dict[tuple[str, str], SeriesFile] = field(default_factory=dict)

    @property
    def prefix(self) -> str:
        return "gtav/" if self.game.game is Game.GTAV else ""

    def files(self) -> dict[str, str]:
        out = {f"{self.prefix}bundle.json": self.bundle.model_dump_json(indent=None)}
        for (scope, offense), s in sorted(self.series.items()):
            out[f"{self.prefix}series/{scope}/{offense}.json"] = s.model_dump_json()
        return out


@dataclass
class PublishTree:
    """Relative path -> JSON text, ready to write."""

    files: dict[str, str]
    manifest: Manifest

    def validate(self) -> None:
        """Re-parse every document from its JSON text with the contract models."""
        for path, text in self.files.items():
            if path == "manifest.json":
                Manifest.model_validate_json(text)
            elif path.endswith("bundle.json"):
                ResultsBundle.model_validate_json(text)
            elif "/series/" in f"/{path}":
                SeriesFile.model_validate_json(text)
            else:
                raise PublishError(f"unexpected file in publish tree: {path}")


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


def _index(records: Iterable[ResultRecord], game: Game) -> dict[tuple[str, str, str], Any]:
    return {(r.scope, r.offense, r.model): r.payload for r in records if r.game == game.value}


def portal_source(city: CityConfig) -> Source | None:
    ref = city.dataset_ref
    if ref is None:
        return None
    if city.adapter == "arcgis":
        url = ref
    else:
        host, ident = split_ref(city.adapter, ref)
        url = f"https://{host}/d/{ident}" if city.adapter == "socrata" else f"https://{host}/"
    return Source(
        name=f"{city.name} open data",
        url=url,
        attribution=(
            f"{city.name} police incident data from the city's open-data portal, "
            "aggregated to daily counts by offense group."
        ),
    )


def _population(repos: Repositories, registry: CitiesConfig, slug: str) -> int | None:
    rec = repos.cities.get(slug)
    if rec is not None and rec.population:
        return rec.population
    for row in load_population():
        if row.kind == "city" and row.key == slug:
            return row.population
    return None


def _exposure(repos: Repositories, game: Game, status: AppStatus) -> list[ExposureState]:
    pre = {r.state: r.interest for r in repos.trends.get(game.value, "pre")}
    post = {r.state: r.interest for r in repos.trends.get(game.value, "post")}
    # PRD §4.5: z of post-launch interest (pre_launch: anticipation window instead)
    z = exposure_z(pre if status is AppStatus.pre_launch else post)
    return [
        ExposureState(
            state=abbr,
            fips=fips,
            interest_post=None if status is AppStatus.pre_launch else post.get(abbr),
            interest_pre=pre.get(abbr),
            z=z.get(abbr),
        )
        for abbr, (fips, _) in sorted(STATES.items())
    ]


def _insufficient(through: dt.date) -> Effect:
    return Effect(
        effect_pct=None, ci_low=None, ci_high=None, verdict=Verdict.insufficient_data,
        placebo_p=None, q_value=None, methods_agree=None, window_days=0, data_through=through,
    )  # fmt: skip


# --------------------------------------------------------------------------------------
# series
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SeriesWindow:
    start: dt.date
    end: dt.date  # last displayed day
    analysis_end: dt.date  # later days are the lag buffer


def series_window(game: GameConfig, today: dt.date, lookback_days: int) -> SeriesWindow:
    start = max(game.training_start, game.launch_date - dt.timedelta(days=lookback_days))
    end = game.max_end if game.historical else min(today - dt.timedelta(days=1), game.max_end)
    return SeriesWindow(start, max(end, start), game.analysis_end(today))


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 1)


def city_series(
    repos: Repositories,
    game: GameConfig,
    slug: str,
    offense: str,
    model_points: Sequence[Mapping[str, Any]],
    granularity: str | None,
    window: SeriesWindow,
) -> SeriesFile:
    """Observed counts merged with Model A's band over the display window."""
    launch = game.launch_date
    band = {dt.date.fromisoformat(p["date"]): p for p in model_points}
    if granularity == "weekly":
        pts = [
            SeriesPoint(
                date=d,
                observed=round(float(p["observed"]), 1),
                cf_mean=_r(p["cf_mean"]),
                cf_low=_r(p["cf_low"]),
                cf_high=_r(p["cf_high"]),
                is_post=d >= launch,
                is_lag_buffer=False,
            )
            for d, p in sorted(band.items())
            if window.start <= d <= window.end
        ]
        return SeriesFile(pts)
    rows = repos.daily_counts.series(slug, offense, window.start, window.end)
    pts = []
    for row in rows:
        p = band.get(row.date)
        lag = row.date > window.analysis_end
        has_band = p is not None and not lag and p.get("cf_mean") is not None
        pts.append(
            SeriesPoint(
                date=row.date,
                observed=float(row.count),
                cf_mean=_r(p["cf_mean"]) if has_band and p else None,
                cf_low=_r(p["cf_low"]) if has_band and p else None,
                cf_high=_r(p["cf_high"]) if has_band and p else None,
                is_post=row.date >= launch,
                is_lag_buffer=lag,
            )
        )
    return SeriesFile(pts)


def national_series(parts: Sequence[SeriesFile]) -> SeriesFile | None:
    """Sum of city series on dates every city has; band half-widths in quadrature."""
    if not parts:
        return None
    by_date: list[dict[dt.date, SeriesPoint]] = [{p.date: p for p in s.root} for s in parts]
    common = sorted(set.intersection(*(set(d) for d in by_date)))
    out = []
    for d in common:
        pts = [m[d] for m in by_date]
        observed = sum(p.observed for p in pts)
        cf: tuple[float | None, float | None, float | None] = (None, None, None)
        if all(p.cf_mean is not None for p in pts):
            mean = sum(p.cf_mean or 0.0 for p in pts)
            lo = math.sqrt(sum(((p.cf_mean or 0) - (p.cf_low or 0)) ** 2 for p in pts))
            hi = math.sqrt(sum(((p.cf_high or 0) - (p.cf_mean or 0)) ** 2 for p in pts))
            cf = (round(max(0.0, mean - lo), 1), round(mean, 1), round(mean + hi, 1))
        out.append(
            SeriesPoint(
                date=d,
                observed=round(observed, 1),
                cf_low=cf[0],
                cf_mean=cf[1],
                cf_high=cf[2],
                is_post=pts[0].is_post,
                is_lag_buffer=any(p.is_lag_buffer for p in pts),
            )
        )
    return SeriesFile(out)


# --------------------------------------------------------------------------------------
# bundle
# --------------------------------------------------------------------------------------


def build_game_publication(
    repos: Repositories,
    run_id: str,
    game: GameConfig,
    registry: CitiesConfig,
    *,
    today: dt.date,
    generated_at: dt.datetime,
    summarize: Summarizer,
    series_lookback_days: int = 182,
) -> GamePublication:
    """The bundle and series files for one game, from ``analyze_game`` records."""
    from gta6fx.summarize.units import units_from_results

    records = repos.results.list(run_id, game.game.value)
    idx = _index(records, game.game)
    meta = idx.get((RUN_SCOPE, HEADLINE_OFFENSE, "meta"))
    if meta is None:
        raise PublishError(f"run {run_id} has no {game.game.value} analysis results")
    status = AppStatus(meta["status"])
    estimating = status is AppStatus.estimating
    data_through = dt.date.fromisoformat(meta["data_through"])
    offenses: list[str] = list(meta.get("offenses", []))
    meta_cities: list[dict[str, Any]] = meta.get("cities", [])

    names = {c["slug"]: registry.get(c["slug"]).name for c in meta_cities}
    summaries = {u.unit_id: summarize(u) for u in units_from_results(records, game.game, names)}

    def unit_summary(kind: UnitKind, area: str) -> Summary | None:
        return summaries.get(f"{game.game.value}:{kind}:{area}")

    # --- cities
    cities: list[City] = []
    city_sources: list[Source] = []
    for c in meta_cities:
        slug = c["slug"]
        cfg = registry.get(slug)
        pop = _population(repos, registry, slug)
        if pop is None:
            raise PublishError(f"no population for {slug}; run `gta6fx ingest census`")
        bsts = idx.get((slug, HEADLINE_OFFENSE, "bsts")) or {}
        through = dt.date.fromisoformat(bsts.get("data_through") or meta["data_through"])
        overall: Effect | None = None
        city_offenses: list[CityOffense] = []
        if estimating:
            raw = idx.get((slug, HEADLINE_OFFENSE, "effect"))
            overall = Effect.model_validate(raw) if raw else _insufficient(through)
            city_offenses = [
                CityOffense(offense=OffenseGroup(o), effect=Effect.model_validate(e))
                for o in offenses
                if o != HEADLINE_OFFENSE and (e := idx.get((slug, o, "effect"))) is not None
            ]
        cities.append(
            City(
                slug=slug,
                name=cfg.name,
                state=cfg.state,
                lat=cfg.lat,
                lon=cfg.lon,
                population=pop,
                data_through=through,
                stale=bool(c.get("stale")),
                overall=overall,
                offenses=city_offenses,
                summary=unit_summary("city", cfg.name) if estimating else None,
            )
        )
        src = portal_source(cfg)
        if src is not None:
            city_sources.append(src)

    # --- national
    headline: Headline | None = None
    status_summary: Summary | None = None
    national: list[OffenseEffect] = []
    did: DidResult | None = None
    placebo: PlaceboSummary | None = None
    head_kind: UnitKind = "gtav" if game.game is Game.GTAV else "headline"
    if estimating:
        raw = idx.get((NATIONAL, HEADLINE_OFFENSE, "effect"))
        head_effect = Effect.model_validate(raw) if raw else _insufficient(data_through)
        pooled = idx.get((NATIONAL, HEADLINE_OFFENSE, "pooled")) or {}
        n_pooled = len(pooled.get("cities") or []) or len(meta_cities)
        summary = unit_summary(head_kind, f"{n_pooled} US cities") or summarize(
            SummaryUnit.from_effect(
                head_kind,
                game.game,
                f"{n_pooled} US cities",
                n_pooled,
                head_effect,
                launch_date=game.launch_date,
                days_post_launch=int(meta["days_post_launch"]),
                min_days_required=int(meta["min_days_required"]),
            )
        )
        headline = Headline(
            **head_effect.model_dump(), scope="national_pooled",
            offense=OffenseGroup.all_total, summary=summary,
        )  # fmt: skip
        national = [
            OffenseEffect(offense=OffenseGroup(o), effect=Effect.model_validate(e))
            for o in offenses
            if o != HEADLINE_OFFENSE and (e := idx.get((NATIONAL, o, "effect"))) is not None
        ]
        did_raw = idx.get((NATIONAL, HEADLINE_OFFENSE, "did"))
        did = DidResult.model_validate(did_raw) if did_raw else None
        placebo = PlaceboSummary.model_validate(meta["placebo"]) if meta.get("placebo") else None
    else:
        status_summary = unit_summary(head_kind, f"{len(meta_cities)} US cities")

    bundle = ResultsBundle(
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        generated_at=generated_at,
        game=game.game,
        launch_date=game.launch_date,
        status=status,
        days_post_launch=int(meta["days_post_launch"]),
        min_days_required=int(meta["min_days_required"]),
        data_through=data_through,
        headline=headline,
        status_summary=status_summary,
        exposure=_exposure(repos, game.game, status),
        cities=cities,
        offenses=national,
        did=did,
        placebo=placebo,
        rtci=RtciBlock(available=False, effect=None),  # RTCI Model A: deferred (PRD §5.6)
        sources=[SOURCES[s] for s in BASE_SOURCES] + city_sources,
    )

    # --- series
    window = series_window(game, today, series_lookback_days)
    stale = {c["slug"] for c in meta_cities if c.get("stale")}
    series: dict[tuple[str, str], SeriesFile] = {}
    for offense in offenses:
        live_parts: list[SeriesFile] = []
        grans = set()
        for c in meta_cities:
            slug = c["slug"]
            bsts = idx.get((slug, offense, "bsts"))
            if bsts is None:
                continue
            pts = (idx.get((slug, offense, "series")) or {}).get("points", [])
            gran = bsts.get("granularity")
            s = city_series(repos, game, slug, offense, pts, gran, window)
            if not s.root:
                continue
            series[(slug, offense)] = s
            if slug not in stale:
                live_parts.append(s)
                grans.add(gran)
        if len(grans) == 1:  # never sum daily and weekly series
            nat = national_series(live_parts)
            if nat is not None and nat.root:
                series[(NATIONAL, offense)] = nat
    return GamePublication(game, bundle, series)


def build_tree(
    publications: Sequence[GamePublication],
    repos: Repositories,
    *,
    run_id: str,
    generated_at: dt.datetime,
    git_sha: str,
    config_hash: str,
) -> PublishTree:
    """All files plus the manifest (status and data-through of the live game)."""
    if not publications:
        raise PublishError("nothing to publish")
    files: dict[str, str] = {}
    for pub in publications:
        files.update(pub.files())
    live = next((p for p in publications if p.game.game is Game.GTA6), publications[0])
    freshness = [
        SourceFreshness(
            source=f.source,
            city_slug=f.city_slug,
            last_occurrence_date=f.last_occurrence_date,
            rows=f.rows,
            status=FreshnessStatus(f.status),
            error=f.error,
            checked_at=f.checked_at,
        )
        for f in repos.freshness.latest_all()
    ]
    manifest = Manifest(
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        generated_at=generated_at,
        git_sha=git_sha,
        config_hash=config_hash,
        status=live.bundle.status,
        data_through=live.bundle.data_through,
        files=sorted([*files, "manifest.json"]),
        freshness=freshness,
    )
    files["manifest.json"] = manifest.model_dump_json()
    tree = PublishTree(files, manifest)
    tree.validate()
    return tree


def json_keys(text: str) -> set[str]:
    """Every object key in a JSON document (privacy tests)."""
    keys: set[str] = set()

    def walk(o: object) -> None:
        if isinstance(o, dict):
            keys.update(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(json.loads(text))
    return keys
