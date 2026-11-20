"""`gta6fx` command-line interface.

Sub-commands (ingest, analyze, run, contracts, db, cities) are added by later
build steps; see PROMPTS.md.
"""

from typing import Annotated

import typer

from gta6fx import __version__

app = typer.Typer(
    name="gta6fx",
    help="GTA 6 Effect Tracker pipeline: ingest, model, summarize, publish.",
    no_args_is_help=True,
    add_completion=False,
)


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


if __name__ == "__main__":  # pragma: no cover
    app()
