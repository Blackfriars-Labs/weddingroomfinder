"""Extraction without an Anthropic API key: Claude Code answers instead.

The Anthropic API is billed separately from a Claude subscription, so calling
it from :class:`londonrooms.extraction.AnthropicPageExtractor` costs money per
token regardless of a Pro/Max plan. This module is an alternative
:class:`londonrooms.extraction.PageExtractor` that gets the same per-page
``emit_records`` answer from a person working with Claude Code instead
(covered by a subscription, not metered API billing):

1. ``londonrooms extract-prepare`` writes one self-contained request file per
   page under ``data/extract_inbox/`` — the exact system prompt, user prompt
   (page text included) and JSON Schema Phase 3 would have sent to the API.
2. Claude Code reads a request file and writes the matching response file
   with the same shape the model's tool call would have returned.
3. ``londonrooms extract`` (with no API key configured) uses
   :class:`InboxPageExtractor` to read that response back in, and the rest of
   the pipeline — record building, id generation, snippet verification,
   merging — runs exactly as it does for a live API call. Nothing here
   bypasses the validation Phase 3 already does; it only changes who writes
   the raw draft.

A page with no response yet raises :class:`londonrooms.extraction.ExtractionError`,
which ``extract_registry`` already turns into a per-page warning rather than
failing the whole run.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from londonrooms.config import Settings, get_settings
from londonrooms.extraction import (
    SYSTEM_PROMPT,
    TOOL_DEFINITION,
    ExtractionError,
    ExtractionResult,
    ExtractionUsage,
    PageDocument,
    PageExtraction,
    document_from_snapshot,
    is_pdf_snapshot,
    user_prompt,
)
from londonrooms.registry import Registry, UrlKind
from londonrooms.snapshots import SnapshotStore, select_urls

PrepareStatus = Literal[
    "queued", "already_answered", "no_snapshot", "manual_handling", "unreadable"
]


def request_id(authority_id: str, url: str) -> str:
    """Stable filename stem for one authority+URL's request/response pair."""
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    return f"{authority_id}-{digest}"


def request_path(inbox_dir: Path, authority_id: str, url: str) -> Path:
    return inbox_dir / f"{request_id(authority_id, url)}.request.json"


def response_path(inbox_dir: Path, authority_id: str, url: str) -> Path:
    return inbox_dir / f"{request_id(authority_id, url)}.response.json"


@dataclass
class PrepareOutcome:
    authority_id: str
    url: str
    kind: UrlKind
    status: PrepareStatus
    request_path: Path | None = None
    detail: str | None = None


def _write_request(inbox_dir: Path, document: PageDocument, text: str) -> Path:
    payload = {
        "authority_id": document.authority_id,
        "authority_name": document.authority_name,
        "kind": document.kind.value,
        "url": document.url,
        "fetched_at": document.fetched_at.isoformat(),
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt": user_prompt(document, text),
        "response_schema": TOOL_DEFINITION["input_schema"],
        "instructions": (
            "Read system_prompt and user_prompt, follow them exactly, and write a JSON "
            "object matching response_schema to the sibling '*.response.json' file "
            "(same stem, suffix .response.json instead of .request.json)."
        ),
    }
    inbox_dir.mkdir(parents=True, exist_ok=True)
    path = inbox_dir / f"{request_id(document.authority_id, document.url)}.request.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def prepare_registry(
    registry: Registry,
    *,
    settings: Settings | None = None,
    store: SnapshotStore | None = None,
    inbox_dir: Path | None = None,
    kinds: Iterable[UrlKind] | None = None,
    authority_ids: Iterable[str] | None = None,
    limit: int | None = None,
    force: bool = False,
) -> list[PrepareOutcome]:
    """Write one request file per page still awaiting a response.

    With ``force=True``, a request is rewritten even when a response already
    exists (for example after a prompt or page-data change, such as adding
    image candidates) — the existing response file is never touched, so a
    forced rewrite cannot by itself un-answer anything already answered.
    """
    resolved = settings or get_settings()
    snapshot_store = store or SnapshotStore(resolved.raw_dir)
    inbox = inbox_dir or resolved.extract_inbox_dir
    wanted = set(authority_ids) if authority_ids is not None else None

    outcomes: list[PrepareOutcome] = []
    queued = 0
    for authority in registry.authorities:
        if wanted is not None and authority.id not in wanted:
            continue

        kinds_by_url: dict[str, list[UrlKind]] = {}
        for _authority_id, kind, url in select_urls(registry, kinds, [authority.id]):
            known = kinds_by_url.setdefault(url, [])
            if kind not in known:
                known.append(kind)

        for url, candidates in kinds_by_url.items():
            representative_kind = candidates[0]
            already_answered = response_path(inbox, authority.id, url).exists()
            if already_answered and not force:
                outcomes.append(
                    PrepareOutcome(authority.id, url, representative_kind, "already_answered")
                )
                continue
            if limit is not None and queued >= limit:
                continue

            meta = None
            for candidate in candidates:
                meta = snapshot_store.latest(authority.id, url, candidate)
                if meta is not None:
                    break
            if meta is None:
                outcomes.append(
                    PrepareOutcome(authority.id, url, representative_kind, "no_snapshot")
                )
                continue
            if meta.needs_manual_handling and not is_pdf_snapshot(meta):
                outcomes.append(
                    PrepareOutcome(
                        authority.id,
                        url,
                        representative_kind,
                        "manual_handling",
                        detail=meta.manual_reason,
                    )
                )
                continue

            try:
                document = document_from_snapshot(
                    snapshot_store, meta, authority_name=authority.name
                )
            except ExtractionError as exc:
                outcomes.append(
                    PrepareOutcome(
                        authority.id, url, representative_kind, "unreadable", detail=str(exc)
                    )
                )
                continue

            text = document.text[: resolved.extraction_max_page_chars]
            written = _write_request(inbox, document, text)
            outcomes.append(
                PrepareOutcome(authority.id, url, representative_kind, "queued", written)
            )
            queued += 1

    return outcomes


def pending_requests(inbox_dir: Path) -> list[Path]:
    """Request files that have no matching response yet."""
    return sorted(
        request
        for request in inbox_dir.glob("*.request.json")
        if not request.with_name(request.name.replace(".request.json", ".response.json")).exists()
    )


class InboxPageExtractor:
    """Reads a Claude-Code-written response file instead of calling the API."""

    def __init__(self, inbox_dir: Path) -> None:
        self._inbox_dir = inbox_dir

    def extract(self, document: PageDocument) -> ExtractionResult:
        path = response_path(self._inbox_dir, document.authority_id, document.url)
        if not path.exists():
            raise ExtractionError(
                f"no extract-inbox response yet for {document.url}; run "
                "`londonrooms extract-prepare`, answer "
                f"{request_id(document.authority_id, document.url)}.request.json with Claude "
                "Code, then re-run extract"
            )
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ExtractionError(f"invalid response JSON for {document.url}: {exc}") from exc
        try:
            page = PageExtraction.model_validate(payload)
        except ValidationError as exc:
            raise ExtractionError(f"response for {document.url} is invalid: {exc}") from exc

        return ExtractionResult(page=page, usage=ExtractionUsage(), truncated=False)
