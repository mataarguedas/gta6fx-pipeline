"""`gta6fx` command-line interface.

Further sub-commands (ingest, analyze, run, db, cities) are added by later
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
