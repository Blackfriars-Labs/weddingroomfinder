"""Command line interface.

Phase 0 exposes only the schema tooling. Later phases add ``fetch``,
``extract``, ``review``, ``refresh`` and ``site`` subcommands here.
"""

from __future__ import annotations

import json
import tempfile
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, cast

import typer
from rich.console import Console

from londonrooms import __version__
from londonrooms.config import get_settings
from londonrooms.council_emails import CouncilEmailError, load_council_emails
from londonrooms.extraction import (
    AnthropicPageExtractor,
    PageExtractor,
    extract_registry,
    is_pdf_snapshot,
)
from londonrooms.fee_notes import FeeNoteError, load_fee_notes
from londonrooms.fetching import PoliteClient
from londonrooms.inbox import InboxPageExtractor, pending_requests, prepare_registry
from londonrooms.indexnow import MANIFEST as INDEXNOW_MANIFEST
from londonrooms.indexnow import changed_paths as indexnow_changed
from londonrooms.indexnow import load_manifest as load_indexnow_manifest
from londonrooms.indexnow import submit as indexnow_submit
from londonrooms.locations import (
    GeocodeCache,
    LocationError,
    approve_locations,
    approved_entries_by_room,
    approved_sites_by_room,
    geocode_postcodes,
    load_locations,
    normalise_postcode,
    pending_location_ids,
    room_postcode,
    sync_locations,
    write_locations,
)
from londonrooms.models import Room
from londonrooms.photos import (
    PhotoError,
    PhotoStore,
    approve_photo_sources,
    fetch_photos,
    import_photo,
    load_photo_sources,
    with_photo_sources,
)
from londonrooms.quest import METRICS as QUEST_METRICS
from londonrooms.quest import (
    QuestError,
    broken_quests,
    collect_stats,
    load_quests,
    mark_done,
    score,
    tally_chapters,
)
from londonrooms.quest import State as QuestState
from londonrooms.quest import render as render_quest
from londonrooms.refresh import refresh_registry
from londonrooms.regions import (
    LIVE_EXTRA_REGIONS,
    LONDON,
    REGIONS,
    regions_with_files,
)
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
    load_verified,
    reject_record,
    summarize,
)
from londonrooms.room_reviews import RoomReviewError, load_room_reviews
from londonrooms.room_types import (
    RoomTypeError,
    approve_room_types,
    load_room_types,
    propose_type,
    sync_room_types,
    write_room_types,
)
from londonrooms.schema_export import export_schemas, schemas_are_current
from londonrooms.site import ContactForm, SiteError, build_site, load_site_data
from londonrooms.snapshots import (
    SavedPageError,
    SnapshotMeta,
    SnapshotStore,
    canonical_url,
    import_saved_page,
    read_saved_page,
    select_urls,
    snapshot_registry,
    snapshot_url,
)
from londonrooms.watch import Baseline as WatchBaseline
from londonrooms.watch import (
    WatchedPage,
    ending_fees,
    fetch_pages,
    watched_pages,
    watched_records,
)
from londonrooms.watch import compare as compare_watch
from londonrooms.watch import render_markdown as render_watch_markdown
from londonrooms.watch import report_json as watch_report_json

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
locations_app = typer.Typer(
    name="locations",
    help="Building postcodes for the map: review and geocode.",
    no_args_is_help=True,
)
app.add_typer(locations_app, name="locations")
room_types_app = typer.Typer(
    name="room-types",
    help="Room types (statutory / ceremony room / venue hire): propose and approve.",
    no_args_is_help=True,
)
app.add_typer(room_types_app, name="room-types")
photos_app = typer.Typer(
    name="photos",
    help="Local copies of room photos (so the site does not depend on council hosts).",
    no_args_is_help=True,
)
app.add_typer(photos_app, name="photos")

facts_app = typer.Typer(
    name="facts",
    help="Council facts (phone, email, notice fee) and room facts (step-free, music, vows).",
    no_args_is_help=True,
)
app.add_typer(facts_app, name="facts")
quest_app = typer.Typer(
    name="quest",
    help="Your private quest log: levels, XP and achievements from real progress.",
)
app.add_typer(quest_app, name="quest")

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
    from londonrooms.regions import REGIONS

    counts = Counter(a.region for a in registry.authorities)
    regions = ", ".join(
        f"{REGIONS[region_id].adjective} {count}" for region_id, count in sorted(counts.items())
    )
    console.print(
        f"[green]coverage complete: every council present ({regions}), "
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


@app.command("fetch-import")
def fetch_import(
    authority: Annotated[str, typer.Argument(help="Authority id, e.g. barnet.")],
    file: Annotated[
        Path, typer.Argument(help="A page saved from your browser (.html, .webarchive or .pdf).")
    ],
    url: Annotated[
        str,
        typer.Option(
            "--url",
            help="The page's address. Default: the page's own canonical link.",
        ),
    ] = "",
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to read.")
    ] = DEFAULT_REGISTRY_PATH,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Raw snapshot directory (default: settings.raw_dir)."),
    ] = None,
) -> None:
    """Import a page saved by hand from a browser, for a site that blocks our fetcher.

    The address (by default the page's own canonical link) must be one of the
    authority's registry URLs, so extraction reads it like any fetched page.
    The snapshot is dated when the file was saved and marked as saved by hand.
    """
    registry = load_registry(path)
    if authority not in registry.ids:
        console.print(f"[red]unknown authority id: {authority}[/red]")
        raise typer.Exit(code=1)
    if not file.is_file():
        console.print(f"[red]no such file: {file}[/red]")
        raise typer.Exit(code=1)
    address = url.strip()
    if not address:
        try:
            content, content_type, _ = read_saved_page(file)
        except SavedPageError as error:
            console.print(f"[red]{error}[/red]")
            raise typer.Exit(code=1) from error
        if content_type == "text/html":
            address = canonical_url(content.decode("utf-8", errors="replace")) or ""
    if not address:
        console.print("[red]the page does not state its address: pass --url[/red]")
        raise typer.Exit(code=1)
    known = {u: k for a, k, u in select_urls(registry, None, {authority})}
    kind = known.get(address) or known.get(address.rstrip("/"))
    if kind is None:
        console.print(f"[red]{address} is not one of {authority}'s registry URLs:[/red]")
        for listed in known:
            console.print(f"    {listed}")
        raise typer.Exit(code=1)
    saved_at = datetime.fromtimestamp(file.stat().st_mtime, tz=UTC)
    try:
        meta = import_saved_page(
            SnapshotStore(out or get_settings().raw_dir),
            authority_id=authority,
            kind=kind,
            url=address if address in known else address.rstrip("/"),
            file=file,
            saved_at=saved_at,
            source_note=(
                f"Saved by hand from a web browser on {saved_at.date().isoformat()} "
                "(the site blocks automated fetching) and imported unchanged."
            ),
        )
    except SavedPageError as error:
        console.print(f"[red]{error}[/red]")
        raise typer.Exit(code=1) from error
    style = "yellow" if meta.needs_manual_handling else "green"
    note = meta.manual_reason or "ready to extract"
    console.print(f"[{style}]{authority} {kind.value}: {note}[/{style}]")
    console.print(f"    {meta.url}")
    console.print(f"    -> {meta.relative_path} (saved {saved_at.isoformat()})")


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
    region: Annotated[
        list[str] | None,
        typer.Option(
            "--region",
            help="Also build this region under /<id>/ (repeatable), e.g. to preview it "
            "before it goes live. Live regions are always built.",
        ),
    ] = None,
) -> None:
    """Render the static site from data/verified/ only."""
    settings = get_settings()
    wanted = [*LIVE_EXTRA_REGIONS, *(r for r in region or [] if r not in LIVE_EXTRA_REGIONS)]
    unknown = [r for r in wanted if r not in REGIONS or REGIONS[r] is LONDON]
    if unknown:
        console.print(f"[red]unknown region(s): {', '.join(unknown)}[/red]")
        raise typer.Exit(code=1)
    extra_regions = tuple(REGIONS[r] for r in wanted)
    verified_dir = verified_path or settings.verified_dir
    out_dir = out or settings.site_out_dir

    try:
        registry = load_registry(path)
    except RegistryError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    try:
        locations = load_locations(settings.locations_path)
        geocode = GeocodeCache.load(settings.geocode_cache_path)
        room_types = load_room_types(settings.room_types_path)
        photos = PhotoStore.load(settings.photos_manifest_path, settings.photos_dir)
        photo_sources = load_photo_sources(settings.photo_sources_path)
        fee_notes = load_fee_notes(settings.fee_notes_path)
        result = build_site(
            verified_dir,
            registry,
            out_dir,
            locations=locations,
            geocode=geocode,
            room_types=room_types,
            photos=photos,
            photo_sources=photo_sources,
            fee_notes=fee_notes,
            contact=(
                ContactForm(settings.contact_form_url, settings.contact_form_access_key)
                if settings.contact_form_url
                else None
            ),
            site_url=settings.site_url,
            checked=WatchBaseline.load(settings.data_dir / "watch_baseline.json").confirmed_dates(),
            analytics_token=settings.analytics_token,
            enquiry_form=settings.enquiry_form,
            turnstile_site_key=settings.turnstile_site_key,
            council_emails=load_council_emails(settings.council_emails_path),
            reviews=load_room_reviews(settings.reviews_path),
            indexnow_key=settings.indexnow_key,
            extra_regions=extra_regions,
        )
    except (
        SiteError,
        LocationError,
        RoomTypeError,
        PhotoError,
        FeeNoteError,
        CouncilEmailError,
        RoomReviewError,
    ) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[green]built site[/green]: {result.authorities} authorities, "
        f"{result.rooms} rooms, {result.fees} fees -> {result.out_dir}"
    )
    console.print(
        f"map: {result.pinned_rooms} of {result.rooms} rooms pinned at "
        f"{result.map_sites} sites (see `londonrooms locations status`)"
    )
    if not settings.contact_form_url:
        console.print(
            "[yellow]no contact form: set LONDONROOMS_CONTACT_FORM_URL "
            "(and LONDONROOMS_CONTACT_FORM_ACCESS_KEY) to add one[/yellow]"
        )


# --------------------------------------------------------------------------- #
# locations (map)
# --------------------------------------------------------------------------- #


def _verified_rooms(verified_dir: Path) -> list[Room]:
    rooms: list[Room] = []
    for file in sorted(verified_dir.glob("*.json")):
        rooms.extend(load_verified(verified_dir, file.stem).rooms)
    return rooms


@locations_app.command("sync")
def locations_sync() -> None:
    """Add an unapproved entry to data/locations.yaml for each room with no postcode."""
    settings = get_settings()
    try:
        entries = load_locations(settings.locations_path)
    except LocationError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    updated = sync_locations(entries, _verified_rooms(settings.verified_dir))
    write_locations(settings.locations_path, updated)
    console.print(
        f"{len(updated) - len(entries)} new entries -> {settings.locations_path} "
        f"({len(updated)} total)"
    )


@locations_app.command("status")
def locations_status() -> None:
    """Show which rooms can be pinned, and which entries await approval."""
    settings = get_settings()
    try:
        entries = load_locations(settings.locations_path)
    except LocationError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    cache = GeocodeCache.load(settings.geocode_cache_path)
    approved = approved_entries_by_room(entries)
    rooms = _verified_rooms(settings.verified_dir)
    located = [room_postcode(room, approved) for room in rooms]
    pinned = sum(1 for loc in located if loc and cache.get(loc.postcode))
    needs_geocode = sorted({loc.postcode for loc in located if loc} - set(cache.points))
    with_postcode = sum(1 for loc in located if loc)
    console.print(f"rooms: {len(rooms)}; with a postcode: {with_postcode}; pinned: {pinned}")
    if needs_geocode:
        console.print(
            f"[yellow]not geocoded yet[/yellow] ({len(needs_geocode)}): "
            "run `londonrooms locations geocode`"
        )
    pending = [entry for entry in entries if not entry.approved]
    console.print(f"location entries: {len(entries)}; approved: {len(entries) - len(pending)}")
    for entry in pending:
        candidate = entry.postcode or "[dim]no candidate[/dim]"
        console.print(f"  [yellow]pending[/yellow] {entry.id}: {entry.building} -> {candidate}")


@locations_app.command("approve")
def locations_approve(
    by: Annotated[str, typer.Option("--by", help="Reviewer name.")],
    location_ids: Annotated[
        list[str] | None,
        typer.Option("--id", help="Entry id in data/locations.yaml; repeat to approve several."),
    ] = None,
    approve_all: Annotated[
        bool,
        typer.Option(
            "--all", help="Approve every pending entry that has a postcode and a source page."
        ),
    ] = False,
    source_url: Annotated[
        str | None,
        typer.Option("--source-url", help="Page where the postcode was confirmed (one --id only)."),
    ] = None,
) -> None:
    """Approve buildings' postcodes after checking them on their source pages."""
    settings = get_settings()
    try:
        if approve_all:
            if location_ids:
                raise LocationError("give either --id or --all, not both")
            ids = pending_location_ids(load_locations(settings.locations_path))
        elif location_ids:
            ids = list(location_ids)
        else:
            raise LocationError("give --id (one or more) or --all")
        if not ids:
            console.print("nothing to approve")
            return
        entries = approve_locations(settings.locations_path, ids, by=by, source_url=source_url)
    except LocationError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    for entry in entries:
        console.print(f"[green]approved[/green] {entry.id}: {entry.building} -> {entry.postcode}")
    console.print(f"approved {len(entries)} location(s)")


@locations_app.command("geocode")
def locations_geocode(
    force: Annotated[bool, typer.Option("--force", help="Look up cached postcodes again.")] = False,
) -> None:
    """Look up coordinates for every known postcode via postcodes.io (cached)."""
    settings = get_settings()
    try:
        entries = load_locations(settings.locations_path)
    except LocationError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    approved = approved_entries_by_room(entries)
    rooms = _verified_rooms(settings.verified_dir)
    postcodes = {
        loc.postcode for room in rooms if (loc := room_postcode(room, approved)) is not None
    }
    # A room offered at several offices has one approved entry per office.
    all_sites = approved_sites_by_room(entries)
    postcodes |= {
        postcode
        for room in rooms
        for entry in all_sites.get(room.id, [])[1:]
        if entry.postcode and (postcode := normalise_postcode(entry.postcode))
    }
    cache = GeocodeCache.load(settings.geocode_cache_path)
    with PoliteClient(settings) as client:
        report = geocode_postcodes(postcodes, cache, client, force=force)
    cache.save(settings.geocode_cache_path)
    console.print(
        f"geocoded {len(report.looked_up)}, cached {report.cached}, "
        f"retired {len(report.retired)}, "
        f"not found {len(report.not_found)}, errors {len(report.errors)} "
        f"-> {settings.geocode_cache_path}"
    )
    for postcode in report.retired:
        console.print(f"  [yellow]retired, pinned at last known spot[/yellow] {postcode}")
    for postcode in report.not_found:
        console.print(f"  [yellow]not found[/yellow] {postcode}")
    for error in report.errors:
        console.print(f"  [red]error[/red] {error}")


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


# --------------------------------------------------------------------------- #
# room types
# --------------------------------------------------------------------------- #


@room_types_app.command("sync")
def room_types_sync(
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to read authority names/urls from.")
    ] = DEFAULT_REGISTRY_PATH,
) -> None:
    """Propose a type for every verified room that has no entry yet."""
    settings = get_settings()
    try:
        registry = load_registry(path)
        # Every region with verified councils, not just the one the site builds.
        datasets = [
            load_site_data(settings.verified_dir, registry, region=region)
            for region in regions_with_files(settings.verified_dir)
        ]
        entries = load_room_types(settings.room_types_path)
    except (SiteError, RegistryError, RoomTypeError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    proposals = []
    for data in datasets:
        lowest = {row.room_id: row.lowest_day_fee for row in data.index_rows}
        proposals += [
            (
                room_page.room,
                *propose_type(room_page.room, room_page.fees, lowest[room_page.room.id]),
            )
            for page in data.authorities
            for room_page in page.rooms
        ]
    updated = sync_room_types(entries, proposals)
    write_room_types(settings.room_types_path, updated)
    console.print(
        f"{len(updated)} rooms in {settings.room_types_path} "
        f"({sum(1 for e in updated if not e.approved)} awaiting approval)"
    )


@room_types_app.command("status")
def room_types_status() -> None:
    """Show proposed and approved room types."""
    settings = get_settings()
    try:
        entries = load_room_types(settings.room_types_path)
    except RoomTypeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    for entry in sorted(entries, key=lambda e: (e.approved, e.basis, e.authority_id)):
        state = "[green]approved[/green]" if entry.approved else "[yellow]pending[/yellow]"
        console.print(
            f"{state} {entry.type.label:<14} {entry.basis:<14} {entry.room_id}: {entry.reason}"
        )
    pending = sum(1 for entry in entries if not entry.approved)
    console.print(f"{len(entries)} rooms; {len(entries) - pending} approved; {pending} pending")


@room_types_app.command("approve")
def room_types_approve(
    by: Annotated[str, typer.Option("--by", help="Reviewer name.")],
    room: Annotated[str | None, typer.Option("--room", help="Room id to approve.")] = None,
    approve_all: Annotated[
        bool, typer.Option("--all", help="Approve every pending entry.")
    ] = False,
) -> None:
    """Approve one room's type, or every pending one with --all."""
    settings = get_settings()
    try:
        approved = approve_room_types(
            settings.room_types_path, by=by, room_id=room, approve_all=approve_all
        )
    except RoomTypeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]approved[/green] {len(approved)} room type(s)")


# --------------------------------------------------------------------------- #
# photos
# --------------------------------------------------------------------------- #


@photos_app.command("fetch")
def photos_fetch(
    force: Annotated[bool, typer.Option("--force", help="Fetch saved photos again.")] = False,
) -> None:
    """Save a local copy of each verified room's photo (polite, robots-respecting)."""
    settings = get_settings()
    try:
        store = PhotoStore.load(settings.photos_manifest_path, settings.photos_dir)
        sources = load_photo_sources(settings.photo_sources_path)
    except PhotoError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    rooms = with_photo_sources(_verified_rooms(settings.verified_dir), sources)
    with PoliteClient(settings) as client:
        report = fetch_photos(rooms, store, client, force=force)
    store.save(settings.photos_manifest_path)
    console.print(
        f"saved {len(report.saved)}, already saved {report.cached}, "
        f"skipped {len(report.skipped)} -> {settings.photos_dir}"
    )
    for room_id, reason in sorted(report.skipped.items()):
        console.print(
            f"  [yellow]skipped[/yellow] {room_id}: {reason} (still linked to the original)"
        )


@photos_app.command("import")
def photos_import(
    room_id: Annotated[str, typer.Argument(help="Room id, e.g. belfast-room-...")],
    file: Annotated[Path, typer.Argument(help="The picture (JPEG or PNG).")],
    note: Annotated[
        str, typer.Option("--note", help="How the picture was taken from its document.")
    ],
) -> None:
    """Save a picture taken from a document (such as a council PDF) as a room's
    photo. The room's approved photo source must name that document."""
    settings = get_settings()
    try:
        store = PhotoStore.load(settings.photos_manifest_path, settings.photos_dir)
        sources = load_photo_sources(settings.photo_sources_path)
        rooms = {
            r.id: r for r in with_photo_sources(_verified_rooms(settings.verified_dir), sources)
        }
        if room_id not in rooms:
            raise PhotoError(f"no verified room {room_id}")
        entry = import_photo(rooms[room_id], file.read_bytes(), store, note=note)
    except (PhotoError, OSError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    store.save(settings.photos_manifest_path)
    console.print(f"[green]saved[/green] {entry.file} for {room_id} (source {entry.source_url})")


@photos_app.command("shrink")
def photos_shrink() -> None:
    """Shrink saved photos larger than the site needs to JPEGs of at most
    1600 px (the photo list keeps the original download's fingerprint)."""
    from londonrooms.photos import shrink_saved_photos

    settings = get_settings()
    try:
        store = PhotoStore.load(settings.photos_manifest_path, settings.photos_dir)
    except PhotoError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    shrunk = shrink_saved_photos(store)
    store.save(settings.photos_manifest_path)
    before = sum(b for _, b, _ in shrunk)
    after = sum(a for _, _, a in shrunk)
    console.print(f"shrank {len(shrunk)} photo(s): {before / 1e6:.1f} MB -> {after / 1e6:.1f} MB")


@photos_app.command("approve")
def photos_approve(
    by: Annotated[str, typer.Option("--by", help="Reviewer name.")],
    room: Annotated[str | None, typer.Option("--room", help="Room id to approve.")] = None,
    approve_all: Annotated[
        bool, typer.Option("--all", help="Approve every pending photo source.")
    ] = False,
) -> None:
    """Approve a photo found outside the council pages (data/photo_sources.yaml)."""
    if (room is None) == (not approve_all):
        console.print("[red]give --room <id> or --all[/red]")
        raise typer.Exit(code=1)
    settings = get_settings()
    try:
        approved = approve_photo_sources(
            settings.photo_sources_path, by=by, room_id=room, approve_all=approve_all
        )
    except PhotoError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]approved[/green] {len(approved)} photo source(s)")


@facts_app.command("record")
def facts_record(
    authority: Annotated[
        list[str] | None, typer.Option("--authority", help="Only this council (repeatable).")
    ] = None,
) -> None:
    """Check data/facts/<council>.yaml against the stored pages and write the facts
    into data/extracted/ as unverified records, for `londonrooms review`."""
    from londonrooms.facts import FactsError, record_facts_file, write_into_extracted

    settings = get_settings()
    registry = load_registry(DEFAULT_REGISTRY_PATH)
    names = {a.id: a.name for a in registry.authorities}
    store = SnapshotStore(settings.raw_dir)
    paths = sorted(settings.facts_dir.glob("*.yaml"))
    if authority:
        paths = [p for p in paths if p.stem in set(authority)]
    if not paths:
        console.print(f"[yellow]no facts files in {settings.facts_dir}[/yellow]")
        raise typer.Exit(code=1)
    now = datetime.now(UTC)
    failed = False
    for path in paths:
        room_ids = {room.id for room in load_verified(settings.verified_dir, path.stem).rooms}
        try:
            recorded = record_facts_file(
                path, store, authority_name=names.get(path.stem, path.stem), known_room_ids=room_ids
            )
            write_into_extracted(settings.extracted_dir, recorded, now=now)
        except (FactsError, ValueError) as exc:
            console.print(f"[red]{path.stem}: {exc}[/red]")
            failed = True
            continue
        console.print(
            f"{path.stem}: {len(recorded.council_facts)} council facts, "
            f"{len(recorded.room_facts)} room facts (unverified)"
        )
    if failed:
        raise typer.Exit(code=1)


# --------------------------------------------------------------------------- #
# IndexNow (after each deploy)
# --------------------------------------------------------------------------- #


@app.command("indexnow")
def indexnow(
    previous: Annotated[
        Path,
        typer.Option("--previous", help="The live indexnow-pages.json saved before the deploy."),
    ],
    out: Annotated[Path | None, typer.Option("--out", help="The built site directory.")] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="List the pages without sending them.")
    ] = False,
) -> None:
    """Tell Bing and the other IndexNow engines which pages changed."""
    settings = get_settings()
    out_dir = out or settings.site_out_dir
    key = settings.indexnow_key
    if not key:
        console.print("[yellow]no IndexNow key set: nothing to do[/yellow]")
        return
    after = load_indexnow_manifest(out_dir / INDEXNOW_MANIFEST)
    if not after:
        console.print(f"[red]{out_dir / INDEXNOW_MANIFEST} is missing: build the site first[/red]")
        raise typer.Exit(code=1)
    before = load_indexnow_manifest(previous)
    paths = indexnow_changed(before, after)
    label = "first submission" if not before else "changed since the last deploy"
    console.print(f"{len(paths)} of {len(after)} pages {label}")
    for path in paths[:20]:
        console.print(f"  {path}")
    if len(paths) > 20:
        console.print(f"  … and {len(paths) - 20} more")
    if dry_run or not paths:
        return
    for result in indexnow_submit(settings.site_url, key, paths):
        accepted = result.status in (200, 202)
        style = "green" if accepted else "red"
        console.print(
            f"[{style}]IndexNow answered {result.status}[/{style}] for {result.urls} pages"
        )
        if not accepted:
            raise typer.Exit(code=1)


# --------------------------------------------------------------------------- #
# watch (monthly, read-only)
# --------------------------------------------------------------------------- #


@app.command("watch")
def watch(
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to read.")
    ] = DEFAULT_REGISTRY_PATH,
    markdown: Annotated[
        Path | None, typer.Option("--markdown", help="Write the report as Markdown here.")
    ] = None,
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Write the report as JSON here.")
    ] = None,
    update_baseline: Annotated[
        bool,
        typer.Option(
            "--update-baseline", help="After a review: save what this run saw as the baseline."
        ),
    ] = False,
    limit: Annotated[
        int | None, typer.Option("--limit", help="Check only the first N pages (for a trial).")
    ] = None,
) -> None:
    """Check every source page for fee changes. Read-only: changes no data."""
    settings = get_settings()
    try:
        registry = load_registry(path)
    except RegistryError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    baseline_path = settings.data_dir / "watch_baseline.json"
    baseline = WatchBaseline.load(baseline_path)
    pages = watched_pages(registry, settings.verified_dir)[:limit]
    records = watched_records(registry, settings.verified_dir)
    names = {a.id: a.name for a in registry.authorities}
    console.print(f"checking {len(pages)} pages politely; this takes a few minutes")

    with tempfile.TemporaryDirectory() as tmp, PoliteClient(settings) as client:
        store = SnapshotStore(tmp)

        def fetch_one(page: WatchedPage) -> SnapshotMeta:
            return snapshot_url(
                client,
                store,
                authority_id=page.authority_id,
                kind=page.kind or UrlKind.INFO_PAGE,
                url=page.url,
                force=True,
            ).meta

        results = fetch_pages(pages, store, fetch_one, lambda a: names[a])
    today = datetime.now(UTC).date()
    report = compare_watch(results, records, baseline, today)
    report.ending = ending_fees(registry, settings.verified_dir, today)

    text = render_watch_markdown(report, names)
    if markdown:
        markdown.write_text(text, encoding="utf-8")
    if json_out:
        json_out.write_text(json.dumps(watch_report_json(report), indent=2) + "\n", "utf-8")
    console.print(text, highlight=False, markup=False)
    if update_baseline:
        if limit is not None:
            console.print("[red]--update-baseline needs every page: drop --limit[/red]")
            raise typer.Exit(code=1)
        report.observed.save(baseline_path)
        console.print(f"[green]baseline saved[/green]: {baseline_path}")


# --------------------------------------------------------------------------- #
# quest log (private, for the project owner)
# --------------------------------------------------------------------------- #


@quest_app.callback(invoke_without_command=True)
def quest_show(
    ctx: typer.Context,
    live: Annotated[
        bool, typer.Option("--live", help="Also check that live quest addresses still answer.")
    ] = False,
    path: Annotated[
        Path, typer.Option("--path", help="Registry file to read.")
    ] = DEFAULT_REGISTRY_PATH,
) -> None:
    """Show your level, skills, chapters, bosses and achievements."""
    if ctx.invoked_subcommand is not None:
        return
    settings = get_settings()
    quest_dir = settings.quest_dir
    try:
        registry = load_registry(path)
        chapters = load_quests(quest_dir / "quests.yaml")
    except (RegistryError, QuestError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    today = datetime.now(UTC).date()
    stats = collect_stats(
        registry,
        settings.verified_dir,
        settings.extracted_dir,
        settings.data_dir / "refresh_report.json",
        today,
    )
    if live:
        with PoliteClient(settings) as client:

            def url_status(url: str) -> int:
                return client.get(url).status_code or 0

            broken = broken_quests(chapters, Path.cwd(), url_status)
    else:
        broken = broken_quests(chapters, Path.cwd())
    tally_chapters(stats, chapters, broken)

    state_path = quest_dir / "state.json"
    state = QuestState.load(state_path)
    report = score(stats, state)
    state.save(state_path)
    for line in render_quest(report):
        console.print(line, highlight=False)


@quest_app.command("done")
def quest_done(
    step: Annotated[int, typer.Argument(help="The step number from quests.yaml.")],
) -> None:
    """Mark a quest done today."""
    settings = get_settings()
    try:
        quest = mark_done(settings.quest_dir / "quests.yaml", step, datetime.now(UTC).date())
    except QuestError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]quest complete[/green]: step {quest.step}, {quest.title}")
    console.print("run `londonrooms quest` to see your new score")


@quest_app.command("set")
def quest_set(
    metric: Annotated[str, typer.Argument(help=f"One of: {', '.join(QUEST_METRICS)}.")],
    value: Annotated[int, typer.Argument(help="The number you read today.")],
) -> None:
    """Record an audience number (Search Console, analytics, links, replies)."""
    settings = get_settings()
    state_path = settings.quest_dir / "state.json"
    state = QuestState.load(state_path)
    try:
        best = state.record(metric, value, datetime.now(UTC).date())
    except QuestError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    state.save(state_path)
    console.print(f"recorded {metric} = {value} ({QUEST_METRICS[metric]})")
    if best:
        console.print("[bold yellow]New personal best![/bold yellow]")


@quest_app.command("ai-check")
def quest_ai_check(
    checklist: Annotated[
        bool,
        typer.Option("--checklist", help="Print the steps as Markdown, for the monthly issue."),
    ] = False,
) -> None:
    """The monthly AI check: create this month's sheet, or score it once filled in."""
    from londonrooms.aicheck import (
        RESULTS,
        AiCheckError,
        checklist_markdown,
        load_questions,
        new_sheet,
        sheet_path,
        tally,
    )

    settings = get_settings()
    try:
        questions = load_questions(settings.quest_dir / "ai_questions.yaml")
    except AiCheckError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    if checklist:
        print(checklist_markdown(questions))
        return

    today = datetime.now(UTC).date()
    path = sheet_path(settings.quest_dir / "ai-checks", today)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new_sheet(questions), encoding="utf-8")
        console.print(f"created {path}", highlight=False)
        console.print(
            f"Ask each question in a new chat with each assistant "
            f"({', '.join(questions.assistants)}), memory off or in a private window."
        )
        console.print("In the result column, write:")
        for name, meaning in RESULTS.items():
            console.print(f"  {name}: {meaning}", highlight=False)
        console.print("Then run `londonrooms quest ai-check` again.")
        return
    try:
        found = tally(path.read_text(encoding="utf-8"))
    except AiCheckError as exc:
        console.print(f"[red]{path}: {exc}[/red]")
        raise typer.Exit(code=1) from exc
    if not found.complete:
        console.print(f"{path}: {found.filled} of {found.rows} answers filled in so far.")
        return
    console.print(
        f"AI check {today:%B %Y}: {found.citations} of {found.rows} answers cite the site "
        f"({found.counts['link']} with a link, {found.counts['name']} by name)."
    )
    for assistant, count in found.by_assistant.items():
        console.print(f"  {assistant}: {count} of {len(questions.questions)}", highlight=False)
    state_path = settings.quest_dir / "state.json"
    state = QuestState.load(state_path)
    best = state.record("ai_citations", found.citations, today)
    state.save(state_path)
    console.print(f"recorded ai_citations = {found.citations}")
    if best:
        console.print("[bold yellow]New personal best![/bold yellow]")


def main() -> None:
    """Console-script entry point."""
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
