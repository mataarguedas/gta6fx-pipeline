"""Nightly run graph (PRD §8): ingest -> analyze -> summarize -> publish -> revalidate.

``run_nightly`` is backend-agnostic: everything with side effects (ingest steps, the
summarizer, revalidation, healthchecks, the clock) is injected through
``NightlyDeps``, so tests drive it with in-memory repositories and fake adapters.
``live_deps`` wires the real ones.

Order:

1. ``model_runs`` row (run id, git SHA, config hash), healthcheck ``start``;
2. ingest steps: cities (incremental) -> national (monthly cadence, built into
   ``ingest_rtci``) -> trends (weekly cadence, the 6-day cache in ``ingest_trends``);
3. per game: ``analyze_game`` (features, Models A/B/C, placebos, pooling, verdicts;
   status from PRD §5.7) -> bundle + series with summaries;
4. one validated publish tree -> atomic publish (``runs/{run_id}`` + ``latest`` swap,
   keep 7);
5. run marked ``succeeded``; revalidate webhook and healthcheck ``success``.

Any exception before step 5 marks the run ``failed``, pings ``fail``, and publishes
nothing: ``latest`` keeps pointing at the previous good run. Revalidation and
healthcheck failures are logged and never fail the run.

``dry_run`` builds and writes the full tree (to ``PUBLISH_DIR``, default
``./publish``) but makes no OpenAI calls (templates only) and sends no revalidate or
healthcheck requests.
"""

import datetime as dt
import hashlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from gta6fx.analyze import AnalysisCity, AnalyzeConfig, analyze_game, new_run_id
from gta6fx.config.games import GAMES, GameConfig
from gta6fx.config.registry import CitiesConfig
from gta6fx.db.records import RunRecord
from gta6fx.db.repositories import Repositories
from gta6fx.publish.atomic import DEFAULT_KEEP, publish
from gta6fx.publish.bundle import GamePublication, build_game_publication, build_tree
from gta6fx.publish.revalidate import Healthcheck
from gta6fx.summarize.prompts import PROMPT_VERSION
from gta6fx_contracts import AppStatus, Summary

if TYPE_CHECKING:
    from gta6fx.config.settings import Settings
    from gta6fx.summarize.units import SummaryUnit

log = logging.getLogger(__name__)

DEFAULT_GAMES = ("GTA6", "GTAV")


@dataclass(frozen=True)
class NightlyContext:
    repos: Repositories
    now: dt.datetime
    run_id: str

    @property
    def today(self) -> dt.date:
        return self.now.date()


Step = Callable[[NightlyContext], str]
"""An ingest step; returns a one-line detail for the run log, raises to fail the run."""

Analyze = Callable[..., object]


class IngestFailedError(RuntimeError):
    pass


@dataclass(frozen=True)
class NightlyOptions:
    dry_run: bool = False
    skip_ingest: bool = False
    no_ai: bool = False
    games: tuple[str, ...] = DEFAULT_GAMES
    keep_runs: int = DEFAULT_KEEP


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


@dataclass
class NightlyDeps:
    repos: Repositories
    registry: CitiesConfig
    publish_dir: Path
    #: (game, today) -> analysis cities (stale flags included)
    select_cities: Callable[[GameConfig, dt.date], list[AnalysisCity]]
    #: (run_id, ai_enabled) -> summarizer
    make_summarizer: Callable[[str, bool], Callable[["SummaryUnit"], Summary]]
    ingest_steps: Sequence[tuple[str, Step]] = ()
    games: Mapping[str, GameConfig] = field(default_factory=lambda: dict(GAMES))
    analyze_config: AnalyzeConfig = field(default_factory=AnalyzeConfig)
    revalidate: Callable[[], bool] | None = None
    healthcheck: Healthcheck | None = None
    git_sha: str = "unknown"
    clock: Callable[[], dt.datetime] = _utcnow
    analyze: Analyze = analyze_game


@dataclass
class StepLog:
    name: str
    seconds: float
    detail: str = ""


@dataclass
class NightlyResult:
    run_id: str
    status: Literal["succeeded", "failed"]
    error: str | None = None
    steps: list[StepLog] = field(default_factory=list)
    published: Path | None = None
    statuses: dict[str, AppStatus] = field(default_factory=dict)
    revalidated: bool | None = None

    @property
    def ok(self) -> bool:
        return self.status == "succeeded"


def config_hash(config: AnalyzeConfig, games: Sequence[GameConfig]) -> str:
    blob = "|".join(
        [config.digest(), PROMPT_VERSION, *(g.model_dump_json() for g in games)]
    ).encode()
    return "sha256:" + hashlib.sha256(blob).hexdigest()[:16]


def _describe(pub: GamePublication) -> tuple[GamePublication, str]:
    return pub, f"{pub.bundle.status.value}, {len(pub.series)} series"


def run_nightly(deps: NightlyDeps, opts: NightlyOptions | None = None) -> NightlyResult:
    opts = opts or NightlyOptions()
    now = deps.clock()
    games = [deps.games[g] for g in opts.games]
    run_id = new_run_id(now, "nightly")
    chash = config_hash(deps.analyze_config, games)
    ctx = NightlyContext(deps.repos, now, run_id)
    result = NightlyResult(run_id, "failed")
    external = not opts.dry_run

    deps.repos.runs.start(RunRecord(run_id, now, "running", git_sha=deps.git_sha,
                                    config_hash=chash))  # fmt: skip
    if external and deps.healthcheck:
        deps.healthcheck.ping("start")

    def timed[T](name: str, fn: Callable[[], tuple[T, str]]) -> T:
        t0 = time.perf_counter()
        value, detail = fn()
        result.steps.append(StepLog(name, time.perf_counter() - t0, detail))
        log.info("step %s done in %.1fs: %s", name, result.steps[-1].seconds, detail)
        return value

    try:
        if not opts.skip_ingest:
            for name, step in deps.ingest_steps:
                timed(name, lambda step=step: (None, step(ctx)))  # type: ignore[misc]

        summarize = deps.make_summarizer(run_id, external and not opts.no_ai)
        pubs: list[GamePublication] = []
        for game in games:
            name = game.game.value
            cities = deps.select_cities(game, ctx.today)
            timed(
                f"analyze:{name}",
                lambda game=game, cities=cities: (  # type: ignore[misc]
                    deps.analyze(deps.repos, game, cities, today=ctx.today, run_id=run_id,
                                 config=deps.analyze_config),
                    f"{len(cities)} cities",
                ),
            )  # fmt: skip
            pub = timed(
                f"bundle:{name}",
                lambda game=game: _describe(  # type: ignore[misc]
                    build_game_publication(
                        deps.repos, run_id, game, deps.registry, today=ctx.today,
                        generated_at=now, summarize=summarize,
                    )
                ),
            )  # fmt: skip
            pubs.append(pub)
            result.statuses[name] = pub.bundle.status

        def write() -> tuple[Path, str]:
            tree = build_tree(pubs, deps.repos, run_id=run_id, generated_at=now,
                              git_sha=deps.git_sha, config_hash=chash)  # fmt: skip
            path = publish(deps.publish_dir, run_id, tree.files, keep=opts.keep_runs)
            return path, f"{len(tree.files)} files"

        result.published = timed("publish", write)
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"[:500]
        log.error("nightly run %s failed: %s", run_id, result.error)
        deps.repos.runs.finish(run_id, status="failed", finished_at=deps.clock(),
                               error=result.error)  # fmt: skip
        if external and deps.healthcheck:
            deps.healthcheck.ping("fail")
        return result

    deps.repos.runs.finish(run_id, status="succeeded", finished_at=deps.clock())
    result.status = "succeeded"
    if external and deps.revalidate is not None:
        result.revalidated = deps.revalidate()
    if external and deps.healthcheck:
        deps.healthcheck.ping("success")
    return result


# --------------------------------------------------------------------------------------
# live wiring
# --------------------------------------------------------------------------------------


def live_ingest_steps(settings: "Settings", repos: Repositories) -> list[tuple[str, Step]]:
    """Real ingest steps (network). Each opens its own polite HTTP client."""
    from gta6fx.config.registry import default_cities, default_offenses
    from gta6fx.ingest.adapters import AdapterRegistry
    from gta6fx.ingest.archive import RawArchive
    from gta6fx.ingest.city_ingest import (
        IngestOptions,
        included_cities,
        ingest_cities,
        load_packaged_verified,
    )
    from gta6fx.ingest.http import make_http_client
    from gta6fx.ingest.national import ingest_census, ingest_rtci
    from gta6fx.ingest.trends import GoogleTrendsWebClient, RequestBudget, ingest_trends

    registry, offenses = default_cities(), default_offenses()
    targets = included_cities(registry, load_packaged_verified())
    token = settings.socrata_app_token.get_secret_value() if settings.socrata_app_token else None

    def cities(ctx: NightlyContext) -> str:
        with make_http_client(settings.repo_url) as http:
            adapters = AdapterRegistry(http, socrata_app_token=token)
            summary = ingest_cities(
                targets, adapter_for=lambda c: adapters.for_kind(c.adapter),
                archive=RawArchive(settings.raw_dir), cities_repo=repos.cities,
                counts_repo=repos.daily_counts, freshness_repo=repos.freshness,
                offenses=offenses, opts=IngestOptions(today=ctx.today),
            )  # fmt: skip
        if summary.exit_code:
            failed = ", ".join(r.slug for r in summary.failed)
            raise IngestFailedError(f"more than 30% of cities failed: {failed}")
        return f"{len(summary.results) - len(summary.failed)}/{len(summary.results)} cities ok"

    def national(ctx: NightlyContext) -> str:
        with make_http_client(settings.repo_url) as http:
            rtci = ingest_rtci(http, repos, offenses, now=ctx.now)
        census = ingest_census(repos, [c for c, _ in targets], now=ctx.now)
        return f"rtci {rtci.status or 'skipped'}, census {census.status}"

    def trends(ctx: NightlyContext) -> str:
        with make_http_client(settings.repo_url, max_retries=3) as http:
            client = GoogleTrendsWebClient(http, RequestBudget())
            outs = ingest_trends(client, repos.trends, repos.freshness, list(DEFAULT_GAMES),
                                 now=ctx.now)  # fmt: skip
        return ", ".join(f"{o.game}:{o.window} {o.status}" for o in outs)

    return [("ingest_cities", cities), ("ingest_national", national), ("ingest_trends", trends)]


def live_deps(
    settings: "Settings",
    repos: Repositories,
    *,
    publish_dir: Path,
    git_sha: str,
) -> NightlyDeps:
    from gta6fx.analyze import analysis_cities
    from gta6fx.config.registry import default_cities
    from gta6fx.ingest.city_ingest import load_packaged_verified
    from gta6fx.publish.revalidate import revalidate
    from gta6fx.summarize import build_service

    registry = default_cities()
    verified = load_packaged_verified()
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None

    def select(game: GameConfig, today: dt.date) -> list[AnalysisCity]:
        return analysis_cities(game, verified, registry, repos.freshness, today=today)

    def summarizer(run_id: str, ai: bool) -> Callable[["SummaryUnit"], Summary]:
        return build_service(
            summaries=repos.ai_summaries, usage=repos.ai_usage, api_key=key,
            model=settings.openai_model, budget_usd=settings.openai_monthly_budget_usd,
            run_id=run_id, no_ai=not ai,
        ).summarize  # fmt: skip

    reval: Callable[[], bool] | None = None
    if settings.revalidate_url and settings.revalidate_secret:
        url, secret = settings.revalidate_url, settings.revalidate_secret.get_secret_value()

        def reval() -> bool:
            return revalidate(url, secret)

    return NightlyDeps(
        repos=repos, registry=registry, publish_dir=publish_dir, select_cities=select,
        make_summarizer=summarizer, ingest_steps=live_ingest_steps(settings, repos),
        revalidate=reval,
        healthcheck=Healthcheck(settings.healthcheck_url) if settings.healthcheck_url else None,
        git_sha=git_sha,
    )  # fmt: skip
