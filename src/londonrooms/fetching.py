"""Polite HTTP fetching (project rule 5).

One rate-limited client shared by the registry checker and (Phase 2) the
snapshot fetcher:

* a descriptive ``User-Agent`` containing contact details,
* at least ``settings.request_delay_seconds`` between requests to the *same*
  host,
* ``robots.txt`` honoured per host (fetched once per host and cached),
* redirects followed, errors returned as data rather than raised.

This module deliberately does not write anything to disk; snapshotting lives in
:mod:`londonrooms.snapshots` and is built on :class:`PoliteClient`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from londonrooms.config import Settings

#: Only these content types can be turned into text for extraction.
TEXTUAL_CONTENT_TYPES = (
    "text/html",
    "text/plain",
    "application/xhtml+xml",
    "application/pdf",
)

#: Strings that appear in anti-bot interstitial pages. A page containing one of
#: these is not the council's content and must never be extracted from.
BOT_CHALLENGE_MARKERS = (
    "pardon our interruption",
    "just a moment",
    "attention required! | cloudflare",
    "checking your browser",
    "enable javascript and cookies to continue",
    "please stand by, while we are checking your browser",
    "we're getting everything ready for you",
    "cf-browser-verification",
    "ddos protection by",
    "verifying you are human",
)

#: Strings that indicate a page whose real content is rendered by JavaScript.
JS_APP_MARKERS = (
    "the system is loading",
    "please enable javascript",
    "you need to enable javascript",
    "javascript is disabled",
)


#: The most one download may hold, unpacked. The largest council PDF saved so
#: far is 13 MB; anything past this is a fault or an attack, not a fees page.
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024


@dataclass(frozen=True)
class FetchResult:
    """The outcome of one polite GET. Errors are values, never exceptions."""

    url: str
    final_url: str | None = None
    status_code: int | None = None
    content_type: str | None = None
    text: str | None = None
    #: Raw response body. Kept for every content type so snapshots can store
    #: PDFs and other binaries that have no decoded ``text``.
    content: bytes | None = None
    error: str | None = None
    blocked_by_robots: bool = False
    blocked_by_bot_protection: bool = False

    @property
    def ok(self) -> bool:
        return (
            self.error is None
            and not self.blocked_by_robots
            and self.status_code is not None
            and 200 <= self.status_code < 300
        )

    @property
    def is_pdf(self) -> bool:
        return (self.content_type or "").startswith("application/pdf")

    @property
    def manual_reason(self) -> str | None:
        """Why this page cannot be turned into extractable text, if it cannot."""
        if self.blocked_by_bot_protection:
            return "bot protection"
        if not self.ok:
            return None
        content_type = self.content_type or ""
        if self.is_pdf:
            return "PDF needs manual handling"
        if not any(content_type.startswith(t) for t in TEXTUAL_CONTENT_TYPES):
            return f"unsupported content type {content_type or 'unknown'}"
        if self.text is not None and contains_marker(self.text, JS_APP_MARKERS):
            return "JavaScript-rendered page"
        return None

    @property
    def needs_manual_handling(self) -> bool:
        """True when the page cannot be turned into extractable text as served."""
        if self.blocked_by_bot_protection:
            return True
        if not self.ok:
            return False
        return self.manual_reason is not None


def contains_marker(text: str, markers: tuple[str, ...]) -> bool:
    """True when ``text`` contains any of ``markers`` (case-insensitive)."""
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


def looks_like_bot_challenge(status_code: int | None, text: str | None) -> bool:
    """True for an anti-bot interstitial.

    Checked by content first, then by status: a ``403`` with a tiny body is a
    block, whereas a ``403`` carrying the council's own content is not.
    """
    if text and contains_marker(text, BOT_CHALLENGE_MARKERS):
        return True
    return status_code == 403 and (text is None or len(text) < 20_000)


def _read_up_to(response: httpx.Response, limit: int) -> bytes | None:
    """The unpacked body, or None as soon as it passes ``limit``. Counted as it
    arrives: a size the server states can be missing or untrue."""
    body = bytearray()
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)


def _decoded(response: httpx.Response, content: bytes) -> str:
    """``content`` as text, in the character set the response states."""
    headers = {"content-type": response.headers.get("content-type", "")}
    return httpx.Response(response.status_code, headers=headers, content=content).text


class PoliteClient:
    """Rate-limited, robots-respecting HTTP client."""

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self._last_request_at: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}
        self._client = httpx.Client(
            headers={
                "User-Agent": settings.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-GB,en;q=0.9",
            },
            follow_redirects=True,
            timeout=settings.request_timeout_seconds,
            transport=transport,
        )

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- robots ------------------------------------------------------------
    def robots_allows(self, url: str) -> bool:
        """Return True when ``robots.txt`` permits fetching ``url``.

        A missing or unreadable ``robots.txt`` is treated as permission, which
        matches the robots exclusion standard.
        """
        parts = urlparse(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self._robots[origin] = self._load_robots(origin)
        parser = self._robots[origin]
        if parser is None:
            return True
        return parser.can_fetch(self.settings.user_agent, url)

    def _load_robots(self, origin: str) -> RobotFileParser | None:
        robots_url = f"{origin}/robots.txt"
        result = self._request(robots_url)
        if not result.ok or not result.text:
            return None
        parser = RobotFileParser()
        parser.parse(result.text.splitlines())
        return parser

    # -- fetching ----------------------------------------------------------
    def _wait_for_host(self, host: str) -> None:
        delay = self.settings.request_delay_seconds
        last = self._last_request_at.get(host)
        if last is not None:
            remaining = delay - (time.monotonic() - last)
            if remaining > 0:
                time.sleep(remaining)
        self._last_request_at[host] = time.monotonic()

    def _request(self, url: str) -> FetchResult:
        host = urlparse(url).netloc
        self._wait_for_host(host)
        try:
            with self._client.stream("GET", url) as response:
                content = _read_up_to(response, MAX_DOWNLOAD_BYTES)
        except httpx.HTTPError as exc:
            return FetchResult(url=url, error=f"{type(exc).__name__}: {exc}")
        if content is None:
            return FetchResult(
                url=url,
                final_url=str(response.url),
                status_code=response.status_code,
                error=f"too large (over {MAX_DOWNLOAD_BYTES:,} bytes)",
            )
        raw_content_type = response.headers.get("content-type", "").split(";")[0].strip()
        content_type: str | None = raw_content_type or None
        is_textual = content_type is not None and any(
            content_type.startswith(t) for t in TEXTUAL_CONTENT_TYPES
        )
        text = (
            _decoded(response, content)
            if is_textual
            and content_type is not None
            and not content_type.startswith("application/pdf")
            else None
        )
        return FetchResult(
            url=url,
            final_url=str(response.url),
            status_code=response.status_code,
            content_type=content_type,
            text=text,
            content=content,
            blocked_by_bot_protection=looks_like_bot_challenge(response.status_code, text),
        )

    def get(self, url: str, *, respect_robots: bool = True) -> FetchResult:
        """Fetch ``url`` politely, returning a :class:`FetchResult`."""
        if respect_robots and not self.robots_allows(url):
            return FetchResult(url=url, blocked_by_robots=True, error="blocked by robots.txt")
        return self._request(url)
