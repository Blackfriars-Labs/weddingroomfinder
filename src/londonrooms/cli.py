"""Command line interface.

Phase 0 exposes only the schema tooling. Later phases add ``fetch``,
``extract``, ``review``, ``refresh`` and ``site`` subcommands here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from londonrooms import __version__
from londonrooms.config import get_settings
from londonrooms.schema_export import export_schemas, schemas_are_current

app = typer.Typer(
    name="londonrooms",
    help="Collect, verify and publish London register office ceremony room data.",
    no_args_is_help=True,
    add_completion=False,
)
schema_app = typer.Typer(name="schema", help="JSON Schema tooling.", no_args_is_help=True)
app.add_typer(schema_app, name="schema")

console = Console()


@app.command()
def version() -> None:
    """Show the package version and the configured extraction model."""
    settings = get_settings()
    console.print(f"londonrooms {__version__}")
    console.print(f"extraction model: {settings.extraction_model}")
    console.print(f"anthropic key configured: {'yes' if settings.anthropic_api_key else 'no'}")


@schema_app.command("export")
def schema_export(
    out: Annotated[Path, typer.Option("--out", help="Directory to write schemas into.")] = Path(
        "schemas"
    ),
    check: Annotated[
        bool,
        typer.Option(
            "--check", help="Do not write; fail if the committed schemas are out of date."
        ),
    ] = False,
) -> None:
    """Write JSON Schema files for the dataset models."""
    if check:
        if schemas_are_current(out):
            console.print(f"[green]schemas in {out} are up to date[/green]")
            return
        console.print(
            f"[red]schemas in {out} are out of date[/red]; run: londonrooms schema export"
        )
        raise typer.Exit(code=1)

    for path in export_schemas(out):
        console.print(f"wrote [cyan]{path}[/cyan]")


def main() -> None:
    """Console-script entry point."""
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
