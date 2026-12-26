"""Tests for the polite HTTP layer: rate limiting, robots.txt, classification."""

from __future__ import annotations

import gzip
from collections.abc import Iterator

import httpx
import pytest

from londonrooms.config import Settings
from londonrooms.fetching import PoliteClient
from londonrooms.models import Authority
from londonrooms.registry import Registry, UrlKind, check_registry


@pytest.fixture
def settings() -> Settings:
    return Settings(
        user_agent="LondonCeremonyRoomCompare/0.1 (+https://example.org/contact)",
        request_delay_seconds=2.0,
        request_timeout_seconds=5.0,
    )


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nDisallow: /private\n", request=request)
    if path == "/private/fees":
        return httpx.Response(200, text="Monday to Thursday £180", request=request)
    if path == "/fees":
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><body>Ceremony fees Monday to Thursday £180</body></html>",
            request=request,
        )
    if path == "/pdf":
        return httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=b"%PDF-1.4 fake",
            request=request,
        )
    if path == "/js":
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body>The system is loading. Please wait.</body></html>",
            request=request,
        )
    if path == "/redirect":
        return httpx.Response(302, headers={"location": "/fees"}, request=request)
    return httpx.Response(404, request=request)


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr("londonrooms.fetching.time.sleep", recorded.append)
    return recorded


def _client(settings: Settings) -> PoliteClient:
    return PoliteClient(settings, transport=httpx.MockTransport(_handler))


def test_html_page_is_fetched_as_text(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/fees")
    assert result.ok
    assert result.status_code == 200
    assert "Ceremony fees" in (result.text or "")
    assert not result.needs_manual_handling


def test_rate_limit_waits_between_same_host_requests(
    settings: Settings, sleeps: list[float]
) -> None:
    with _client(settings) as client:
        client.get("https://example.org/fees")
        client.get("https://example.org/other")
    # Three requests to the host: robots.txt, fees, other (robots.txt is cached).
    # Two gaps, each roughly the configured delay and never more.
    assert len(sleeps) == 2
    assert all(1.9 < slept <= 2.0 for slept in sleeps)


def test_robots_txt_is_fetched_once_per_host(settings: Settings) -> None:
    seen: list[str] = []

    def counting_handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return _handler(request)

    with PoliteClient(settings, transport=httpx.MockTransport(counting_handler)) as client:
        client.get("https://example.org/fees")
        client.get("https://example.org/other")
    assert seen.count("/robots.txt") == 1


def test_no_request_waits_longer_than_the_configured_delay(
    settings: Settings, sleeps: list[float]
) -> None:
    with _client(settings) as client:
        client.get("https://example.org/fees")
    assert all(slept <= settings.request_delay_seconds for slept in sleeps)


def test_robots_disallow_blocks_the_request(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/private/fees")
    assert result.blocked_by_robots
    assert not result.ok
    assert result.text is None


def test_robots_allow_still_fetches(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/fees")
    assert result.ok


def test_robots_can_be_bypassed_explicitly(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/private/fees", respect_robots=False)
    assert result.ok


def test_missing_robots_txt_is_treated_as_permission(
    settings: Settings, sleeps: list[float]
) -> None:
    with _client(settings) as client:
        # /robots.txt is only served for example.org; other hosts 404 it.
        result = client.get("https://other.example.net/fees")
    assert result.ok


def test_pdf_needs_manual_handling(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/pdf")
    assert result.ok
    assert result.is_pdf
    assert result.needs_manual_handling
    assert result.text is None
    # The raw body is kept for snapshots even though it has no decoded text.
    assert result.content == b"%PDF-1.4 fake"


def test_javascript_app_needs_manual_handling(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/js")
    assert result.ok
    assert result.needs_manual_handling


def test_404_is_not_ok(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/missing")
    assert result.status_code == 404
    assert not result.ok


def test_redirects_are_followed_and_final_url_recorded(
    settings: Settings, sleeps: list[float]
) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/redirect")
    assert result.ok
    assert result.final_url == "https://example.org/fees"


def test_transport_errors_are_returned_not_raised(settings: Settings) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no such host", request=request)

    client = PoliteClient(settings, transport=httpx.MockTransport(boom))
    with client:
        result = client.get("https://nope.example.org/fees")
    assert not result.ok
    assert result.error is not None
    assert "ConnectError" in result.error


def test_check_registry_reports_relevance_and_problems(
    settings: Settings, sleeps: list[float]
) -> None:
    authority = Authority(
        id="test-council",
        name="Test Council",
        fees_page_urls=["https://example.org/fees", "https://example.org/missing"],
    )
    registry = Registry([authority])
    checks = check_registry(registry, settings=settings, transport=httpx.MockTransport(_handler))
    by_url = {check.url: check for check in checks}
    good = by_url["https://example.org/fees"]
    bad = by_url["https://example.org/missing"]
    assert good.passed
    assert good.relevant is True
    assert "ceremony" in good.matched_keywords
    assert not bad.passed
    assert bad.problem == "HTTP 404"


def test_check_registry_can_filter_kinds(settings: Settings, sleeps: list[float]) -> None:
    authority = Authority(
        id="test-council",
        name="Test Council",
        registration_service_url="https://example.org/fees",
        fees_page_urls=["https://example.org/pdf"],
    )
    registry = Registry([authority])
    checks = check_registry(
        registry,
        settings=settings,
        kinds=[UrlKind.FEES_PAGE],
        transport=httpx.MockTransport(_handler),
    )
    assert [check.kind for check in checks] == [UrlKind.FEES_PAGE]


# --------------------------------------------------------------------------- #
# Bot protection and JavaScript pages must be reported, never extracted from
# --------------------------------------------------------------------------- #


def _bot_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/robots.txt":
        return httpx.Response(404, request=request)
    if request.url.path == "/interstitial":
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body>Pardon Our Interruption. "
            "As you were browsing something about your browser made us think you "
            "were a bot.</body></html>",
            request=request,
        )
    if request.url.path == "/forbidden":
        return httpx.Response(
            403,
            headers={"content-type": "text/html"},
            text="<html>Forbidden</html>",
            request=request,
        )
    return httpx.Response(200, text="<html>Ceremony fees</html>", request=request)


def test_bot_interstitial_is_flagged_as_needing_manual_handling(settings: Settings) -> None:
    with PoliteClient(settings, transport=httpx.MockTransport(_bot_handler)) as client:
        result = client.get("https://example.org/interstitial")
    assert result.blocked_by_bot_protection
    assert result.needs_manual_handling
    assert result.manual_reason == "bot protection"


def test_403_is_flagged_as_bot_protection(settings: Settings) -> None:
    with PoliteClient(settings, transport=httpx.MockTransport(_bot_handler)) as client:
        result = client.get("https://example.org/forbidden")
    assert result.blocked_by_bot_protection
    assert not result.ok
    assert result.needs_manual_handling


def test_bot_protected_link_is_manual_handling_not_a_hard_failure(
    settings: Settings, sleeps: list[float]
) -> None:
    authority = Authority(
        id="test-council",
        name="Test Council",
        fees_page_urls=["https://example.org/interstitial"],
    )
    checks = check_registry(
        Registry([authority]), settings=settings, transport=httpx.MockTransport(_bot_handler)
    )
    check = checks[0]
    assert check.blocked_by_bot_protection
    assert check.needs_manual_handling
    assert check.manual_reason == "bot protection"


def test_pdf_link_reports_a_reason(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/pdf")
    assert result.manual_reason == "PDF needs manual handling"


def test_javascript_page_reports_a_reason(settings: Settings, sleeps: list[float]) -> None:
    with _client(settings) as client:
        result = client.get("https://example.org/js")
    assert result.manual_reason == "JavaScript-rendered page"


def test_default_user_agent_is_browser_compatible_and_identifiable() -> None:
    """Several council WAFs 404 unknown agents, so the default must look like a
    browser while still naming the project and giving a contact email or URL.

    ``_env_file=None`` keeps the assertion on the committed default rather than
    on whatever contact address a developer has in their local ``.env``.
    """
    agent = Settings(_env_file=None).user_agent
    assert agent.startswith("Mozilla/5.0 (compatible;")
    assert "LondonCeremonyRoomCompare" in agent
    assert "+http" in agent or "@" in agent


# --------------------------------------------------------------------------- #
# Download size: a huge or endless reply is dropped, never held in memory
# --------------------------------------------------------------------------- #


def test_a_download_past_the_limit_stops_early(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("londonrooms.fetching.MAX_DOWNLOAD_BYTES", 1000)
    sent = 0

    def endless() -> Iterator[bytes]:
        nonlocal sent
        while True:
            sent += 100
            yield b"x" * 100

    def handler(request: httpx.Request) -> httpx.Response:
        # No content-length: the size is known only by counting.
        return httpx.Response(200, headers={"content-type": "text/html"}, content=endless())

    with PoliteClient(settings, transport=httpx.MockTransport(handler)) as client:
        result = client.get("https://example.org/fees", respect_robots=False)
    assert not result.ok
    assert result.error == "too large (over 1,000 bytes)"
    assert result.content is None and result.text is None
    assert sent <= 1200


def test_a_small_packed_file_that_unpacks_huge_is_dropped(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("londonrooms.fetching.MAX_DOWNLOAD_BYTES", 10_000)
    packed = gzip.compress(b"x" * 1_000_000)
    assert len(packed) < 10_000

    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": "text/html", "content-encoding": "gzip"}
        return httpx.Response(200, headers=headers, content=packed)

    with PoliteClient(settings, transport=httpx.MockTransport(handler)) as client:
        result = client.get("https://example.org/fees", respect_robots=False)
    assert not result.ok and result.content is None


def test_packed_pages_and_other_character_sets_still_read_right(settings: Settings) -> None:
    page = "Monday £180".encode("latin-1")

    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": "text/html; charset=iso-8859-1", "content-encoding": "gzip"}
        return httpx.Response(200, headers=headers, content=gzip.compress(page))

    with PoliteClient(settings, transport=httpx.MockTransport(handler)) as client:
        result = client.get("https://example.org/fees", respect_robots=False)
    assert result.ok
    assert result.text == "Monday £180"
    assert result.content == page
