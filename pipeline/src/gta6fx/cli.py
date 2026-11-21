"""`gta6fx` command-line interface.

Further sub-commands (ingest, analyze, run, cities) are added by later
build steps; see PROMPTS.md.
"""

from pathlib import Path
from typing import Annotated

import typer

from gta6fx import __version__
from gta6fx.contracts_export import ExportError, export_all, find_repo_root

app = typer.Typer(
    name="gta6fx",
    help="GTA 6 Effect Tracker pipeline: ingest, model, summarize, publish.",
    no_args_is_help=True,
    add_completion=False,
)

contracts_app = typer.Typer(help="Data contract tooling.", no_args_is_help=True)
app.add_typer(contracts_app, name="contracts")

db_app = typer.Typer(help="Database migrations (Alembic).", no_args_is_help=True)
app.add_typer(db_app, name="db")

cities_app = typer.Typer(help="City registry tooling.", no_args_is_help=True)
app.add_typer(cities_app, name="cities")


@cities_app.command("verify")
def cities_verify(
    as_of: Annotated[
        str | None, typer.Option("--as-of", help="Check date (YYYY-MM-DD); default today (UTC).")
    ] = None,
    city: Annotated[
        list[str] | None, typer.Option("--city", help="Only check these slugs (repeatable).")
    ] = None,
    write: Annotated[
        bool | None,
        typer.Option(
            "--write/--no-write",
            help="Write cities.verified.yaml and the report (default: only for a full run).",
        ),
    ] = None,
    root: Annotated[
        Path | None, typer.Option("--root", help="Repository root (default: auto-detect).")
    ] = None,
) -> None:
    """Apply the PRD §4.3 inclusion rules to every candidate city (live, once)."""
    import datetime as dt

    from gta6fx.cities_verify import (
        REPORT_FILE,
        TARGET_MIN,
        VERIFIED_FILE,
        CityResult,
        VerifyRules,
        build_verified,
        dump_verified,
        render_report,
        verify_all,
    )
    from gta6fx.config.registry import load_cities
    from gta6fx.config.settings import Settings
    from gta6fx.ingest.adapters import AdapterRegistry
    from gta6fx.ingest.http import make_http_client

    day = dt.date.fromisoformat(as_of) if as_of else dt.datetime.now(dt.UTC).date()
    settings = Settings()
    token = settings.socrata_app_token.get_secret_value() if settings.socrata_app_token else None
    rules = VerifyRules()

    def show(r: CityResult) -> None:
        mark = "INCLUDED" if r.included else "excluded"
        typer.echo(f"{mark:9} {r.slug:22} {'; '.join(r.reasons) if not r.included else r.latest}")

    with make_http_client(settings.repo_url) as http:
        registry = AdapterRegistry(http, socrata_app_token=token)
        results = verify_all(
            load_cities(),
            lambda c: registry.for_kind(c.adapter),
            day,
            rules,
            only=city,
            on_result=show,
        )
    verified = build_verified(results, day, rules)
    n = len(verified.included)
    typer.echo(f"\n{n} included, {len(verified.excluded)} excluded (target >= {TARGET_MIN}).")

    if write if write is not None else not city:
        try:
            repo = find_repo_root(root)
        except ExportError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(2) from exc
        (repo / VERIFIED_FILE).write_text(dump_verified(verified), encoding="utf-8")
        report = repo / REPORT_FILE
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(render_report(results, verified), encoding="utf-8")
        typer.echo(f"wrote {VERIFIED_FILE} and {REPORT_FILE}")


DatabaseUrlOption = Annotated[
    str | None,
    typer.Option(
        "--database-url",
        envvar="DATABASE_URL",
        show_envvar=True,
        show_default=False,
        help="Postgres DSN (defaults to DATABASE_URL, then the local docker compose DB).",
    ),
]


def _db_url(override: str | None) -> str:
    from gta6fx.config.settings import Settings, normalize_database_url

    return normalize_database_url(override) if override else Settings().database_url


def _db_fail(exc: Exception) -> typer.Exit:
    # Never echo the DSN: it may contain a password.
    typer.echo(f"error: database operation failed ({type(exc).__name__})", err=True)
    return typer.Exit(1)


@db_app.command("upgrade")
def db_upgrade(
    revision: Annotated[str, typer.Argument(help="Target revision.")] = "head",
    database_url: DatabaseUrlOption = None,
) -> None:
    """Apply migrations up to REVISION (default: head)."""
    from gta6fx.db import migrate

    try:
        migrate.upgrade(_db_url(database_url), revision)
        current = migrate.current_revision(_db_url(database_url))
    except Exception as exc:
        raise _db_fail(exc) from exc
    typer.echo(f"database at revision {current}")


@db_app.command("downgrade")
def db_downgrade(
    revision: Annotated[str, typer.Argument(help="Target revision, e.g. -1 or base.")],
    database_url: DatabaseUrlOption = None,
) -> None:
    """Revert migrations down to REVISION."""
    from gta6fx.db import migrate

    try:
        migrate.downgrade(_db_url(database_url), revision)
        current = migrate.current_revision(_db_url(database_url))
    except Exception as exc:
        raise _db_fail(exc) from exc
    typer.echo(f"database at revision {current or 'base'}")


@db_app.command("current")
def db_current(database_url: DatabaseUrlOption = None) -> None:
    """Show the database's current revision and the latest available one."""
    from gta6fx.db import migrate

    try:
        current = migrate.current_revision(_db_url(database_url))
    except Exception as exc:
        raise _db_fail(exc) from exc
    head = migrate.head_revision()
    state = "up to date" if current == head else "behind head"
    typer.echo(f"current: {current or 'base'}  head: {head}  ({state})")


ingest_app = typer.Typer(help="Data ingestion.", no_args_is_help=True)
app.add_typer(ingest_app, name="ingest")


@ingest_app.command("cities")
def ingest_cities_cmd(
    city: Annotated[
        list[str] | None, typer.Option("--city", help="Only ingest these slugs (repeatable).")
    ] = None,
    since: Annotated[
        str | None,
        typer.Option("--since", help="Start date YYYY-MM-DD (rounded down to a month start)."),
    ] = None,
    backfill: Annotated[
        bool,
        typer.Option(
            "--backfill",
            help="Pull full history (2011-01-01 for GTA V-eligible cities); resumable.",
        ),
    ] = False,
    until: Annotated[
        str | None,
        typer.Option(
            "--until",
            help="End date YYYY-MM-DD for a bounded historical pull (e.g. the GTA V window); "
            "skips the freshness record.",
        ),
    ] = None,
    today: Annotated[
        str | None, typer.Option("--today", help="Treat this date as today (default: UTC today).")
    ] = None,
    raw_dir: Annotated[
        Path | None, typer.Option("--raw-dir", help="Raw Parquet archive root (default RAW_DIR).")
    ] = None,
    database_url: DatabaseUrlOption = None,
) -> None:
    """Pull incidents (LIVE), archive raw Parquet, and upsert daily counts (PRD §4.4)."""
    import datetime as dt

    from gta6fx.config.registry import default_cities, default_offenses
    from gta6fx.config.settings import Settings
    from gta6fx.db.postgres import make_engine, postgres_repos
    from gta6fx.ingest.adapters import AdapterRegistry
    from gta6fx.ingest.archive import RawArchive
    from gta6fx.ingest.city_ingest import (
        CityIngestResult,
        IngestOptions,
        included_cities,
        ingest_cities,
        load_packaged_verified,
    )
    from gta6fx.ingest.http import make_http_client

    settings = Settings()
    try:
        targets = included_cities(default_cities(), load_packaged_verified(), city)
    except KeyError as exc:
        typer.echo(f"error: {exc.args[0]}", err=True)
        raise typer.Exit(2) from exc
    opts = IngestOptions(
        today=dt.date.fromisoformat(today) if today else dt.datetime.now(dt.UTC).date(),
        mode="backfill" if backfill else "incremental",
        since=dt.date.fromisoformat(since) if since else None,
        until=dt.date.fromisoformat(until) if until else None,
    )
    token = settings.socrata_app_token.get_secret_value() if settings.socrata_app_token else None

    def show(r: CityIngestResult) -> None:
        if not r.ok:
            typer.echo(f"FAILED  {r.slug:22} {r.error}")
            return
        typer.echo(
            f"{r.status:7} {r.slug:22} {r.start}..{r.end} months={r.months_fetched}"
            f"+{r.months_skipped} skipped rows={r.rows} unmapped={r.unmapped} "
            f"dupes={r.duplicates} latest={r.last_occurrence}"
        )

    try:
        engine = make_engine(_db_url(database_url))
        repos = postgres_repos(engine)
    except Exception as exc:
        raise _db_fail(exc) from exc
    try:
        with make_http_client(settings.repo_url) as http:
            registry = AdapterRegistry(http, socrata_app_token=token)
            summary = ingest_cities(
                targets,
                adapter_for=lambda c: registry.for_kind(c.adapter),
                archive=RawArchive(raw_dir or settings.raw_dir),
                cities_repo=repos.cities,
                counts_repo=repos.daily_counts,
                freshness_repo=repos.freshness,
                offenses=default_offenses(),
                opts=opts,
                on_result=show,
            )
    finally:
        engine.dispose()
    n_fail = len(summary.failed)
    typer.echo(f"\n{len(summary.results) - n_fail} ok, {n_fail} failed.")
    if summary.exit_code:
        typer.echo("error: more than 30% of cities failed", err=True)
    raise typer.Exit(summary.exit_code)


@ingest_app.command("national")
def ingest_national_cmd(
    force: Annotated[
        bool, typer.Option("--force", help="Fetch RTCI even if already fetched this month.")
    ] = False,
    fbi: Annotated[
        bool, typer.Option("--fbi", help="Also fetch FBI CDE counts and write the sanity report.")
    ] = False,
    fbi_from: Annotated[int, typer.Option("--fbi-from", help="First FBI year.")] = 2021,
    fbi_to: Annotated[
        int | None, typer.Option("--fbi-to", help="Last FBI year (default: last year).")
    ] = None,
    city: Annotated[
        list[str] | None, typer.Option("--city", help="FBI: only these slugs (repeatable).")
    ] = None,
    root: Annotated[
        Path | None, typer.Option("--root", help="Repository root (default: auto-detect).")
    ] = None,
    database_url: DatabaseUrlOption = None,
) -> None:
    """LIVE: RTCI national monthly (monthly cadence) + Census population; FBI with --fbi."""
    import datetime as dt

    from gta6fx.config.registry import default_cities, default_offenses
    from gta6fx.config.settings import Settings
    from gta6fx.db.postgres import make_engine, postgres_repos
    from gta6fx.ingest.city_ingest import included_cities, load_packaged_verified
    from gta6fx.ingest.fbi import FbiClient
    from gta6fx.ingest.http import make_http_client
    from gta6fx.ingest.national import (
        SourceOutcome,
        ingest_census,
        ingest_fbi,
        ingest_rtci,
    )
    from gta6fx.transform.sanity import REPORT_FILE, render_report

    settings = Settings()
    now = dt.datetime.now(dt.UTC)
    offenses = default_offenses()
    cities = default_cities()
    try:
        targets = [c for c, _ in included_cities(cities, load_packaged_verified(), city)]
    except KeyError as exc:
        typer.echo(f"error: {exc.args[0]}", err=True)
        raise typer.Exit(2) from exc
    if fbi and settings.fbi_api_key is None:
        typer.echo("error: --fbi needs FBI_API_KEY (free key from api.data.gov)", err=True)
        raise typer.Exit(2)

    def show(o: SourceOutcome) -> None:
        state = o.status or "skipped"
        typer.echo(f"{state:7} {o.source:28} {o.error or o.detail}")

    try:
        engine = make_engine(_db_url(database_url))
        repos = postgres_repos(engine)
    except Exception as exc:
        raise _db_fail(exc) from exc
    failed = 0
    try:
        with make_http_client(settings.repo_url) as http:
            for outcome in (
                ingest_rtci(http, repos, offenses, now=now, force=force),
                ingest_census(repos, targets, now=now),
            ):
                show(outcome)
                failed += outcome.status == "error"
            if fbi:
                assert settings.fbi_api_key is not None
                client = FbiClient(http, settings.fbi_api_key.get_secret_value())
                res = ingest_fbi(
                    client,
                    repos,
                    targets,
                    offenses,
                    first_year=fbi_from,
                    last_year=fbi_to or now.year - 1,
                    now=now,
                    on_city=show,
                )
                failed += sum(o.status == "error" for o in res.outcomes)
                warns = sum(r.warn for r in res.sanity)
                typer.echo(
                    f"FBI: {res.requests} requests, {len(res.sanity)} comparisons, "
                    f"{warns} outside 0.7-1.3"
                )
                if not city:
                    try:
                        repo_root = find_repo_root(root)
                    except ExportError as exc:
                        typer.echo(f"error: {exc}", err=True)
                        raise typer.Exit(2) from exc
                    report = repo_root / REPORT_FILE
                    report.parent.mkdir(parents=True, exist_ok=True)
                    report.write_text(
                        render_report(res.sanity, res.statuses, as_of=now.date()), encoding="utf-8"
                    )
                    typer.echo(f"wrote {REPORT_FILE}")
    finally:
        engine.dispose()
    raise typer.Exit(1 if failed else 0)


@ingest_app.command("census")
def ingest_census_cmd(
    refresh: Annotated[
        bool,
        typer.Option(
            "--refresh", help="LIVE: download Census PEP and rewrite config/population.csv."
        ),
    ] = False,
    root: Annotated[
        Path | None, typer.Option("--root", help="Repository root (default: auto-detect).")
    ] = None,
) -> None:
    """Show (or with --refresh, rebuild) the committed Census population file."""
    from gta6fx.config.registry import default_cities
    from gta6fx.config.settings import Settings
    from gta6fx.ingest.census import (
        PEP_URL,
        POPULATION_FILE,
        build_population_rows,
        dump_population_csv,
        load_population,
        parse_pep,
    )
    from gta6fx.ingest.http import make_http_client

    if refresh:
        with make_http_client(Settings().repo_url) as http:
            raw = http.get(PEP_URL).content.decode("latin-1")
        rows = build_population_rows(parse_pep(raw), default_cities().cities)
        try:
            repo_root = find_repo_root(root)
        except ExportError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(2) from exc
        (repo_root / POPULATION_FILE).write_text(dump_population_csv(rows), encoding="utf-8")
        typer.echo(f"wrote {POPULATION_FILE} ({len(rows)} rows, vintage {rows[0].year})")
        return
    for r in load_population():
        typer.echo(f"{r.kind:5} {r.key:22} {r.year} {r.population:>11,}  {r.name}")


@ingest_app.command("trends")
def ingest_trends_cmd(
    game: Annotated[
        list[str] | None,
        typer.Option("--game", help="GTA6 and/or GTAV (repeatable; default both)."),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Ignore the 6-day cache.")] = False,
    from_csv: Annotated[
        Path | None,
        typer.Option(
            "--from-csv",
            help="Import a Trends website CSV instead (needs one --game and --window).",
        ),
    ] = None,
    window: Annotated[
        str | None, typer.Option("--window", help="pre or post (with --from-csv).")
    ] = None,
    max_requests: Annotated[
        int, typer.Option("--max-requests", help="Request budget for this run.")
    ] = 10,
    database_url: DatabaseUrlOption = None,
) -> None:
    """LIVE: Google Trends interest by state for the pre/post windows (PRD §4.5)."""
    import datetime as dt

    from gta6fx.config.settings import Settings
    from gta6fx.db.postgres import make_engine, postgres_repos
    from gta6fx.ingest.http import make_http_client
    from gta6fx.ingest.trends import (
        GAMES,
        GoogleTrendsWebClient,
        RequestBudget,
        TrendsError,
        WindowOutcome,
        exposure_z,
        import_csv,
        ingest_trends,
        missing_states,
        stored_values,
        top_states,
    )

    games = [g.upper() for g in (game or ["GTA6", "GTAV"])]
    unknown = [g for g in games if g not in GAMES]
    if unknown:
        typer.echo(f"error: unknown game(s) {', '.join(unknown)} (use GTA6 or GTAV)", err=True)
        raise typer.Exit(2)
    if from_csv is not None and (len(games) != 1 or window not in ("pre", "post")):
        typer.echo("error: --from-csv needs exactly one --game and --window pre|post", err=True)
        raise typer.Exit(2)

    def show(o: WindowOutcome) -> None:
        typer.echo(f"{o.status:7} {o.game} {o.window:4} {o.detail}")
        if o.values:
            top = ", ".join(f"{s} {v}" for s, v in top_states(o.values))
            typer.echo(f"        top: {top}; no data: {', '.join(missing_states(o.values)) or '-'}")

    now = dt.datetime.now(dt.UTC)
    try:
        engine = make_engine(_db_url(database_url))
        repos = postgres_repos(engine)
    except Exception as exc:
        raise _db_fail(exc) from exc
    failed = 0
    try:
        if from_csv is not None:
            try:
                outcome = import_csv(
                    from_csv.read_text(encoding="utf-8-sig"),
                    game=games[0],
                    window=window,  # type: ignore[arg-type]
                    repo=repos.trends,
                    freshness=repos.freshness,
                    now=now,
                )
            except (OSError, TrendsError) as exc:
                typer.echo(f"error: {exc}", err=True)
                raise typer.Exit(1) from exc
            show(outcome)
        else:
            settings = Settings()
            with make_http_client(settings.repo_url, max_retries=3) as http:
                client = GoogleTrendsWebClient(http, RequestBudget(max_requests))
                outcomes = ingest_trends(
                    client,
                    repos.trends,
                    repos.freshness,
                    games,
                    now=now,
                    force=force,
                    on_window=show,
                )
            failed = sum(o.status == "error" for o in outcomes)
            typer.echo(f"{client.budget.used}/{max_requests} requests used")
        for g in games:
            z = exposure_z(stored_values(repos.trends, g, "post"))
            have = sorted((v, s) for s, v in z.items() if v is not None)
            if have:
                typer.echo(
                    f"{g} post exposure z: min {have[0][1]} {have[0][0]:+.2f}, "
                    f"max {have[-1][1]} {have[-1][0]:+.2f} ({len(have)} states)"
                )
    finally:
        engine.dispose()
    raise typer.Exit(1 if failed else 0)


@app.command("analyze")
def analyze_cmd(
    game: Annotated[str, typer.Option("--game", help="GTA6 or GTAV.")] = "GTA6",
    city: Annotated[
        list[str] | None, typer.Option("--city", help="Only these slugs (repeatable).")
    ] = None,
    offense: Annotated[
        list[str] | None, typer.Option("--offense", help="Only these offense groups (repeatable).")
    ] = None,
    today: Annotated[
        str | None, typer.Option("--today", help="Treat this date as today (default: UTC today).")
    ] = None,
    n_random: Annotated[
        int, typer.Option("--placebo-random", help="Random placebo dates per game.")
    ] = 20,
    n_jobs: Annotated[int, typer.Option("--jobs", help="Parallel workers (-1 = all cores).")] = -1,
    report: Annotated[
        Path | None,
        typer.Option("--report", help="Also write a neutral Markdown findings report here."),
    ] = None,
    database_url: DatabaseUrlOption = None,
) -> None:
    """Run Models A, B, C, placebos, pooling, and verdicts for one game; save to model_results."""
    import datetime as dt

    from gta6fx.analyze import (
        ALL_OFFENSES,
        AnalyzeConfig,
        analysis_cities,
        analyze_game,
        new_run_id,
    )
    from gta6fx.config.games import game_config
    from gta6fx.config.registry import default_cities
    from gta6fx.db.postgres import make_engine, postgres_repos
    from gta6fx.db.records import RunRecord
    from gta6fx.ingest.city_ingest import load_packaged_verified
    from gta6fx.publish_text import findings_markdown, fmt_effect

    try:
        cfg = game_config(game)
    except KeyError as exc:
        typer.echo(f"error: {exc.args[0]}", err=True)
        raise typer.Exit(2) from exc
    offenses = tuple(offense) if offense else ALL_OFFENSES
    unknown = [o for o in offenses if o not in ALL_OFFENSES]
    if unknown:
        typer.echo(f"error: unknown offense group(s): {', '.join(unknown)}", err=True)
        raise typer.Exit(2)
    now = dt.datetime.now(dt.UTC)
    day = dt.date.fromisoformat(today) if today else now.date()
    config = AnalyzeConfig(offenses=offenses, placebo_n_random=n_random, n_jobs=n_jobs)

    try:
        engine = make_engine(_db_url(database_url))
        repos = postgres_repos(engine)
    except Exception as exc:
        raise _db_fail(exc) from exc
    run_id = new_run_id(now, cfg.game.value)
    try:
        try:
            cities = analysis_cities(
                cfg, load_packaged_verified(), default_cities(), repos.freshness,
                today=day, only=city,
            )  # fmt: skip
        except KeyError as exc:
            typer.echo(f"error: {exc.args[0]}", err=True)
            raise typer.Exit(2) from exc
        repos.runs.start(RunRecord(run_id, now, "running", config_hash=config.digest()))
        typer.echo(
            f"run {run_id}: {cfg.game.value}, {len(cities)} cities, {len(offenses)} offenses"
        )
        try:
            result = analyze_game(repos, cfg, cities, today=day, run_id=run_id, config=config)
        except Exception as exc:
            repos.runs.finish(
                run_id, status="failed", finished_at=dt.datetime.now(dt.UTC),
                error=f"{type(exc).__name__}: {exc}"[:500],
            )  # fmt: skip
            raise
        repos.runs.finish(run_id, status="succeeded", finished_at=dt.datetime.now(dt.UTC))
    finally:
        engine.dispose()

    typer.echo(
        f"status {result.status.value}, day {result.days_post_launch}, "
        f"data through {result.data_through}"
    )
    for o in offenses:
        if o in result.national:
            typer.echo(f"  national {o:22} {fmt_effect(result.national[o])}")
    for c in cities:
        e = result.effects.get((c.slug, "all_total"))
        if e is not None:
            typer.echo(f"  {c.slug:31} {fmt_effect(e)}")
    typer.echo(f"saved {len(result.records)} result records")
    if report is not None:
        registry = default_cities()
        names = [(c.slug, registry.get(c.slug).name, c.state) for c in cities]
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(
            findings_markdown(
                title=f"{cfg.game.value} launch: findings",
                launch=cfg.launch_date.isoformat(),
                data_through=result.data_through.isoformat(),
                window_days=result.days_post_launch,
                cities=names,
                national=result.national,
                city_effects=result.effects,
                did=result.did,
                placebo_fpr=result.placebo.fpr_model_a if result.placebo else None,
                n_placebos=result.placebo.n_placebos if result.placebo else 0,
                generated=f"{day.isoformat()} (run {run_id})",
            ),
            encoding="utf-8",
        )
        typer.echo(f"wrote {report}")


@app.command("summarize")
def summarize_cmd(
    game: Annotated[str, typer.Option("--game", help="GTA6 or GTAV.")] = "GTAV",
    run_id: Annotated[
        str | None,
        typer.Option("--run-id", help="Analysis run to summarize (default: latest succeeded)."),
    ] = None,
    no_ai: Annotated[
        bool, typer.Option("--no-ai", help="Force deterministic templates (no OpenAI calls).")
    ] = False,
    database_url: DatabaseUrlOption = None,
) -> None:
    """Summaries for one run's results: AI (cached, validated, budget-capped) or templates."""
    from gta6fx.config.registry import default_cities
    from gta6fx.config.settings import Settings
    from gta6fx.db.postgres import make_engine, postgres_repos
    from gta6fx.summarize import build_service, units_from_results
    from gta6fx_contracts import Game

    try:
        g = Game(game.upper())
    except ValueError as exc:
        typer.echo(f"error: unknown game {game!r} (GTA6 or GTAV)", err=True)
        raise typer.Exit(2) from exc
    settings = Settings()
    try:
        engine = make_engine(_db_url(database_url))
        repos = postgres_repos(engine)
    except Exception as exc:
        raise _db_fail(exc) from exc
    try:
        try:
            if run_id is None:
                latest = repos.runs.latest("succeeded")
                run_id = latest.run_id if latest else None
            records = repos.results.list(run_id, g.value) if run_id else []
        except Exception as exc:
            raise _db_fail(exc) from exc
        if not records:
            typer.echo(f"error: no {g.value} results for run {run_id}; pass --run-id", err=True)
            raise typer.Exit(1)
        names = {c.slug: c.name for c in default_cities().cities}
        units = units_from_results(records, g, names)
        key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        service = build_service(
            summaries=repos.ai_summaries, usage=repos.ai_usage, api_key=key,
            model=settings.openai_model, budget_usd=settings.openai_monthly_budget_usd,
            run_id=run_id, no_ai=no_ai,
        )  # fmt: skip
        typer.echo(f"run {run_id}: {len(units)} {g.value} summaries")
        for u in units:
            s = service.summarize(u)
            typer.echo(f"[{s.source.value}] {u.kind} {u.area}: {s.text}")
    finally:
        engine.dispose()
    outcomes = ", ".join(f"{k} {v}" for k, v in sorted(service.stats.items()))
    typer.echo(f"outcomes: {outcomes}; cost this run ${service.spent_usd:.6f}")


run_app = typer.Typer(help="Scheduled runs.", no_args_is_help=True)
app.add_typer(run_app, name="run")

#: Local default when PUBLISH_DIR is unset (gitignored).
LOCAL_PUBLISH_DIR = Path("publish")


@run_app.command("nightly")
def run_nightly_cmd(
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run", help="Write the tree locally; no OpenAI, revalidate, or healthcheck."
        ),
    ] = False,
    skip_ingest: Annotated[
        bool, typer.Option("--skip-ingest", help="Use the data already in the database.")
    ] = False,
    no_ai: Annotated[bool, typer.Option("--no-ai", help="Template summaries only.")] = False,
    game: Annotated[
        list[str] | None, typer.Option("--game", help="Only these games (repeatable).")
    ] = None,
    publish_dir: Annotated[
        Path | None,
        typer.Option("--publish-dir", help="Overrides PUBLISH_DIR (default ./publish)."),
    ] = None,
    today: Annotated[
        str | None,
        typer.Option("--today", help="Treat this date as today, 09:00 UTC (backfills, demos)."),
    ] = None,
    database_url: DatabaseUrlOption = None,
) -> None:
    """Nightly run: ingest -> models -> summaries -> atomic publish -> revalidate (PRD §8)."""
    import datetime as dt
    import os

    from gta6fx.config.games import GAMES
    from gta6fx.config.settings import Settings
    from gta6fx.db.postgres import make_engine, postgres_repos
    from gta6fx.orchestrate import NightlyOptions, live_deps, run_nightly

    games = tuple(g.upper() for g in (game or ["GTA6", "GTAV"]))
    unknown = [g for g in games if g not in GAMES]
    if unknown:
        typer.echo(f"error: unknown game(s) {', '.join(unknown)} (use GTA6 or GTAV)", err=True)
        raise typer.Exit(2)
    settings = Settings()
    out_dir = publish_dir or settings.publish_dir or LOCAL_PUBLISH_DIR
    try:
        engine = make_engine(_db_url(database_url))
        repos = postgres_repos(engine)
    except Exception as exc:
        raise _db_fail(exc) from exc
    try:
        deps = live_deps(
            settings, repos, publish_dir=out_dir, git_sha=os.environ.get("GIT_SHA", "unknown")
        )
        if today:
            fixed = dt.datetime.combine(dt.date.fromisoformat(today), dt.time(9), dt.UTC)
            deps.clock = lambda: fixed
        opts = NightlyOptions(dry_run=dry_run, skip_ingest=skip_ingest, no_ai=no_ai, games=games)
        try:
            result = run_nightly(deps, opts)
        except Exception as exc:  # the run row itself could not be written
            raise _db_fail(exc) from exc
    finally:
        engine.dispose()
    for step in result.steps:
        typer.echo(f"  {step.name:20} {step.seconds:7.1f}s  {step.detail}")
    if not result.ok:
        typer.echo(f"run {result.run_id} FAILED: {result.error}", err=True)
        typer.echo("latest still points at the previous good run", err=True)
        raise typer.Exit(1)
    statuses = ", ".join(f"{g} {s.value}" for g, s in result.statuses.items())
    typer.echo(f"run {result.run_id} succeeded ({statuses}); published {result.published}")
    if result.revalidated is False:
        typer.echo("warning: revalidate webhook failed (site will refresh on its ISR timer)")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"gta6fx {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """GTA 6 Effect Tracker pipeline."""


@app.command()
def info() -> None:
    """Print basic pipeline information."""
    typer.echo(f"gta6fx {__version__}: GTA 6 Effect Tracker pipeline")


@contracts_app.command("export")
def contracts_export(
    check: Annotated[
        bool, typer.Option("--check", help="Exit non-zero if generated files are out of date.")
    ] = False,
    web: Annotated[
        bool, typer.Option("--web/--no-web", help="Also generate TypeScript types and Zod.")
    ] = True,
    root: Annotated[
        Path | None, typer.Option("--root", help="Repository root (default: auto-detect).")
    ] = None,
) -> None:
    """Write JSON Schema to contracts/schema and TS/Zod to apps/web/lib/generated."""
    try:
        repo = find_repo_root(root)
        result = export_all(repo, check=check, web=web)
    except ExportError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc

    if check:
        if result.changed:
            typer.echo("Generated contract files are out of date:", err=True)
            for path in result.changed:
                typer.echo(f"  {path}", err=True)
            typer.echo("Run `uv run gta6fx contracts export` and commit the result.", err=True)
            raise typer.Exit(1)
        typer.echo("Contract files are up to date.")
        return

    if result.changed:
        for path in result.changed:
            typer.echo(f"wrote {path}")
    else:
        typer.echo("Contract files already up to date.")


if __name__ == "__main__":  # pragma: no cover
    app()
