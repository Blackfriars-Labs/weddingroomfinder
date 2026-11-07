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
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from londonrooms.config import Settings, get_settings
from londonrooms.fetching import FetchResult, PoliteClient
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
