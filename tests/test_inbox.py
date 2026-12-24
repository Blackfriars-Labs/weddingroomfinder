"""Tests for extraction without an Anthropic API key: Claude Code answers instead."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from londonrooms.cli import app
from londonrooms.config import Settings
from londonrooms.extraction import ExtractionError, PageDocument, extract_registry
from londonrooms.inbox import (
    InboxPageExtractor,
    pending_requests,
    prepare_registry,
    request_path,
    response_path,
)
from londonrooms.models import Authority
from londonrooms.registry import Registry, UrlKind
from londonrooms.snapshots import SnapshotMeta, SnapshotStore, snapshot_filename

FIXED = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
PAGE_URL = "https://example.org/fees"
PAGE_HTML = (
    "<html><body>"
    "The Oak Room seats 60 guests.<br>"
    "Monday to Thursday £180 from 1 April 2026 to 31 March 2027."
    "</body></html>"
)
ROOM_SNIPPET = "The Oak Room seats 60 guests."
FEE_SNIPPET = "Monday to Thursday £180 from 1 April 2026 to 31 March 2027."


def _write_snapshot(raw: Path, *, authority_id: str = "test-council") -> SnapshotMeta:
    day = FIXED.date().isoformat()
    directory = raw / authority_id / day
    directory.mkdir(parents=True, exist_ok=True)
    name = snapshot_filename(UrlKind.FEES_PAGE, PAGE_URL, "text/html")
    encoded = PAGE_HTML.encode("utf-8")
    (directory / name).write_bytes(encoded)
    meta = SnapshotMeta(
        authority_id=authority_id,
        kind=UrlKind.FEES_PAGE,
        url=PAGE_URL,
        final_url=PAGE_URL,
        fetched_at=FIXED.isoformat(),
        status_code=200,
        content_type="text/html",
        sha256=hashlib.sha256(encoded).hexdigest(),
        size_bytes=len(encoded),
        relative_path=f"{authority_id}/{day}/{name}",
        ok=True,
        error=None,
        blocked_by_robots=False,
        blocked_by_bot_protection=False,
        needs_manual_handling=False,
        manual_reason=None,
    )
    payload = asdict(meta) | {"kind": UrlKind.FEES_PAGE.value}
    (directory / f"{name}.meta.json").write_text(json.dumps(payload), encoding="utf-8")
    return meta


def _document() -> PageDocument:
    return PageDocument(
        authority_id="test-council",
        authority_name="Test Council",
        kind=UrlKind.FEES_PAGE,
        url=PAGE_URL,
        fetched_at=FIXED,
        text=f"{ROOM_SNIPPET}\n{FEE_SNIPPET}",
    )


def _answer_payload() -> dict[str, object]:
    return {
        "rooms": [
            {"room_name": "The Oak Room", "capacity_total": 60, "source_snippet": ROOM_SNIPPET}
        ],
        "fees": [
            {
                "room_name": "The Oak Room",
                "day_type": "Monday to Thursday",
                "amount_gbp": "180.00",
                "valid_from": "2026-04-01",
                "valid_to": "2027-03-31",
                "source_snippet": FEE_SNIPPET,
            }
        ],
    }


def _write_registry_yaml(tmp_path: Path) -> Path:
    path = tmp_path / "authorities.yaml"
    path.write_text(
        f"- id: test-council\n  name: Test Council\n  fees_page_urls:\n    - {PAGE_URL}\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def registry() -> Registry:
    return Registry([Authority(id="test-council", name="Test Council", fees_page_urls=[PAGE_URL])])


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        anthropic_api_key=None,
        raw_dir=tmp_path / "raw",
        extracted_dir=tmp_path / "extracted",
        extract_inbox_dir=tmp_path / "inbox",
    )


# --------------------------------------------------------------------------- #
# prepare_registry
# --------------------------------------------------------------------------- #


def test_prepare_writes_a_self_contained_request_file(
    registry: Registry, settings: Settings
) -> None:
    _write_snapshot(settings.raw_dir)
    outcomes = prepare_registry(registry, settings=settings, store=SnapshotStore(settings.raw_dir))

    assert len(outcomes) == 1
    outcome = outcomes[0]
    assert outcome.status == "queued"
    assert outcome.request_path is not None
    assert outcome.request_path.exists()

    payload = json.loads(outcome.request_path.read_text(encoding="utf-8"))
    assert payload["authority_id"] == "test-council"
    assert payload["url"] == PAGE_URL
    assert "Oak Room" in payload["user_prompt"]
    assert "rooms" in payload["response_schema"]["properties"]


def test_prepare_skips_pages_that_already_have_a_response(
    registry: Registry, settings: Settings
) -> None:
    _write_snapshot(settings.raw_dir)
    settings.extract_inbox_dir.mkdir(parents=True)
    response_path(settings.extract_inbox_dir, "test-council", PAGE_URL).write_text("{}")

    outcomes = prepare_registry(registry, settings=settings, store=SnapshotStore(settings.raw_dir))
    assert len(outcomes) == 1
    assert outcomes[0].status == "already_answered"


def test_prepare_force_rewrites_the_request_without_touching_the_response(
    registry: Registry, settings: Settings
) -> None:
    _write_snapshot(settings.raw_dir)
    settings.extract_inbox_dir.mkdir(parents=True)
    existing_response = response_path(settings.extract_inbox_dir, "test-council", PAGE_URL)
    existing_response.write_text('{"sentinel": true}')

    outcomes = prepare_registry(
        registry,
        settings=settings,
        store=SnapshotStore(settings.raw_dir),
        force=True,
    )

    assert len(outcomes) == 1
    outcome = outcomes[0]
    assert outcome.status == "queued"
    assert outcome.request_path is not None
    assert outcome.request_path.exists()
    assert existing_response.read_text(encoding="utf-8") == '{"sentinel": true}'


def test_prepare_uses_a_later_good_copy_over_an_earlier_blocked_one(
    settings: Settings,
) -> None:
    # The same page listed as both the main page and the fees page: the first
    # download (main page) was blocked, a later hand-saved copy (fees page) is good.
    both = Registry(
        [
            Authority(
                id="test-council",
                name="Test Council",
                registration_service_url=PAGE_URL,
                fees_page_urls=[PAGE_URL],
            )
        ]
    )
    good = _write_snapshot(settings.raw_dir)
    day = FIXED.date().isoformat()
    name = snapshot_filename(UrlKind.REGISTRATION_SERVICE, PAGE_URL, "text/html")
    directory = settings.raw_dir / "test-council" / day
    (directory / name).write_text("Just a moment...", encoding="utf-8")
    blocked = asdict(good) | {
        "kind": UrlKind.REGISTRATION_SERVICE.value,
        "fetched_at": (FIXED - timedelta(hours=1)).isoformat(),
        "relative_path": f"test-council/{day}/{name}",
        "ok": False,
        "blocked_by_bot_protection": True,
        "needs_manual_handling": True,
        "manual_reason": "bot protection",
    }
    (directory / f"{name}.meta.json").write_text(json.dumps(blocked), encoding="utf-8")

    outcomes = prepare_registry(both, settings=settings, store=SnapshotStore(settings.raw_dir))

    assert [outcome.status for outcome in outcomes] == ["queued"]


def test_prepare_reports_no_snapshot(registry: Registry, settings: Settings) -> None:
    outcomes = prepare_registry(registry, settings=settings, store=SnapshotStore(settings.raw_dir))
    assert outcomes[0].status == "no_snapshot"


# --------------------------------------------------------------------------- #
# InboxPageExtractor
# --------------------------------------------------------------------------- #


def test_inbox_extractor_raises_when_no_response_yet(settings: Settings) -> None:
    extractor = InboxPageExtractor(settings.extract_inbox_dir)
    with pytest.raises(ExtractionError, match="no extract-inbox response yet"):
        extractor.extract(_document())


def test_inbox_extractor_raises_on_invalid_json(settings: Settings) -> None:
    settings.extract_inbox_dir.mkdir(parents=True)
    response_path(settings.extract_inbox_dir, "test-council", PAGE_URL).write_text("not json")

    extractor = InboxPageExtractor(settings.extract_inbox_dir)
    with pytest.raises(ExtractionError, match="invalid response JSON"):
        extractor.extract(_document())


def test_inbox_extractor_raises_on_an_invalid_payload(settings: Settings) -> None:
    settings.extract_inbox_dir.mkdir(parents=True)
    response_path(settings.extract_inbox_dir, "test-council", PAGE_URL).write_text(
        json.dumps({"rooms": [{"room_name": "The Oak Room"}]})  # missing source_snippet
    )

    extractor = InboxPageExtractor(settings.extract_inbox_dir)
    with pytest.raises(ExtractionError, match="is invalid"):
        extractor.extract(_document())


def test_inbox_extractor_reads_a_valid_response(settings: Settings) -> None:
    settings.extract_inbox_dir.mkdir(parents=True)
    response_path(settings.extract_inbox_dir, "test-council", PAGE_URL).write_text(
        json.dumps(_answer_payload())
    )

    extractor = InboxPageExtractor(settings.extract_inbox_dir)
    result = extractor.extract(_document())

    assert len(result.page.rooms) == 1
    assert result.page.rooms[0].room_name == "The Oak Room"
    assert result.usage.input_tokens == 0
    assert result.usage.output_tokens == 0


# --------------------------------------------------------------------------- #
# pending_requests
# --------------------------------------------------------------------------- #


def test_pending_requests_lists_unanswered_only(settings: Settings) -> None:
    inbox = settings.extract_inbox_dir
    inbox.mkdir(parents=True)
    request_path(inbox, "a", "https://x/1").write_text("{}")
    response_path(inbox, "a", "https://x/1").write_text("{}")
    unanswered = request_path(inbox, "b", "https://x/2")
    unanswered.write_text("{}")

    assert pending_requests(inbox) == [unanswered]


# --------------------------------------------------------------------------- #
# extract_registry end to end
# --------------------------------------------------------------------------- #


def test_extract_registry_uses_the_inbox_end_to_end(registry: Registry, settings: Settings) -> None:
    _write_snapshot(settings.raw_dir)
    settings.extract_inbox_dir.mkdir(parents=True)
    response_path(settings.extract_inbox_dir, "test-council", PAGE_URL).write_text(
        json.dumps(_answer_payload())
    )

    results = extract_registry(
        registry,
        settings=settings,
        extractor=InboxPageExtractor(settings.extract_inbox_dir),
        store=SnapshotStore(settings.raw_dir),
    )

    assert len(results) == 1
    result = results[0]
    assert [room.room_name for room in result.rooms] == ["The Oak Room"]
    assert len(result.fees) == 1
    assert str(result.fees[0].amount_gbp) == "180.00"
    assert result.warnings == []

    output = json.loads((settings.extracted_dir / "test-council.json").read_text(encoding="utf-8"))
    assert output["rooms"][0]["room_name"] == "The Oak Room"


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def test_cli_extract_prepare_writes_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry_path = _write_registry_yaml(tmp_path)
    settings = Settings(
        _env_file=None,
        raw_dir=tmp_path / "raw",
        extracted_dir=tmp_path / "extracted",
        extract_inbox_dir=tmp_path / "inbox",
    )
    _write_snapshot(settings.raw_dir)
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)

    result = CliRunner().invoke(app, ["extract-prepare", "--path", str(registry_path)])
    assert result.exit_code == 0
    assert "queued 1 new request" in result.output
    assert request_path(settings.extract_inbox_dir, "test-council", PAGE_URL).exists()


def test_cli_extract_prepare_force_rewrites_an_already_answered_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry_path = _write_registry_yaml(tmp_path)
    settings = Settings(
        _env_file=None,
        raw_dir=tmp_path / "raw",
        extracted_dir=tmp_path / "extracted",
        extract_inbox_dir=tmp_path / "inbox",
    )
    _write_snapshot(settings.raw_dir)
    settings.extract_inbox_dir.mkdir(parents=True)
    existing_response = response_path(settings.extract_inbox_dir, "test-council", PAGE_URL)
    existing_response.write_text('{"sentinel": true}')
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)

    result = CliRunner().invoke(app, ["extract-prepare", "--path", str(registry_path), "--force"])
    assert result.exit_code == 0
    assert "queued 1 new request" in result.output
    assert request_path(settings.extract_inbox_dir, "test-council", PAGE_URL).exists()
    assert existing_response.read_text(encoding="utf-8") == '{"sentinel": true}'


def test_cli_extract_inbox_lists_pending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None, extract_inbox_dir=tmp_path / "inbox")
    settings.extract_inbox_dir.mkdir(parents=True)
    request_path(settings.extract_inbox_dir, "test-council", PAGE_URL).write_text("{}")
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)

    result = CliRunner().invoke(app, ["extract-inbox"])
    assert result.exit_code == 0
    assert "1 request(s) awaiting" in result.output


def test_cli_extract_inbox_reports_when_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(_env_file=None, extract_inbox_dir=tmp_path / "inbox")
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)

    result = CliRunner().invoke(app, ["extract-inbox"])
    assert result.exit_code == 0
    assert "no extract inbox found" in result.output


def test_cli_extract_completes_the_loop_after_claude_code_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry_path = _write_registry_yaml(tmp_path)
    settings = Settings(
        _env_file=None,
        anthropic_api_key=None,
        raw_dir=tmp_path / "raw",
        extracted_dir=tmp_path / "extracted",
        extract_inbox_dir=tmp_path / "inbox",
    )
    _write_snapshot(settings.raw_dir)
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    prepare_result = CliRunner().invoke(app, ["extract-prepare", "--path", str(registry_path)])
    assert prepare_result.exit_code == 0
    assert request_path(settings.extract_inbox_dir, "test-council", PAGE_URL).exists()

    # Claude Code reads the request and writes the matching response.
    response_path(settings.extract_inbox_dir, "test-council", PAGE_URL).write_text(
        json.dumps(_answer_payload())
    )

    result = CliRunner().invoke(app, ["extract", "--path", str(registry_path)])
    assert result.exit_code == 0
    assert "1 rooms, 1 fees" in result.output

    output = json.loads((settings.extracted_dir / "test-council.json").read_text(encoding="utf-8"))
    assert output["rooms"][0]["room_name"] == "The Oak Room"
