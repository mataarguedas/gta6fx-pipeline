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
