"""Tests for Phase 6: refresh — re-fetch, diff, and flag affected records."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from londonrooms.cli import app
from londonrooms.config import Settings
from londonrooms.models import (
    Authority,
    BookingTerms,
    FeeEntry,
    NoticeGuidance,
    RecordStatus,
    Room,
)
from londonrooms.refresh import refresh_registry
from londonrooms.registry import Registry
from londonrooms.review import approve_all_pending, list_pending, load_verified
from londonrooms.snapshots import SnapshotStore, snapshot_registry

AUTHORITY_ID = "example-borough"
PAGE_PATH = "/ceremonies/fees"

FIXED_OLD = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
FIXED_NEW = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)

OLD_HTML = (
    "<html><body>Monday to Thursday £180, Friday £220, Saturday and Bank Holidays £300. "
    "A £50 deposit is required to secure your booking.</body></html>"
)
NEW_HTML_FEE_CHANGED = (
    "<html><body>New pricing: Monday to Thursday is now £200. "
    "A £50 deposit is required to secure your booking.</body></html>"
)

Handler = Callable[[httpx.Request], httpx.Response]


def _handler_for(html: str, *, content_type: str = "text/html; charset=utf-8") -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        if request.url.path == PAGE_PATH:
            return httpx.Response(
                200, headers={"content-type": content_type}, content=html.encode(), request=request
            )
        return httpx.Response(404, request=request)

    return handler


@pytest.fixture(autouse=True)
def _no_rate_limit_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("londonrooms.fetching.time.sleep", lambda _seconds: None)


@pytest.fixture
def registry(authority: Authority) -> Registry:
    return Registry([authority])


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        user_agent="LondonCeremonyRoomCompare/0.1 (+https://example.org/contact)",
        request_delay_seconds=2.0,
        request_timeout_seconds=5.0,
        raw_dir=tmp_path / "raw",
        extracted_dir=tmp_path / "extracted",
        verified_dir=tmp_path / "verified",
    )


@pytest.fixture
def verified_dir(
    settings: Settings,
    registry: Registry,
    room: Room,
    fee: FeeEntry,
    booking_terms: BookingTerms,
    notice_guidance: NoticeGuidance,
) -> Path:
    payload = {
        "authority_id": AUTHORITY_ID,
        "extracted_at": FIXED_OLD.isoformat(),
        "model": "claude-test",
        "usage": {"input_tokens": 1, "output_tokens": 1},
        "pages_extracted": 1,
        "snapshots": [],
        "failed_pages": [],
        "rooms": [room.model_dump(mode="json")],
        "fees": [fee.model_dump(mode="json")],
        "booking_terms": [booking_terms.model_dump(mode="json")],
        "notice_guidance": [notice_guidance.model_dump(mode="json")],
        "warnings": [],
    }
    settings.extracted_dir.mkdir(parents=True, exist_ok=True)
    (settings.extracted_dir / f"{AUTHORITY_ID}.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )

    # Seed the baseline snapshot the refresh will diff against.
    snapshot_registry(
        registry,
        settings=settings,
        store=SnapshotStore(settings.raw_dir),
        transport=httpx.MockTransport(_handler_for(OLD_HTML)),
        now=FIXED_OLD,
        force=True,
    )

    approve_all_pending(
        settings.extracted_dir,
        settings.verified_dir,
        AUTHORITY_ID,
        reviewer="Jane Doe",
        now=FIXED_OLD,
    )
    return settings.verified_dir


def test_unchanged_page_flags_nothing(
    registry: Registry, settings: Settings, verified_dir: Path
) -> None:
    result = refresh_registry(
        registry,
        settings=settings,
        store=SnapshotStore(settings.raw_dir),
        transport=httpx.MockTransport(_handler_for(OLD_HTML)),
        now=FIXED_NEW,
    )
    assert result.changed == []
    assert result.flagged == []


def test_a_changed_page_only_flags_records_whose_snippet_no_longer_verifies(
    registry: Registry,
    settings: Settings,
    verified_dir: Path,
    fee: FeeEntry,
    booking_terms: BookingTerms,
    notice_guidance: NoticeGuidance,
    room: Room,
) -> None:
    result = refresh_registry(
        registry,
        settings=settings,
        store=SnapshotStore(settings.raw_dir),
        transport=httpx.MockTransport(_handler_for(NEW_HTML_FEE_CHANGED)),
        now=FIXED_NEW,
    )

    assert len(result.changed) == 1
    assert result.changed[0].readable is True
    assert result.changed[0].authority_id == AUTHORITY_ID

    flagged_ids = {flag.record_id for flag in result.flagged}
    assert flagged_ids == {fee.id, notice_guidance.id}
    assert result.warnings == []

    verified = load_verified(settings.verified_dir, AUTHORITY_ID)
    assert {r.id for r in verified.fees} == set()
    assert {r.id for r in verified.notice_guidance} == set()
    assert {r.id for r in verified.booking_terms} == {booking_terms.id}
    assert {r.id for r in verified.rooms} == {room.id}

    extracted = json.loads(
        (settings.extracted_dir / f"{AUTHORITY_ID}.json").read_text(encoding="utf-8")
    )
    fee_payload = next(f for f in extracted["fees"] if f["id"] == fee.id)
    assert fee_payload["meta"]["status"] == RecordStatus.NEEDS_RECHECK.value
    notice_payload = next(n for n in extracted["notice_guidance"] if n["id"] == notice_guidance.id)
    assert notice_payload["meta"]["status"] == RecordStatus.NEEDS_RECHECK.value
    assert any("source page changed" in warning for warning in extracted["warnings"])

    pending = list_pending(settings.extracted_dir, settings.verified_dir, AUTHORITY_ID)
    flagged_pending = {item.record.id: item.status for item in pending}
    assert flagged_pending[fee.id] == "needs_recheck"
    assert flagged_pending[notice_guidance.id] == "needs_recheck"
    assert room.id not in flagged_pending
    assert booking_terms.id not in flagged_pending


def test_a_page_that_becomes_unreadable_still_demotes_its_records(
    registry: Registry, settings: Settings, verified_dir: Path, fee: FeeEntry
) -> None:
    result = refresh_registry(
        registry,
        settings=settings,
        store=SnapshotStore(settings.raw_dir),
        transport=httpx.MockTransport(
            _handler_for(NEW_HTML_FEE_CHANGED, content_type="application/zip")
        ),
        now=FIXED_NEW,
    )

    assert len(result.changed) == 1
    assert result.changed[0].readable is False
    assert "unsupported snapshot content type" in (result.changed[0].problem or "")

    flagged_ids = {flag.record_id for flag in result.flagged}
    assert fee.id in flagged_ids
    assert any("could not be re-read" in flag.reason for flag in result.flagged)


def test_cli_refresh_reports_changes(
    registry: Registry,
    settings: Settings,
    verified_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry_path = tmp_path / "authorities.yaml"
    registry_path.write_text(
        f"- id: {AUTHORITY_ID}\n"
        "  name: London Borough of Example\n"
        "  fees_page_urls:\n"
        "    - https://www.example.gov.uk/ceremonies/fees\n",
        encoding="utf-8",
    )

    original_snapshot_registry = snapshot_registry

    def patched_snapshot_registry(reg: Registry, **kwargs: object) -> object:
        kwargs.setdefault("transport", httpx.MockTransport(_handler_for(NEW_HTML_FEE_CHANGED)))
        kwargs["now"] = FIXED_NEW
        return original_snapshot_registry(reg, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("londonrooms.refresh.snapshot_registry", patched_snapshot_registry)

    result = CliRunner().invoke(
        app,
        [
            "refresh",
            "--path",
            str(registry_path),
            "--out",
            str(settings.raw_dir),
            "--verified-path",
            str(settings.verified_dir),
            "--extracted-path",
            str(settings.extracted_dir),
        ],
    )

    assert result.exit_code == 0
    assert "1 changed" in result.output
    assert "needs_recheck" in result.output
