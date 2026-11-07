"""Command line interface.

Phase 0 exposes only the schema tooling. Later phases add ``fetch``,
``extract``, ``review``, ``refresh`` and ``site`` subcommands here.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from londonrooms import __version__
from londonrooms.config import get_settings
from londonrooms.extraction import extract_registry, is_pdf_snapshot
from londonrooms.registry import (
    DEFAULT_REGISTRY_PATH,
    RegistryError,
    UrlKind,
    check_registry,
    load_registry,
)
from londonrooms.schema_export import export_schemas, schemas_are_current
from londonrooms.snapshots import SnapshotStore, select_urls, snapshot_registry

app = typer.Typer(
    name="londonrooms",
    help="Collect, verify and publish London register office ceremony room data.",
    no_args_is_help=True,
    add_completion=False,
)
schema_app = typer.Typer(name="schema", help="JSON Schema tooling.", no_args_is_help=True)
registry_app = typer.Typer(
    name="registry",
    help="Authority registry: validate, inspect, check links.",
    no_args_is_help=True,
)
app.add_typer(schema_app, name="schema")
app.add_typer(registry_app, name="registry")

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


# --------------------------------------------------------------------------- #
# registry
# --------------------------------------------------------------------------- #


@registry_app.command("validate")
def registry_validate(
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to validate.")
    ] = DEFAULT_REGISTRY_PATH,
) -> None:
    """Validate the registry offline against the Authority model."""
    try:
        registry = load_registry(path)
    except RegistryError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    problems = registry.coverage_problems()
    console.print(f"loaded {len(registry.authorities)} authorities from {path}")
    if problems:
        console.print("[red]coverage problems:[/red]")
        for problem in problems:
            console.print(f"  - {problem}")
        raise typer.Exit(code=1)
    console.print(
        "[green]coverage complete: all 33 London authorities present, "
        "ids unique, all URLs https[/green]"
    )


@registry_app.command("show")
def registry_show(
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to read.")
    ] = DEFAULT_REGISTRY_PATH,
    missing_fees: Annotated[
        bool, typer.Option("--missing-fees", help="Only list authorities with no fees page found.")
    ] = False,
) -> None:
    """List the registry, optionally only authorities with no fees page."""
    registry = load_registry(path)
    authorities = registry.missing_fees_pages() if missing_fees else registry.authorities
    for authority in authorities:
        if missing_fees:
            console.print(f"[yellow]{authority.id}[/yellow] — {authority.name}")
            continue
        console.print(
            f"{authority.id:26} fees={len(authority.fees_page_urls)} "
            f"bookings={len(authority.booking_page_urls)} "
            f"registration={'yes' if authority.registration_service_url else 'no'}"
        )


@registry_app.command("check")
def registry_check(
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to check.")
    ] = DEFAULT_REGISTRY_PATH,
    kind: Annotated[
        str,
        typer.Option(
            "--kind", help="Comma-separated: registration_service, fees_page, booking_page."
        ),
    ] = "",
    show_all: Annotated[
        bool, typer.Option("--all", help="Show passing links too, not just problems.")
    ] = False,
    report: Annotated[
        Path | None, typer.Option("--report", help="Write every check to this JSON file.")
    ] = None,
) -> None:
    """Fetch every registry URL politely and report what does not work."""
    registry = load_registry(path)
    kinds = [UrlKind(part.strip()) for part in kind.split(",") if part.strip()] or None

    console.print(
        f"checking {len(registry.urls(kinds))} URLs with a "
        f"{get_settings().request_delay_seconds:g}s per-host delay..."
    )
    checks = check_registry(registry, kinds=kinds)

    failures = [
        check for check in checks if not check.passed and not check.blocked_by_bot_protection
    ]
    manual = [check for check in checks if check.needs_manual_handling]
    # A JavaScript or PDF page has no readable text, so it is not also reported
    # as "dubious" for lacking ceremony keywords.
    dubious = [
        check
        for check in checks
        if check.passed and check.relevant is False and not check.needs_manual_handling
    ]

    for check in checks:
        interesting = check.needs_manual_handling or check.relevant is False or not check.passed
        if check.passed and not show_all and not interesting:
            continue
        if check.needs_manual_handling:
            style, note = "yellow", f"needs manual handling: {check.manual_reason}"
        elif not check.passed:
            style, note = "red", check.problem or "failed"
        elif check.relevant is False:
            style, note = "yellow", "no ceremony keywords found"
        else:
            style, note = "green", check.content_type or "ok"
        console.print(f"[{style}]{check.authority_id:24} {check.kind:20} {note}[/{style}]")
        console.print(f"    {check.url}")

    console.print()
    console.print(
        f"checked {len(checks)}: {len(checks) - len(failures) - len(manual)} ok, "
        f"{len(failures)} failed, {len(manual)} need manual handling, {len(dubious)} dubious"
    )

    if report is not None:
        payload = {
            "checked_at": datetime.now(UTC).isoformat(),
            "registry": str(path),
            "totals": {
                "checked": len(checks),
                "failed": len(failures),
                "manual": len(manual),
                "dubious": len(dubious),
            },
            "checks": [asdict(check) for check in checks],
        }
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        console.print(f"wrote {report}")

    if failures:
        raise typer.Exit(code=1)


# --------------------------------------------------------------------------- #
# fetch
# --------------------------------------------------------------------------- #


@app.command("fetch")
def fetch(
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to read.")
    ] = DEFAULT_REGISTRY_PATH,
    authority: Annotated[
        list[str] | None,
        typer.Option("--authority", "-a", help="Only these authority ids (repeatable)."),
    ] = None,
    kind: Annotated[
        str,
        typer.Option(
            "--kind", help="Comma-separated: registration_service, fees_page, booking_page."
        ),
    ] = "",
    force: Annotated[
        bool, typer.Option("--force", help="Re-fetch even when today's snapshot exists.")
    ] = False,
    show_all: Annotated[
        bool, typer.Option("--all", help="Show cached snapshots too, not just problems.")
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Raw snapshot directory (default: settings.raw_dir)."),
    ] = None,
    report: Annotated[
        Path | None, typer.Option("--report", help="Write every outcome to this JSON file.")
    ] = None,
) -> None:
    """Snapshot every registry URL into data/raw/<authority>/<date>/."""
    registry = load_registry(path)
    kinds = [UrlKind(part.strip()) for part in kind.split(",") if part.strip()] or None

    authority_ids = {part.strip() for part in (authority or []) if part.strip()} or None
    unknown = sorted(authority_ids - registry.ids) if authority_ids else []
    if unknown:
        console.print(f"[red]unknown authority ids: {', '.join(unknown)}[/red]")
        raise typer.Exit(code=1)

    settings = get_settings()
    raw_dir = out or settings.raw_dir
    selected = select_urls(registry, kinds, authority_ids)
    console.print(
        f"fetching {len(selected)} URLs into {raw_dir} with a "
        f"{settings.request_delay_seconds:g}s per-host delay..."
    )
    outcomes = snapshot_registry(
        registry,
        settings=settings,
        kinds=kinds,
        authority_ids=authority_ids,
        store=SnapshotStore(raw_dir),
        force=force,
    )

    for outcome in outcomes:
        meta = outcome.meta
        if outcome.cached and not show_all:
            continue
        if outcome.cached:
            style, note = "dim", "cached"
        elif meta.needs_manual_handling:
            style, note = "yellow", f"needs manual handling: {meta.manual_reason}"
        elif not meta.ok:
            style, note = "red", meta.problem or "failed"
        else:
            style, note = "green", meta.content_type or "ok"
        console.print(f"[{style}]{meta.authority_id:24} {meta.kind.value:20} {note}[/{style}]")
        console.print(f"    {meta.url}")
        console.print(f"    -> {meta.relative_path or '(no body saved)'}")

    fetched = sum(1 for outcome in outcomes if not outcome.cached)
    cached = sum(1 for outcome in outcomes if outcome.cached)
    manual = sum(1 for outcome in outcomes if outcome.meta.needs_manual_handling)
    failures = [
        outcome.meta
        for outcome in outcomes
        if not outcome.meta.ok and not outcome.meta.needs_manual_handling
    ]

    console.print()
    console.print(
        f"checked {len(outcomes)}: {fetched} fetched, {cached} cached, "
        f"{len(failures)} failed, {manual} need manual handling"
    )

    if report is not None:
        payload = {
            "fetched_at": datetime.now(UTC).isoformat(),
            "registry": str(path),
            "raw_dir": str(raw_dir),
            "totals": {
                "checked": len(outcomes),
                "fetched": fetched,
                "cached": cached,
                "failed": len(failures),
                "manual": manual,
            },
            "snapshots": [outcome.as_dict() for outcome in outcomes],
        }
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        console.print(f"wrote {report}")

    if failures:
        raise typer.Exit(code=1)


# --------------------------------------------------------------------------- #
# extract
# --------------------------------------------------------------------------- #


@app.command("extract")
def extract(
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to read.")
    ] = DEFAULT_REGISTRY_PATH,
    authority: Annotated[
        list[str] | None,
        typer.Option("--authority", "-a", help="Only these authority ids (repeatable)."),
    ] = None,
    kind: Annotated[
        str,
        typer.Option(
            "--kind", help="Comma-separated: registration_service, fees_page, booking_page."
        ),
    ] = "",
    force: Annotated[
        bool, typer.Option("--force", help="Re-extract even when an output file exists.")
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Extraction directory (default: settings.extracted_dir)."),
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option("--limit", min=1, help="Maximum pages to send to the model in this run."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="List what would be extracted; do not call the model."),
    ] = False,
) -> None:
    """Extract rooms, fees, terms and notice wording from stored snapshots."""
    registry = load_registry(path)
    kinds = [UrlKind(part.strip()) for part in kind.split(",") if part.strip()] or None

    authority_ids = {part.strip() for part in (authority or []) if part.strip()} or None
    unknown = sorted(authority_ids - registry.ids) if authority_ids else []
    if unknown:
        console.print(f"[red]unknown authority ids: {', '.join(unknown)}[/red]")
        raise typer.Exit(code=1)

    settings = get_settings()
    out_dir = out or settings.extracted_dir

    if dry_run:
        store = SnapshotStore(settings.raw_dir)
        selected = select_urls(registry, kinds, authority_ids)
        console.print(
            f"would inspect {len(selected)} registry entries in {settings.raw_dir} "
            "(a URL listed under two kinds is extracted once):"
        )
        for authority_id, snapshot_kind, url in selected:
            meta = store.latest(authority_id, url, snapshot_kind)
            output_exists = (out_dir / f"{authority_id}.json").exists()
            if output_exists and not force:
                note = "already extracted (use --force)"
            elif meta is None:
                note = "no snapshot"
            elif meta.needs_manual_handling and not is_pdf_snapshot(meta):
                note = f"manual: {meta.manual_reason}"
            elif meta.relative_path is None:
                note = f"no body: {meta.problem or 'unknown'}"
            else:
                note = "extract"
            console.print(f"{authority_id:24} {snapshot_kind.value:20} {note}")
            console.print(f"    {url}")
        return

    if not settings.anthropic_api_key:
        console.print("[red]ANTHROPIC_API_KEY is not set[/red]; add it to .env or the environment.")
        raise typer.Exit(code=1)

    results = extract_registry(
        registry,
        settings=settings,
        kinds=kinds,
        authority_ids=authority_ids,
        out_dir=out_dir,
        force=force,
        limit=limit,
    )

    total_in = 0
    total_out = 0
    extracted = 0
    for result in results:
        if result.skipped:
            console.print(f"[dim]{result.authority_id:24} already extracted[/dim]")
            continue
        extracted += 1
        total_in += result.usage.input_tokens
        total_out += result.usage.output_tokens
        console.print(
            f"[green]{result.authority_id:24}[/green] "
            f"{len(result.rooms)} rooms, {len(result.fees)} fees, "
            f"{len(result.booking_terms)} terms, {len(result.notice_guidance)} notices "
            f"({result.pages_extracted} pages)"
        )
        for warning in result.warnings[:8]:
            console.print(f"    [yellow]{warning}[/yellow]")
        if len(result.warnings) > 8:
            console.print(f"    [yellow]... {len(result.warnings) - 8} more warning(s)[/yellow]")

    console.print()
    console.print(
        f"extracted {extracted} authorities into {out_dir}; "
        f"tokens: {total_in:,} in, {total_out:,} out"
    )


def main() -> None:
    """Console-script entry point."""
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
