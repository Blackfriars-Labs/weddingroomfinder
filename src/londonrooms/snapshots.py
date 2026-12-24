"""Phase 2: polite snapshots of every registry page.

Each fetch is stored under ``data/raw/<authority-id>/<YYYY-MM-DD>/`` with a JSON
sidecar next to the body. The sidecar is the evidence Phase 3 extracts from: URL,
final URL, fetch time, HTTP status, content type, SHA-256 and size.

A page that cannot be turned into extractable text (PDF, JavaScript shell, bot
challenge) is still snapshotted and reported as *manual handling*; it is never
silently skipped or extracted from. Re-running on the same day reuses the
snapshot unless ``force=True``. Failed fetches are recorded but retried on the
next run.
"""

from __future__ import annotations

import hashlib
import json
import plistlib
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from londonrooms.config import Settings, get_settings
from londonrooms.fetching import FetchResult, PoliteClient, looks_like_bot_challenge
from londonrooms.registry import Registry, UrlKind

#: Content types mapped to a sensible snapshot file extension.
_CONTENT_TYPE_EXTENSIONS = {
    "text/html": ".html",
    "application/xhtml+xml": ".xhtml",
    "text/plain": ".txt",
    "application/pdf": ".pdf",
}


@dataclass(frozen=True)
class SnapshotMeta:
    """Provenance for one stored page (or one failed attempt)."""

    authority_id: str
    kind: UrlKind
    url: str
    final_url: str | None
    fetched_at: str
    status_code: int | None
    content_type: str | None
    sha256: str | None
    size_bytes: int
    relative_path: str | None
    ok: bool
    error: str | None
    blocked_by_robots: bool
    blocked_by_bot_protection: bool
    needs_manual_handling: bool
    manual_reason: str | None
    #: True when a person saved the page from their own browser and it was
    #: imported (``londonrooms fetch-import``) rather than fetched by us.
    saved_by_hand: bool = False
    #: How the page was obtained, in words, for a hand-saved page.
    source_note: str | None = None

    @property
    def problem(self) -> str | None:
        """A short reason why this page is not usable as extractable text."""
        if self.blocked_by_robots:
            return "blocked by robots.txt"
        if self.error:
            return self.error
        if not self.ok:
            suffix = " (bot protection)" if self.blocked_by_bot_protection else ""
            return f"HTTP {self.status_code}{suffix}"
        return None


@dataclass(frozen=True)
class SnapshotOutcome:
    """The result of snapshotting one URL, including cache hits."""

    meta: SnapshotMeta
    cached: bool

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self.meta)
        payload["kind"] = self.meta.kind.value
        payload["cached"] = self.cached
        return payload


class SnapshotStore:
    """Reads and writes the ``data/raw`` snapshot tree."""

    def __init__(self, raw_dir: Path | str) -> None:
        self.raw_dir = Path(raw_dir)

    def directory(self, authority_id: str, day: str) -> Path:
        return self.raw_dir / authority_id / day

    def latest(
        self, authority_id: str, url: str, kind: UrlKind | None = None
    ) -> SnapshotMeta | None:
        """Newest snapshot metadata for ``url`` (and ``kind``), or ``None``."""
        root = self.raw_dir / authority_id
        if not root.is_dir():
            return None
        newest: SnapshotMeta | None = None
        for meta_path in root.glob("*/*.meta.json"):
            try:
                meta = _read_meta(meta_path)
            except (OSError, ValueError, TypeError, KeyError):
                continue
            if meta.url != url:
                continue
            if kind is not None and meta.kind != kind:
                continue
            if newest is None or meta.fetched_at > newest.fetched_at:
                newest = meta
        return newest

    def latest_of_kinds(
        self, authority_id: str, url: str, kinds: Iterable[UrlKind]
    ) -> SnapshotMeta | None:
        """Newest snapshot of ``url`` saved under any of ``kinds``.

        One page can be listed under several kinds (a council whose fees page is
        also its main page). A good copy saved under one kind must win over an
        older blocked copy saved under another.
        """
        found = [
            meta for kind in kinds if (meta := self.latest(authority_id, url, kind)) is not None
        ]
        return max(found, key=lambda meta: meta.fetched_at, default=None)


def snapshot_filename(kind: UrlKind, url: str, content_type: str | None) -> str:
    """Stable, human-readable filename for one URL's snapshot body."""
    parsed = urlparse(url)
    stem = parsed.path.strip("/") or "index"
    if parsed.query:
        stem = f"{stem}-{parsed.query}"
    stem = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:60] or "index"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:8]
    return f"{kind.value}-{stem}-{digest}{_extension_for(content_type)}"


def select_urls(
    registry: Registry,
    kinds: Iterable[UrlKind] | None = None,
    authority_ids: Iterable[str] | None = None,
) -> list[tuple[str, UrlKind, str]]:
    """Registry URLs filtered by kind and/or authority id."""
    wanted = set(authority_ids) if authority_ids is not None else None
    return [
        (authority_id, kind, url)
        for authority_id, kind, url in registry.urls(kinds)
        if wanted is None or authority_id in wanted
    ]


def snapshot_url(
    client: PoliteClient,
    store: SnapshotStore,
    *,
    authority_id: str,
    kind: UrlKind,
    url: str,
    now: datetime | None = None,
    force: bool = False,
) -> SnapshotOutcome:
    """Fetch and store one URL, or return today's cached snapshot."""
    moment = now or datetime.now(UTC)
    day = moment.astimezone(UTC).date().isoformat()
    previous = store.latest(authority_id, url, kind)
    if (
        not force
        and previous is not None
        and previous.fetched_at[:10] == day
        and _is_reusable(store, previous)
    ):
        return SnapshotOutcome(meta=previous, cached=True)

    result = client.get(url)
    meta = _store_result(store, authority_id, kind, url, result, moment)
    return SnapshotOutcome(meta=meta, cached=False)


def snapshot_registry(
    registry: Registry,
    *,
    settings: Settings | None = None,
    kinds: Iterable[UrlKind] | None = None,
    authority_ids: Iterable[str] | None = None,
    store: SnapshotStore | None = None,
    force: bool = False,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> list[SnapshotOutcome]:
    """Snapshot every selected registry URL politely."""
    resolved = settings or get_settings()
    snapshot_store = store or SnapshotStore(resolved.raw_dir)
    outcomes: list[SnapshotOutcome] = []
    with PoliteClient(resolved, transport=transport) as client:
        for authority_id, kind, url in select_urls(registry, kinds, authority_ids):
            outcomes.append(
                snapshot_url(
                    client,
                    snapshot_store,
                    authority_id=authority_id,
                    kind=kind,
                    url=url,
                    now=now,
                    force=force,
                )
            )
    return outcomes


# --------------------------------------------------------------------------- #
# Internals
# --------------------------------------------------------------------------- #


def _extension_for(content_type: str | None) -> str:
    media_type = (content_type or "").split(";")[0].strip().lower()
    return _CONTENT_TYPE_EXTENSIONS.get(media_type, ".bin")


def _is_reusable(store: SnapshotStore, meta: SnapshotMeta) -> bool:
    if not meta.ok or meta.relative_path is None:
        return False
    return (store.raw_dir / meta.relative_path).is_file()


def _store_result(
    store: SnapshotStore,
    authority_id: str,
    kind: UrlKind,
    url: str,
    result: FetchResult,
    moment: datetime,
) -> SnapshotMeta:
    day = moment.astimezone(UTC).date().isoformat()
    directory = store.directory(authority_id, day)
    directory.mkdir(parents=True, exist_ok=True)

    name = snapshot_filename(kind, url, result.content_type)
    relative_path: str | None = None
    digest: str | None = None
    size_bytes = 0

    if result.content is not None and (result.ok or result.content):
        _write_bytes(directory / name, result.content)
        digest = hashlib.sha256(result.content).hexdigest()
        size_bytes = len(result.content)
        relative_path = (Path(authority_id) / day / name).as_posix()

    meta = SnapshotMeta(
        authority_id=authority_id,
        kind=kind,
        url=url,
        final_url=result.final_url,
        fetched_at=moment.astimezone(UTC).isoformat(),
        status_code=result.status_code,
        content_type=result.content_type,
        sha256=digest,
        size_bytes=size_bytes,
        relative_path=relative_path,
        ok=result.ok,
        error=result.error,
        blocked_by_robots=result.blocked_by_robots,
        blocked_by_bot_protection=result.blocked_by_bot_protection,
        needs_manual_handling=result.needs_manual_handling,
        manual_reason=result.manual_reason,
    )
    payload = asdict(meta) | {"kind": kind.value}
    meta_json = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    _write_text(directory / f"{name}.meta.json", meta_json)
    return meta


class SavedPageError(ValueError):
    """A hand-saved page that cannot be imported."""


#: File extensions a hand-saved page may have, and the content type stored.
_SAVED_PAGE_TYPES = {".html": "text/html", ".htm": "text/html", ".pdf": "application/pdf"}


def read_saved_page(file: Path) -> tuple[bytes, str, str | None]:
    """The page body, its content type and a note on how it was unpacked.

    A Safari ``.webarchive`` keeps the page as Safari showed it (including
    content the site drew with JavaScript); its main HTML is taken out of
    the archive and stored, and the note says so.
    """
    suffix = file.suffix.lower()
    if suffix == ".webarchive":
        try:
            archive = plistlib.loads(file.read_bytes())
            main = archive["WebMainResource"]
            content = bytes(main["WebResourceData"])
            mime = str(main.get("WebResourceMIMEType") or "")
        except (plistlib.InvalidFileException, KeyError, TypeError, ValueError) as error:
            raise SavedPageError(f"{file.name} is not a readable Safari web archive") from error
        if not mime.startswith("text/html"):
            raise SavedPageError(f"{file.name} does not hold an HTML page ({mime or 'unknown'})")
        return content, "text/html", "the page's HTML was taken out of a Safari web archive"
    content_type = _SAVED_PAGE_TYPES.get(suffix)
    if content_type is None:
        raise SavedPageError(
            f"only .html, .htm, .webarchive or .pdf pages can be imported: {file.name}"
        )
    return file.read_bytes(), content_type, None


def canonical_url(html: str) -> str | None:
    """The page's own address: ``<link rel="canonical">``, else ``og:url``."""
    for tag in re.findall(r"<link\b[^>]*>", html, flags=re.IGNORECASE):
        if re.search(r"""rel\s*=\s*["']?canonical""", tag, flags=re.IGNORECASE):
            match = re.search(r"""href\s*=\s*["']([^"']+)""", tag, flags=re.IGNORECASE)
            if match:
                return match.group(1).strip()
    for tag in re.findall(r"<meta\b[^>]*>", html, flags=re.IGNORECASE):
        if re.search(r"""property\s*=\s*["']og:url["']""", tag, flags=re.IGNORECASE):
            match = re.search(r"""content\s*=\s*["']([^"']+)""", tag, flags=re.IGNORECASE)
            if match:
                return match.group(1).strip()
    return None


def import_saved_page(
    store: SnapshotStore,
    *,
    authority_id: str,
    kind: UrlKind,
    url: str,
    file: Path,
    saved_at: datetime,
    source_note: str,
) -> SnapshotMeta:
    """Store a page that a person saved from their own browser as a snapshot.

    The page is stored exactly as saved, dated when it was saved, and marked
    ``saved_by_hand`` so its provenance is never mistaken for our own fetch.
    A saved bot-check screen is refused: it is not the council's content.
    """
    content, content_type, unpacked = read_saved_page(file)
    if unpacked:
        source_note = f"{source_note.rstrip('.')}; {unpacked}."
    if not content:
        raise SavedPageError(f"the saved page is empty: {file.name}")
    if content_type == "text/html":
        text = content.decode("utf-8", errors="replace")
        if looks_like_bot_challenge(200, text):
            raise SavedPageError(
                f"{file.name} is a bot-check screen, not the council's page: "
                "save the page again once it has loaded"
            )
    result = FetchResult(
        url=url,
        final_url=url,
        status_code=200,
        content_type=content_type,
        text=content.decode("utf-8", errors="replace") if content_type == "text/html" else None,
        content=content,
    )
    meta = _store_result(store, authority_id, kind, url, result, saved_at)
    meta = replace(meta, saved_by_hand=True, source_note=source_note)
    directory = store.raw_dir / Path(meta.relative_path or "").parent
    name = Path(meta.relative_path or "").name
    payload = asdict(meta) | {"kind": kind.value}
    _write_text(
        directory / f"{name}.meta.json", json.dumps(payload, indent=2, sort_keys=True) + "\n"
    )
    return meta


def _read_meta(path: Path) -> SnapshotMeta:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"snapshot metadata must be a JSON object: {path}")
    payload["kind"] = UrlKind(payload["kind"])
    return SnapshotMeta(**payload)


def _write_bytes(path: Path, data: bytes) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def _write_text(path: Path, data: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(data, encoding="utf-8")
    temporary.replace(path)
