"""Command line interface.

Phase 0 exposes only the schema tooling. Later phases add ``fetch``,
``extract``, ``review``, ``refresh`` and ``site`` subcommands here.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, cast

import typer
from rich.console import Console

from londonrooms import __version__
from londonrooms.config import get_settings
from londonrooms.extraction import (
    AnthropicPageExtractor,
    PageExtractor,
    extract_registry,
    is_pdf_snapshot,
)
from londonrooms.inbox import InboxPageExtractor, pending_requests, prepare_registry
from londonrooms.refresh import refresh_registry
from londonrooms.registry import (
    DEFAULT_REGISTRY_PATH,
    RegistryError,
    UrlKind,
    check_registry,
    load_registry,
)
from londonrooms.review import (
    RECORD_KINDS,
    RecordKind,
    ReviewError,
    approve_all_pending,
    approve_records,
    describe,
    list_pending,
    reject_record,
    summarize,
)
from londonrooms.schema_export import export_schemas, schemas_are_current
from londonrooms.site import SiteError, build_site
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
review_app = typer.Typer(
    name="review",
    help="Phase 4: approve or reject unverified extraction output.",
    no_args_is_help=True,
)
site_app = typer.Typer(
    name="site",
    help="Phase 5: build the static site from verified records.",
    no_args_is_help=True,
)
app.add_typer(schema_app, name="schema")
app.add_typer(registry_app, name="registry")
app.add_typer(review_app, name="review")
app.add_typer(site_app, name="site")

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
    inbox_path: Annotated[
        Path | None,
        typer.Option(
            "--inbox-path", help="Extract inbox directory (default: settings.extract_inbox_dir)."
        ),
    ] = None,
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

    if settings.anthropic_api_key:
        page_extractor: PageExtractor = AnthropicPageExtractor(settings)
    else:
        inbox_dir = inbox_path or settings.extract_inbox_dir
        console.print(
            "[dim]no ANTHROPIC_API_KEY configured; reading answers from "
            f"{inbox_dir} instead (see `londonrooms extract-prepare`)[/dim]"
        )
        page_extractor = InboxPageExtractor(inbox_dir)

    results = extract_registry(
        registry,
        settings=settings,
        extractor=page_extractor,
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


@app.command("extract-prepare")
def extract_prepare(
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
    limit: Annotated[
        int | None, typer.Option("--limit", min=1, help="Maximum new requests to write.")
    ] = None,
    inbox_path: Annotated[
        Path | None,
        typer.Option(
            "--inbox-path", help="Extract inbox directory (default: settings.extract_inbox_dir)."
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Rewrite the request file even if a response already exists "
            "(the existing response is never touched).",
        ),
    ] = False,
) -> None:
    """Write extract-inbox request files for Claude Code to answer (no API key needed)."""
    registry = load_registry(path)
    kinds = [UrlKind(part.strip()) for part in kind.split(",") if part.strip()] or None

    authority_ids = {part.strip() for part in (authority or []) if part.strip()} or None
    unknown = sorted(authority_ids - registry.ids) if authority_ids else []
    if unknown:
        console.print(f"[red]unknown authority ids: {', '.join(unknown)}[/red]")
        raise typer.Exit(code=1)

    settings = get_settings()
    inbox_dir = inbox_path or settings.extract_inbox_dir

    outcomes = prepare_registry(
        registry,
        settings=settings,
        kinds=kinds,
        authority_ids=authority_ids,
        inbox_dir=inbox_dir,
        limit=limit,
        force=force,
    )

    styles = {
        "queued": "green",
        "already_answered": "dim",
        "no_snapshot": "yellow",
        "manual_handling": "yellow",
        "unreadable": "red",
    }
    for outcome in outcomes:
        if outcome.status == "already_answered":
            continue
        style = styles[outcome.status]
        note = outcome.status if outcome.detail is None else f"{outcome.status}: {outcome.detail}"
        console.print(
            f"[{style}]{outcome.authority_id:24} {outcome.kind.value:20} {note}[/{style}]"
        )
        console.print(f"    {outcome.url}")
        if outcome.request_path is not None:
            console.print(f"    -> {outcome.request_path}")

    queued = sum(1 for outcome in outcomes if outcome.status == "queued")
    already = sum(1 for outcome in outcomes if outcome.status == "already_answered")
    console.print()
    console.print(
        f"queued {queued} new request(s) in {inbox_dir} "
        f"({already} already answered, {len(outcomes)} pages selected total)"
    )
    console.print(
        "answer each *.request.json with Claude Code, writing the matching "
        "*.response.json, then run `londonrooms extract`"
    )


@app.command("extract-inbox")
def extract_inbox(
    inbox_path: Annotated[
        Path | None,
        typer.Option(
            "--inbox-path", help="Extract inbox directory (default: settings.extract_inbox_dir)."
        ),
    ] = None,
) -> None:
    """List extract-inbox requests still awaiting a response."""
    settings = get_settings()
    inbox_dir = inbox_path or settings.extract_inbox_dir

    if not inbox_dir.is_dir():
        console.print(f"[yellow]no extract inbox found at {inbox_dir}[/yellow]")
        return

    pending = pending_requests(inbox_dir)
    if not pending:
        console.print(f"[green]nothing pending in {inbox_dir}[/green]")
        return

    for path in pending:
        console.print(str(path))
    console.print()
    console.print(f"{len(pending)} request(s) awaiting a response in {inbox_dir}")


# --------------------------------------------------------------------------- #
# review
# --------------------------------------------------------------------------- #


@review_app.command("status")
def review_status(
    authority: Annotated[
        list[str] | None,
        typer.Option("--authority", "-a", help="Only these authority ids (repeatable)."),
    ] = None,
    extracted_path: Annotated[
        Path | None, typer.Option("--extracted-path", help="Extraction directory.")
    ] = None,
    verified_path: Annotated[
        Path | None, typer.Option("--verified-path", help="Verified output directory.")
    ] = None,
) -> None:
    """Show verified/pending/needs_recheck counts per authority."""
    settings = get_settings()
    extracted_dir = extracted_path or settings.extracted_dir
    verified_dir = verified_path or settings.verified_dir

    authority_ids = (
        sorted(authority)
        if authority
        else sorted(path.stem for path in extracted_dir.glob("*.json"))
    )
    if not authority_ids:
        console.print(f"[yellow]no extraction output found in {extracted_dir}[/yellow]")
        return

    totals = {"total": 0, "verified": 0, "pending": 0, "needs_recheck": 0}
    for authority_id in authority_ids:
        try:
            summary = summarize(extracted_dir, verified_dir, authority_id)
        except ReviewError as exc:
            console.print(f"[red]{authority_id:24} {exc}[/red]")
            continue
        totals["total"] += summary.total
        totals["verified"] += summary.verified
        totals["pending"] += summary.pending
        totals["needs_recheck"] += summary.needs_recheck
        style = "green" if not summary.pending and not summary.needs_recheck else "yellow"
        console.print(
            f"[{style}]{authority_id:24}[/{style}] total={summary.total} "
            f"verified={summary.verified} pending={summary.pending} "
            f"needs_recheck={summary.needs_recheck}"
        )

    console.print()
    console.print(
        f"across {len(authority_ids)} authorit{'y' if len(authority_ids) == 1 else 'ies'}: "
        f"total={totals['total']} verified={totals['verified']} "
        f"pending={totals['pending']} needs_recheck={totals['needs_recheck']}"
    )


@review_app.command("list")
def review_list(
    authority: Annotated[str, typer.Option("--authority", "-a", help="Authority id.")],
    kind: Annotated[
        str,
        typer.Option("--kind", help="Comma-separated: room, fee, booking_terms, notice_guidance."),
    ] = "",
    extracted_path: Annotated[
        Path | None, typer.Option("--extracted-path", help="Extraction directory.")
    ] = None,
    verified_path: Annotated[
        Path | None, typer.Option("--verified-path", help="Verified output directory.")
    ] = None,
) -> None:
    """List every record awaiting a review decision for one authority."""
    settings = get_settings()
    extracted_dir = extracted_path or settings.extracted_dir
    verified_dir = verified_path or settings.verified_dir
    raw_kinds = [part.strip() for part in kind.split(",") if part.strip()]
    unknown_kinds = sorted(set(raw_kinds) - set(RECORD_KINDS))
    if unknown_kinds:
        console.print(f"[red]unknown kind(s): {', '.join(unknown_kinds)}[/red]")
        raise typer.Exit(code=1)
    kinds = cast(list[RecordKind], raw_kinds) or None

    try:
        pending = list_pending(extracted_dir, verified_dir, authority, kinds=kinds)
    except ReviewError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    if not pending:
        console.print(f"[green]nothing pending for {authority}[/green]")
        return

    for item in pending:
        style = "yellow" if item.status == "needs_recheck" else "cyan"
        console.print(
            f"[{style}]{item.record.id}[/{style}] ({item.kind}, {item.status}) "
            f"{describe(item.kind, item.record)}"
        )
        console.print(f"    source: {item.record.source_url}")
        snippet = item.record.source_snippet
        console.print(f"    snippet: {snippet[:140]}{'…' if len(snippet) > 140 else ''}")

    console.print()
    console.print(f"{len(pending)} record(s) pending for {authority}")


@review_app.command("approve")
def review_approve(
    authority: Annotated[str, typer.Option("--authority", "-a", help="Authority id.")],
    by: Annotated[str, typer.Option("--by", help="Reviewer name or identifier.")],
    id_: Annotated[
        list[str] | None, typer.Option("--id", help="Record id to approve (repeatable).")
    ] = None,
    all_pending: Annotated[
        bool, typer.Option("--all", help="Approve every currently pending record.")
    ] = False,
    extracted_path: Annotated[
        Path | None, typer.Option("--extracted-path", help="Extraction directory.")
    ] = None,
    verified_path: Annotated[
        Path | None, typer.Option("--verified-path", help="Verified output directory.")
    ] = None,
) -> None:
    """Approve one, several, or every pending record for an authority."""
    if bool(id_) == all_pending:
        console.print("[red]specify either --id (repeatable) or --all, not both[/red]")
        raise typer.Exit(code=1)

    settings = get_settings()
    extracted_dir = extracted_path or settings.extracted_dir
    verified_dir = verified_path or settings.verified_dir
    now = datetime.now(UTC)

    try:
        if all_pending:
            approved = approve_all_pending(
                extracted_dir, verified_dir, authority, reviewer=by, now=now
            )
        else:
            assert id_ is not None
            approved = approve_records(
                extracted_dir, verified_dir, authority, id_, reviewer=by, now=now
            )
    except ReviewError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    if not approved:
        console.print(f"[yellow]nothing pending to approve for {authority}[/yellow]")
        return

    for kind, record in approved:
        console.print(f"[green]approved[/green] {record.id} ({kind}) — {describe(kind, record)}")

    console.print()
    console.print(
        f"approved {len(approved)} record(s) for {authority}; "
        f"wrote {verified_dir / f'{authority}.json'}"
    )


@review_app.command("reject")
def review_reject(
    authority: Annotated[str, typer.Option("--authority", "-a", help="Authority id.")],
    id_: Annotated[str, typer.Option("--id", help="Record id to reject.")],
    reason: Annotated[str, typer.Option("--reason", help="Why this needs another look.")],
    by: Annotated[str, typer.Option("--by", help="Reviewer name or identifier.")],
    extracted_path: Annotated[
        Path | None, typer.Option("--extracted-path", help="Extraction directory.")
    ] = None,
) -> None:
    """Mark a record needs_recheck, with a reason, instead of approving it."""
    settings = get_settings()
    extracted_dir = extracted_path or settings.extracted_dir

    try:
        kind = reject_record(extracted_dir, authority, id_, reason=reason, reviewer=by)
    except ReviewError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    console.print(f"[yellow]needs_recheck[/yellow] {id_} ({kind}) for {authority}: {reason}")


# --------------------------------------------------------------------------- #
# site
# --------------------------------------------------------------------------- #


@site_app.command("build")
def site_build(
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to read authority names/urls from.")
    ] = DEFAULT_REGISTRY_PATH,
    verified_path: Annotated[
        Path | None, typer.Option("--verified-path", help="Verified output directory.")
    ] = None,
    out: Annotated[
        Path | None, typer.Option("--out", help="Directory to write the site into.")
    ] = None,
) -> None:
    """Render the static site from data/verified/ only."""
    settings = get_settings()
    verified_dir = verified_path or settings.verified_dir
    out_dir = out or settings.site_out_dir

    try:
        registry = load_registry(path)
    except RegistryError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    try:
        result = build_site(verified_dir, registry, out_dir)
    except SiteError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[green]built site[/green]: {result.authorities} authorities, "
        f"{result.rooms} rooms, {result.fees} fees -> {result.out_dir}"
    )


# --------------------------------------------------------------------------- #
# refresh
# --------------------------------------------------------------------------- #


@app.command("refresh")
def refresh(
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
    raw_out: Annotated[
        Path | None,
        typer.Option("--out", help="Raw snapshot directory (default: settings.raw_dir)."),
    ] = None,
    verified_path: Annotated[
        Path | None, typer.Option("--verified-path", help="Verified output directory.")
    ] = None,
    extracted_path: Annotated[
        Path | None, typer.Option("--extracted-path", help="Extraction directory.")
    ] = None,
    report: Annotated[
        Path | None, typer.Option("--report", help="Write every change to this JSON file.")
    ] = None,
) -> None:
    """Re-fetch every registry URL and flag verified records it invalidates."""
    registry = load_registry(path)
    kinds = [UrlKind(part.strip()) for part in kind.split(",") if part.strip()] or None

    authority_ids = {part.strip() for part in (authority or []) if part.strip()} or None
    unknown = sorted(authority_ids - registry.ids) if authority_ids else []
    if unknown:
        console.print(f"[red]unknown authority ids: {', '.join(unknown)}[/red]")
        raise typer.Exit(code=1)

    settings = get_settings()
    raw_dir = raw_out or settings.raw_dir
    verified_dir = verified_path or settings.verified_dir
    extracted_dir = extracted_path or settings.extracted_dir

    console.print(
        f"re-fetching {len(select_urls(registry, kinds, authority_ids))} URLs with a "
        f"{settings.request_delay_seconds:g}s per-host delay..."
    )
    result = refresh_registry(
        registry,
        settings=settings,
        store=SnapshotStore(raw_dir),
        verified_dir=verified_dir,
        extracted_dir=extracted_dir,
        kinds=kinds,
        authority_ids=authority_ids,
    )

    for change in result.changed:
        style = "green" if change.readable else "yellow"
        note = "changed" if change.readable else f"changed, unreadable: {change.problem}"
        console.print(f"[{style}]{change.authority_id:24} {change.kind.value:20} {note}[/{style}]")
        console.print(f"    {change.url}")
    for flag in result.flagged:
        console.print(
            f"[yellow]needs_recheck[/yellow] {flag.record_id} ({flag.kind}) "
            f"for {flag.authority_id}: {flag.reason}"
        )
    for warning in result.warnings:
        console.print(f"[yellow]{warning}[/yellow]")

    console.print()
    console.print(
        f"checked {result.checked} URLs: {len(result.changed)} changed, "
        f"{len(result.flagged)} record(s) flagged needs_recheck"
    )

    if report is not None:
        payload = {
            "refreshed_at": datetime.now(UTC).isoformat(),
            "registry": str(path),
            "totals": {
                "checked": result.checked,
                "changed": len(result.changed),
                "flagged": len(result.flagged),
            },
            "changed": [asdict(change) for change in result.changed],
            "flagged": [asdict(flag) for flag in result.flagged],
            "warnings": result.warnings,
        }
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        console.print(f"wrote {report}")


def main() -> None:
    """Console-script entry point."""
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
