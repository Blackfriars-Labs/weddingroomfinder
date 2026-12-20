"""Phase 6: refresh — re-fetch, diff, and flag affected verified records.

A two-stage diff, built entirely on evidence Phases 2-4 already produce:

1. **Re-fetch and hash-diff.** Every selected registry URL is re-fetched
   (``force=True``, so a same-day cache hit never masks a real refresh) and
   its new SHA-256 is compared against the snapshot that was live before this
   run (the hash Phase 2's sidecar already records). Unchanged pages are
   skipped — a cheap, page-level filter before anything is re-read.
2. **Snippet-diff only what changed.** For a URL whose hash changed, every
   verified record sourced from that URL has its own ``source_snippet`` (and
   ``capacity_source_snippet``) re-checked against the new page text with the
   same verbatim check Phase 3 uses (:mod:`londonrooms.provenance`). A record
   whose snippet still appears is left alone, even though the page around it
   changed — project rule 2 is about the snippet, not the whole page. A
   record whose snippet no longer verifies (or whose page is no longer
   readable at all) is demoted: removed from ``data/verified/`` and marked
   ``needs_recheck`` in ``data/extracted/``, exactly as a manual
   :func:`londonrooms.review.reject_record` would, so it reappears in
   ``review list`` instead of silently vanishing or staying published.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from londonrooms.config import Settings, get_settings
from londonrooms.extraction import ExtractionError, document_from_snapshot
from londonrooms.provenance import apply_snippet_check, check_snippet
from londonrooms.registry import Registry, RegistryError, UrlKind
from londonrooms.review import (
    RECORD_KINDS,
    RecordKind,
    ReviewError,
    load_verified,
    reject_record,
    write_verified,
)
from londonrooms.snapshots import SnapshotMeta, SnapshotStore, select_urls, snapshot_registry


@dataclass
class ChangedUrl:
    """A registry URL whose fetched content differs from the last snapshot."""

    authority_id: str
    kind: UrlKind
    url: str
    previous_sha256: str | None
    new_sha256: str | None
    readable: bool
    problem: str | None = None


@dataclass
class FlaggedRecord:
    """A verified record demoted to ``needs_recheck`` by this refresh."""

    authority_id: str
    kind: RecordKind
    record_id: str
    reason: str


@dataclass
class RefreshReport:
    checked: int = 0
    changed: list[ChangedUrl] = field(default_factory=list)
    flagged: list[FlaggedRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _normalise_url(value: str) -> str:
    return value.rstrip("/")


def _records_sourced_from(
    verified_dir: Path, authority_id: str, url: str
) -> list[tuple[RecordKind, Any]]:
    records = load_verified(verified_dir, authority_id)
    target = _normalise_url(url)
    return [
        (kind, record)
        for kind in RECORD_KINDS
        for record in records.records(kind)
        if _normalise_url(str(record.source_url)) == target
    ]


def _demote(
    extracted_dir: Path,
    verified_dir: Path,
    authority_id: str,
    record_id: str,
    *,
    reason: str,
) -> bool:
    """Remove a record from the verified output and mark it needs_recheck.

    Returns ``False`` when the extracted file no longer has a matching record
    to mark (the verified copy is still removed either way).
    """
    verified = load_verified(verified_dir, authority_id)
    for kind in RECORD_KINDS:
        existing = verified.records(kind)
        filtered = [record for record in existing if record.id != record_id]
        if len(filtered) != len(existing):
            verified.set_records(kind, filtered)
    write_verified(verified_dir, verified)

    try:
        reject_record(extracted_dir, authority_id, record_id, reason=reason, reviewer="refresh")
    except ReviewError:
        return False
    return True


def refresh_registry(
    registry: Registry,
    *,
    settings: Settings | None = None,
    store: SnapshotStore | None = None,
    verified_dir: Path | None = None,
    extracted_dir: Path | None = None,
    kinds: Iterable[UrlKind] | None = None,
    authority_ids: Iterable[str] | None = None,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> RefreshReport:
    """Re-fetch every selected URL and flag verified records it invalidates."""
    resolved = settings or get_settings()
    snapshot_store = store or SnapshotStore(resolved.raw_dir)
    verified_root = verified_dir or resolved.verified_dir
    extracted_root = extracted_dir or resolved.extracted_dir

    selected = select_urls(registry, kinds, authority_ids)
    previous: dict[tuple[str, UrlKind, str], SnapshotMeta | None] = {
        (authority_id, url_kind, url): snapshot_store.latest(authority_id, url, url_kind)
        for authority_id, url_kind, url in selected
    }

    outcomes = snapshot_registry(
        registry,
        settings=resolved,
        kinds=kinds,
        authority_ids=authority_ids,
        store=snapshot_store,
        force=True,
        transport=transport,
        now=now,
    )

    report = RefreshReport(checked=len(outcomes))
    council_texts: dict[str, list[str]] = {}

    def texts_of(authority_id: str) -> list[str]:
        """Text of the latest snapshot of every registry page of one council."""
        if authority_id not in council_texts:
            council_texts[authority_id] = []
            name = registry.get(authority_id).name
            for _, url_kind, page_url in select_urls(registry, None, [authority_id]):
                meta = snapshot_store.latest(authority_id, page_url, url_kind)
                if meta is None:
                    continue
                try:
                    page = document_from_snapshot(snapshot_store, meta, authority_name=name)
                except ExtractionError:
                    continue
                council_texts[authority_id].append(page.text)
        return council_texts[authority_id]

    for (authority_id, url_kind, url), outcome in zip(selected, outcomes, strict=True):
        before = previous[(authority_id, url_kind, url)]
        after = outcome.meta
        if before is None or (before.sha256 == after.sha256 and before.ok == after.ok):
            continue

        text: str | None = None
        problem: str | None = None
        try:
            authority_name = registry.get(authority_id).name
            document = document_from_snapshot(snapshot_store, after, authority_name=authority_name)
            text = document.text
        except (ExtractionError, RegistryError) as exc:
            problem = str(exc)

        report.changed.append(
            ChangedUrl(
                authority_id=authority_id,
                kind=url_kind,
                url=url,
                previous_sha256=before.sha256,
                new_sha256=after.sha256,
                readable=text is not None,
                problem=problem,
            )
        )

        for record_kind, record in _records_sourced_from(verified_root, authority_id, url):
            if text is not None:
                results = apply_snippet_check(record, text)
                if not results[0].is_low_confidence and all(
                    # A room's capacity is often stated on its own page, not on
                    # the fees page the record comes from: any of the council's
                    # current pages may support it.
                    not result.is_low_confidence
                    or any(
                        check_snippet(result.snippet, other).found
                        for other in texts_of(authority_id)
                    )
                    for result in results[1:]
                ):
                    continue
                reason = f"source page changed; snippet no longer found on {url}"
            else:
                reason = f"source page changed and could not be re-read ({problem}): {url}"

            demoted = _demote(extracted_root, verified_root, authority_id, record.id, reason=reason)
            report.flagged.append(FlaggedRecord(authority_id, record_kind, record.id, reason))
            if not demoted:
                report.warnings.append(
                    f"'{record.id}' removed from verified output for '{authority_id}' but no "
                    "matching record was found in data/extracted/ to mark needs_recheck; it "
                    "will not reappear in `review list` until re-extracted"
                )

    return report
