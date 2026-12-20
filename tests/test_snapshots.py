"""Tests for Phase 2 snapshots: caching, evidence files, manual handling."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from londonrooms.cli import app
from londonrooms.config import Settings
from londonrooms.models import Authority
from londonrooms.registry import Registry, UrlKind
from londonrooms.snapshots import (
    SnapshotMeta,
    SnapshotOutcome,
    SnapshotStore,
    select_urls,
    snapshot_filename,
    snapshot_registry,
)

FIXED = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
FEES_HTML = "<html><body>Ceremony fees Monday to Thursday £180</body></html>"
FEES_BYTES = FEES_HTML.encode("utf-8")
PDF_BYTES = b"%PDF-1.4 fake"
JS_HTML = "<html><body>The system is loading. Please wait.</body></html>"

Handler = Callable[[httpx.Request], httpx.Response]


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/robots.txt":
        return httpx.Response(404, request=request)
    if path == "/fees":
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=FEES_BYTES,
            request=request,
        )
    if path == "/pdf":
        return httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=PDF_BYTES,
            request=request,
        )
    if path == "/js":
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=JS_HTML,
            request=request,
        )
    return httpx.Response(404, request=request)


@pytest.fixture(autouse=True)
def _no_rate_limit_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("londonrooms.fetching.time.sleep", lambda _seconds: None)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        user_agent="LondonCeremonyRoomCompare/0.1 (+https://example.org/contact)",
        request_delay_seconds=2.0,
        request_timeout_seconds=5.0,
    )


@pytest.fixture
def registry() -> Registry:
    authority = Authority(
        id="test-council",
        name="Test Council",
        registration_service_url="https://example.org/fees",
        fees_page_urls=[
            "https://example.org/fees",
            "https://example.org/pdf",
            "https://example.org/missing",
        ],
        booking_page_urls=["https://example.org/js"],
    )
    return Registry([authority])


@pytest.fixture
def good_registry() -> Registry:
    authority = Authority(
        id="test-council",
        name="Test Council",
        registration_service_url="https://example.org/fees",
        fees_page_urls=["https://example.org/pdf"],
        booking_page_urls=["https://example.org/js"],
    )
    return Registry([authority])


def _run(
    registry: Registry,
    settings: Settings,
    raw_dir: Path,
    *,
    now: datetime = FIXED,
    force: bool = False,
    handler: Handler = _handler,
) -> list[SnapshotOutcome]:
    return snapshot_registry(
        registry,
        settings=settings,
        store=SnapshotStore(raw_dir),
        transport=httpx.MockTransport(handler),
        now=now,
        force=force,
    )


def _find(
    outcomes: list[SnapshotOutcome], url: str, kind: UrlKind | None = None
) -> SnapshotOutcome:
    matches = [
        outcome
        for outcome in outcomes
        if outcome.meta.url == url and (kind is None or outcome.meta.kind == kind)
    ]
    assert len(matches) == 1, f"expected one outcome for {url}, got {len(matches)}"
    return matches[0]


# --------------------------------------------------------------------------- #
# Evidence files
# --------------------------------------------------------------------------- #


def test_snapshot_writes_body_sidecar_and_provenance(
    tmp_path: Path, registry: Registry, settings: Settings
) -> None:
    raw = tmp_path / "raw"
    outcomes = _run(registry, settings, raw)

    assert len(outcomes) == 5
    outcome = _find(outcomes, "https://example.org/fees", UrlKind.FEES_PAGE)
    meta = outcome.meta
    assert not outcome.cached
    assert meta.ok
    assert meta.status_code == 200
    assert meta.content_type == "text/html"
    assert meta.sha256 == hashlib.sha256(FEES_BYTES).hexdigest()
    assert meta.size_bytes == len(FEES_BYTES)
    assert meta.relative_path is not None

    body = raw / meta.relative_path
    assert body.read_bytes() == FEES_BYTES
    sidecar = body.with_name(body.name + ".meta.json")
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["url"] == "https://example.org/fees"
    assert saved["kind"] == "fees_page"
    assert saved["sha256"] == meta.sha256
    assert saved["fetched_at"] == FIXED.isoformat()


def test_pdf_and_javascript_are_saved_but_flagged(
    tmp_path: Path, registry: Registry, settings: Settings
) -> None:
    raw = tmp_path / "raw"
    outcomes = _run(registry, settings, raw)

    pdf = _find(outcomes, "https://example.org/pdf").meta
    assert pdf.ok
    assert pdf.needs_manual_handling
    assert pdf.manual_reason == "PDF needs manual handling"
    assert pdf.relative_path is not None
    assert pdf.relative_path.endswith(".pdf")
    assert (raw / pdf.relative_path).read_bytes() == PDF_BYTES

    javascript = _find(outcomes, "https://example.org/js").meta
    assert javascript.needs_manual_handling
    assert javascript.manual_reason == "JavaScript-rendered page"
    assert javascript.relative_path is not None
    assert javascript.relative_path.endswith(".html")


def test_failed_fetch_is_recorded_without_a_body(
    tmp_path: Path, registry: Registry, settings: Settings
) -> None:
    raw = tmp_path / "raw"
    outcomes = _run(registry, settings, raw)

    missing = _find(outcomes, "https://example.org/missing").meta
    assert not missing.ok
    assert missing.problem == "HTTP 404"
    assert missing.relative_path is None
    assert missing.sha256 is None
    assert missing.size_bytes == 0

    day_dir = raw / "test-council" / "2026-11-07"
    assert len(list(day_dir.glob("*missing*.meta.json"))) == 1


def test_robots_disallowed_page_is_recorded_as_blocked(tmp_path: Path, settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text="User-agent: *\nDisallow: /private\n",
                request=request,
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=FEES_BYTES,
            request=request,
        )

    authority = Authority(
        id="blocked-council",
        name="Blocked Council",
        fees_page_urls=["https://example.org/private/fees"],
    )
    outcomes = _run(Registry([authority]), settings, tmp_path / "raw", handler=handler)
    meta = outcomes[0].meta
    assert meta.blocked_by_robots
    assert not meta.ok
    assert meta.problem == "blocked by robots.txt"
    assert meta.relative_path is None


# --------------------------------------------------------------------------- #
# Caching
# --------------------------------------------------------------------------- #


def test_same_day_second_run_is_served_from_cache(
    tmp_path: Path, good_registry: Registry, settings: Settings
) -> None:
    raw = tmp_path / "raw"
    first = _run(good_registry, settings, raw)

    seen: list[str] = []

    def counting(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return _handler(request)

    second = _run(good_registry, settings, raw, handler=counting)
    assert all(outcome.cached for outcome in second)
    assert seen == []
    assert [outcome.meta.fetched_at for outcome in second] == [
        outcome.meta.fetched_at for outcome in first
    ]


def test_force_refetches_even_on_the_same_day(
    tmp_path: Path, good_registry: Registry, settings: Settings
) -> None:
    raw = tmp_path / "raw"
    _run(good_registry, settings, raw)

    seen: list[str] = []

    def counting(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return _handler(request)

    forced = _run(good_registry, settings, raw, force=True, handler=counting)
    assert all(not outcome.cached for outcome in forced)
    assert "/fees" in seen
    assert "/pdf" in seen
    assert "/js" in seen


def test_a_new_day_creates_a_fresh_snapshot(
    tmp_path: Path, good_registry: Registry, settings: Settings
) -> None:
    raw = tmp_path / "raw"
    _run(good_registry, settings, raw)
    next_day = _run(good_registry, settings, raw, now=FIXED + timedelta(days=1))
    assert all(not outcome.cached for outcome in next_day)
    assert (raw / "test-council" / "2026-11-08").is_dir()
    assert (raw / "test-council" / "2026-11-07").is_dir()


def test_failed_fetch_is_retried_on_the_same_day(
    tmp_path: Path, registry: Registry, settings: Settings
) -> None:
    raw = tmp_path / "raw"
    _run(registry, settings, raw)

    seen: list[str] = []

    def counting(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return _handler(request)

    second = _run(registry, settings, raw, handler=counting)
    assert not _find(second, "https://example.org/missing").cached
    assert "/missing" in seen


def test_latest_returns_the_newest_snapshot(
    tmp_path: Path, good_registry: Registry, settings: Settings
) -> None:
    store = SnapshotStore(tmp_path / "raw")
    _run(good_registry, settings, tmp_path / "raw")
    _run(good_registry, settings, tmp_path / "raw", now=FIXED + timedelta(days=1))

    latest = store.latest("test-council", "https://example.org/pdf", UrlKind.FEES_PAGE)
    assert latest is not None
    assert latest.fetched_at.startswith("2026-11-08")


# --------------------------------------------------------------------------- #
# Selection and filenames
# --------------------------------------------------------------------------- #


def test_select_urls_filters_by_kind_and_authority(registry: Registry) -> None:
    assert len(select_urls(registry)) == 5

    fees = select_urls(registry, kinds=[UrlKind.FEES_PAGE])
    assert {kind for _, kind, _ in fees} == {UrlKind.FEES_PAGE}
    assert select_urls(registry, authority_ids=["other"]) == []


def test_snapshot_filename_is_stable_and_url_specific() -> None:
    first = snapshot_filename(
        UrlKind.FEES_PAGE, "https://example.org/a/b?x=1", "text/html; charset=utf-8"
    )
    assert first == snapshot_filename(UrlKind.FEES_PAGE, "https://example.org/a/b?x=1", "text/html")
    assert first.startswith("fees_page-a-b-x-1-")
    assert first.endswith(".html")

    other = snapshot_filename(UrlKind.FEES_PAGE, "https://example.org/a/c", "text/html")
    assert first != other
    pdf = snapshot_filename(UrlKind.FEES_PAGE, "https://example.org/x", "application/pdf")
    assert pdf.endswith(".pdf")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _meta(**overrides: object) -> SnapshotMeta:
    values: dict[str, object] = {
        "authority_id": "test-council",
        "kind": UrlKind.FEES_PAGE,
        "url": "https://example.org/fees",
        "final_url": "https://example.org/fees",
        "fetched_at": FIXED.isoformat(),
        "status_code": 200,
        "content_type": "text/html",
        "sha256": "abc123",
        "size_bytes": 10,
        "relative_path": "test-council/2026-11-07/fees.html",
        "ok": True,
        "error": None,
        "blocked_by_robots": False,
        "blocked_by_bot_protection": False,
        "needs_manual_handling": False,
        "manual_reason": None,
    }
    values.update(overrides)
    return SnapshotMeta(**values)  # type: ignore[arg-type]


def _write_one_authority_registry(tmp_path: Path) -> Path:
    path = tmp_path / "authorities.yaml"
    path.write_text(
        "- id: test-council\n"
        "  name: Test Council\n"
        "  fees_page_urls:\n"
        "    - https://example.org/fees\n",
        encoding="utf-8",
    )
    return path


def test_cli_fetch_writes_a_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    outcome = SnapshotOutcome(meta=_meta(), cached=False)
    monkeypatch.setattr("londonrooms.cli.snapshot_registry", lambda *args, **kwargs: [outcome])

    report = tmp_path / "report.json"
    result = CliRunner().invoke(
        app,
        [
            "fetch",
            "--path",
            str(registry_path),
            "--out",
            str(tmp_path / "raw"),
            "--report",
            str(report),
        ],
    )
    assert result.exit_code == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["totals"] == {
        "checked": 1,
        "fetched": 1,
        "cached": 0,
        "failed": 0,
        "manual": 0,
    }
    assert payload["snapshots"][0]["url"] == "https://example.org/fees"


def test_cli_fetch_exits_non_zero_on_a_hard_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    broken = SnapshotOutcome(
        meta=_meta(ok=False, status_code=404, sha256=None, relative_path=None, size_bytes=0),
        cached=False,
    )
    monkeypatch.setattr("londonrooms.cli.snapshot_registry", lambda *args, **kwargs: [broken])

    result = CliRunner().invoke(
        app,
        ["fetch", "--path", str(registry_path), "--out", str(tmp_path / "raw")],
    )
    assert result.exit_code == 1


def test_cli_fetch_rejects_an_unknown_authority(tmp_path: Path) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    result = CliRunner().invoke(
        app,
        [
            "fetch",
            "--path",
            str(registry_path),
            "--out",
            str(tmp_path / "raw"),
            "--authority",
            "nope",
        ],
    )
    assert result.exit_code == 1


SAVED_HTML = (
    '<html><head><link rel="canonical" href="https://example.org/fees">'
    "<title>Fees</title></head><body>Ceremony fees Monday to Thursday £180</body></html>"
)
CHALLENGE_HTML = "<html><head><title>Pardon Our Interruption</title></head><body></body></html>"


def test_fetch_import_stores_a_hand_saved_page_with_its_provenance(tmp_path: Path) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    saved = tmp_path / "Fees | Test Council.html"
    saved.write_text(SAVED_HTML, encoding="utf-8")
    raw = tmp_path / "raw"

    result = CliRunner().invoke(
        app,
        [
            "fetch-import",
            "test-council",
            str(saved),
            "--path",
            str(registry_path),
            "--out",
            str(raw),
        ],
    )

    assert result.exit_code == 0, result.output
    meta = SnapshotStore(raw).latest("test-council", "https://example.org/fees", UrlKind.FEES_PAGE)
    assert meta is not None and meta.ok and not meta.needs_manual_handling
    assert meta.saved_by_hand and meta.source_note and "by hand" in meta.source_note
    # Stored byte for byte, dated when the file was saved.
    assert (raw / str(meta.relative_path)).read_bytes() == saved.read_bytes()
    saved_day = datetime.fromtimestamp(saved.stat().st_mtime, tz=UTC).date().isoformat()
    assert meta.fetched_at.startswith(saved_day)


def test_fetch_import_refuses_a_saved_bot_check_screen(tmp_path: Path) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    saved = tmp_path / "challenge.html"
    saved.write_text(CHALLENGE_HTML, encoding="utf-8")
    result = CliRunner().invoke(
        app,
        [
            "fetch-import",
            "test-council",
            str(saved),
            "--url",
            "https://example.org/fees",
            "--path",
            str(registry_path),
            "--out",
            str(tmp_path / "raw"),
        ],
    )
    assert result.exit_code == 1
    assert "bot-check" in result.output
    assert not (tmp_path / "raw").exists()


def test_fetch_import_only_accepts_registry_urls(tmp_path: Path) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    saved = tmp_path / "other.html"
    saved.write_text(SAVED_HTML.replace("/fees", "/elsewhere"), encoding="utf-8")
    result = CliRunner().invoke(
        app,
        [
            "fetch-import",
            "test-council",
            str(saved),
            "--path",
            str(registry_path),
            "--out",
            str(tmp_path / "raw"),
        ],
    )
    assert result.exit_code == 1
    assert "not one of" in result.output


def test_fetch_import_reads_a_safari_web_archive(tmp_path: Path) -> None:
    import plistlib

    registry_path = _write_one_authority_registry(tmp_path)
    archive = tmp_path / "Fees.webarchive"
    archive.write_bytes(
        plistlib.dumps(
            {
                "WebMainResource": {
                    # Sites that draw pages with JavaScript keep their home page here.
                    "WebResourceURL": "https://example.org/",
                    "WebResourceMIMEType": "text/html",
                    "WebResourceData": SAVED_HTML.encode("utf-8"),
                }
            },
            fmt=plistlib.FMT_BINARY,
        )
    )
    raw = tmp_path / "raw"
    result = CliRunner().invoke(
        app,
        [
            "fetch-import",
            "test-council",
            str(archive),
            "--path",
            str(registry_path),
            "--out",
            str(raw),
        ],
    )
    assert result.exit_code == 0, result.output
    meta = SnapshotStore(raw).latest("test-council", "https://example.org/fees", UrlKind.FEES_PAGE)
    assert meta is not None and meta.relative_path and meta.relative_path.endswith(".html")
    assert (raw / meta.relative_path).read_text(encoding="utf-8") == SAVED_HTML
    assert meta.source_note and "Safari web archive" in meta.source_note


def test_canonical_url_falls_back_to_og_url() -> None:
    from londonrooms.snapshots import canonical_url

    html = '<head><meta property="og:url" content="https://example.org/fees" /></head>'
    assert canonical_url(html) == "https://example.org/fees"
    both = '<link rel="canonical" href="https://example.org/a"><meta property="og:url" content="https://example.org/b">'
    assert canonical_url(both) == "https://example.org/a"
    assert canonical_url("<html></html>") is None
