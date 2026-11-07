"""Tests for Phase 4: human review and approval of extraction output."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from londonrooms.cli import app
from londonrooms.models import (
    BookingTerms,
    FeeEntry,
    NoticeGuidance,
    RecordStatus,
    Room,
)
from londonrooms.review import (
    ReviewError,
    approve_all_pending,
    approve_records,
    list_pending,
    load_verified,
    reject_record,
    summarize,
)

AUTHORITY_ID = "example-borough"


def _write_extracted(
    directory: Path,
    *,
    room: Room,
    fee: FeeEntry,
    booking_terms: BookingTerms,
    notice_guidance: NoticeGuidance,
) -> Path:
    payload = {
        "authority_id": AUTHORITY_ID,
        "extracted_at": datetime(2026, 11, 1, tzinfo=UTC).isoformat(),
        "model": "claude-test",
        "usage": {"input_tokens": 100, "output_tokens": 50},
        "pages_extracted": 1,
        "snapshots": [],
        "failed_pages": [],
        "rooms": [room.model_dump(mode="json")],
        "fees": [fee.model_dump(mode="json")],
        "booking_terms": [booking_terms.model_dump(mode="json")],
        "notice_guidance": [notice_guidance.model_dump(mode="json")],
        "warnings": [],
    }
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{AUTHORITY_ID}.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


@pytest.fixture
def extracted_dir(
    tmp_path: Path,
    room: Room,
    fee: FeeEntry,
    booking_terms: BookingTerms,
    notice_guidance: NoticeGuidance,
) -> Path:
    directory = tmp_path / "extracted"
    _write_extracted(
        directory, room=room, fee=fee, booking_terms=booking_terms, notice_guidance=notice_guidance
    )
    return directory


@pytest.fixture
def verified_dir(tmp_path: Path) -> Path:
    return tmp_path / "verified"


def test_everything_is_pending_before_any_review(extracted_dir: Path, verified_dir: Path) -> None:
    pending = list_pending(extracted_dir, verified_dir, AUTHORITY_ID)
    assert {item.status for item in pending} == {"pending"}
    assert {item.kind for item in pending} == {"room", "fee", "booking_terms", "notice_guidance"}

    summary = summarize(extracted_dir, verified_dir, AUTHORITY_ID)
    assert summary.total == 4
    assert summary.pending == 4
    assert summary.verified == 0
    assert summary.needs_recheck == 0


def test_summarize_requires_an_existing_extraction_file(verified_dir: Path, tmp_path: Path) -> None:
    with pytest.raises(ReviewError, match="no extraction output"):
        summarize(tmp_path / "missing", verified_dir, "nowhere")


def test_approving_a_single_record_writes_it_to_the_verified_file(
    extracted_dir: Path, verified_dir: Path, room: Room
) -> None:
    now = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
    approved = approve_records(
        extracted_dir, verified_dir, AUTHORITY_ID, [room.id], reviewer="Jane Doe", now=now
    )

    assert len(approved) == 1
    kind, record = approved[0]
    assert kind == "room"
    assert record.id == room.id
    assert record.meta.status == RecordStatus.VERIFIED
    assert record.meta.verified_by == "Jane Doe"
    assert record.meta.verified_at == now

    verified = load_verified(verified_dir, AUTHORITY_ID)
    assert [r.id for r in verified.rooms] == [room.id]
    assert verified.fees == []

    remaining = list_pending(extracted_dir, verified_dir, AUTHORITY_ID)
    assert room.id not in {item.record.id for item in remaining}
    assert len(remaining) == 3


def test_approving_an_unknown_id_writes_nothing(
    extracted_dir: Path, verified_dir: Path, room: Room
) -> None:
    now = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
    with pytest.raises(ReviewError, match="no-such-record"):
        approve_records(
            extracted_dir,
            verified_dir,
            AUTHORITY_ID,
            [room.id, "no-such-record"],
            reviewer="Jane Doe",
            now=now,
        )

    assert not (verified_dir / f"{AUTHORITY_ID}.json").exists()
    summary = summarize(extracted_dir, verified_dir, AUTHORITY_ID)
    assert summary.verified == 0


def test_approve_all_pending_approves_every_record_once(
    extracted_dir: Path, verified_dir: Path
) -> None:
    now = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
    approved = approve_all_pending(
        extracted_dir, verified_dir, AUTHORITY_ID, reviewer="Jane Doe", now=now
    )
    assert len(approved) == 4
    assert list_pending(extracted_dir, verified_dir, AUTHORITY_ID) == []

    again = approve_all_pending(
        extracted_dir, verified_dir, AUTHORITY_ID, reviewer="Jane Doe", now=now
    )
    assert again == []


def test_re_approving_an_id_replaces_rather_than_duplicates(
    extracted_dir: Path, verified_dir: Path, room: Room
) -> None:
    first = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
    second = datetime(2026, 11, 8, 9, 0, tzinfo=UTC)
    approve_records(extracted_dir, verified_dir, AUTHORITY_ID, [room.id], reviewer="A", now=first)
    approve_records(extracted_dir, verified_dir, AUTHORITY_ID, [room.id], reviewer="B", now=second)

    verified = load_verified(verified_dir, AUTHORITY_ID)
    assert len(verified.rooms) == 1
    assert verified.rooms[0].meta.verified_by == "B"
    assert verified.rooms[0].meta.verified_at == second


def test_rejecting_a_record_marks_it_needs_recheck_and_is_not_pending_as_plain_pending(
    extracted_dir: Path, verified_dir: Path, fee: FeeEntry
) -> None:
    kind = reject_record(
        extracted_dir, AUTHORITY_ID, fee.id, reason="amount looks wrong", reviewer="Jane Doe"
    )
    assert kind == "fee"

    pending = list_pending(extracted_dir, verified_dir, AUTHORITY_ID)
    rejected = next(item for item in pending if item.record.id == fee.id)
    assert rejected.status == "needs_recheck"
    assert rejected.record.meta.status == RecordStatus.NEEDS_RECHECK

    summary = summarize(extracted_dir, verified_dir, AUTHORITY_ID)
    assert summary.needs_recheck == 1
    assert summary.pending == 3

    payload = json.loads((extracted_dir / f"{AUTHORITY_ID}.json").read_text(encoding="utf-8"))
    assert any("amount looks wrong" in warning for warning in payload["warnings"])


def test_rejected_records_are_excluded_from_approve_all_pending(
    extracted_dir: Path, verified_dir: Path, fee: FeeEntry
) -> None:
    reject_record(extracted_dir, AUTHORITY_ID, fee.id, reason="needs a second look", reviewer="J")
    now = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
    approved = approve_all_pending(
        extracted_dir, verified_dir, AUTHORITY_ID, reviewer="Jane Doe", now=now
    )
    assert fee.id not in {record.id for _, record in approved}
    assert len(approved) == 3


def test_a_rejected_record_can_still_be_approved_explicitly_after_a_fix(
    extracted_dir: Path, verified_dir: Path, fee: FeeEntry
) -> None:
    reject_record(extracted_dir, AUTHORITY_ID, fee.id, reason="check this", reviewer="J")
    now = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
    approved = approve_records(
        extracted_dir, verified_dir, AUTHORITY_ID, [fee.id], reviewer="Jane Doe", now=now
    )
    assert approved[0][1].meta.status == RecordStatus.VERIFIED
    assert approved[0][1].meta.verified_by == "Jane Doe"


def test_rejecting_an_unknown_id_raises(extracted_dir: Path) -> None:
    with pytest.raises(ReviewError, match="no record"):
        reject_record(extracted_dir, AUTHORITY_ID, "no-such-id", reason="x", reviewer="J")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def test_cli_review_status_reports_pending_counts(extracted_dir: Path, verified_dir: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "review",
            "status",
            "--extracted-path",
            str(extracted_dir),
            "--verified-path",
            str(verified_dir),
        ],
    )
    assert result.exit_code == 0
    assert "total=4" in result.output
    assert "pending=4" in result.output


def test_cli_review_list_shows_each_pending_record(extracted_dir: Path, verified_dir: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "review",
            "list",
            "--authority",
            AUTHORITY_ID,
            "--extracted-path",
            str(extracted_dir),
            "--verified-path",
            str(verified_dir),
        ],
    )
    assert result.exit_code == 0
    assert "4 record(s) pending" in result.output
    assert "The Oak Room" in result.output


def test_cli_review_approve_by_id(extracted_dir: Path, verified_dir: Path, room: Room) -> None:
    result = CliRunner().invoke(
        app,
        [
            "review",
            "approve",
            "--authority",
            AUTHORITY_ID,
            "--id",
            room.id,
            "--by",
            "Jane Doe",
            "--extracted-path",
            str(extracted_dir),
            "--verified-path",
            str(verified_dir),
        ],
    )
    assert result.exit_code == 0
    assert "approved 1 record" in result.output
    assert load_verified(verified_dir, AUTHORITY_ID).rooms[0].id == room.id


def test_cli_review_approve_all(extracted_dir: Path, verified_dir: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "review",
            "approve",
            "--authority",
            AUTHORITY_ID,
            "--all",
            "--by",
            "Jane Doe",
            "--extracted-path",
            str(extracted_dir),
            "--verified-path",
            str(verified_dir),
        ],
    )
    assert result.exit_code == 0
    assert "approved 4 record" in result.output


def test_cli_review_approve_rejects_id_and_all_together(
    extracted_dir: Path, verified_dir: Path, room: Room
) -> None:
    result = CliRunner().invoke(
        app,
        [
            "review",
            "approve",
            "--authority",
            AUTHORITY_ID,
            "--id",
            room.id,
            "--all",
            "--by",
            "Jane Doe",
            "--extracted-path",
            str(extracted_dir),
            "--verified-path",
            str(verified_dir),
        ],
    )
    assert result.exit_code == 1
    assert "either --id" in result.output


def test_cli_review_approve_unknown_id_fails(extracted_dir: Path, verified_dir: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "review",
            "approve",
            "--authority",
            AUTHORITY_ID,
            "--id",
            "no-such-id",
            "--by",
            "Jane Doe",
            "--extracted-path",
            str(extracted_dir),
            "--verified-path",
            str(verified_dir),
        ],
    )
    assert result.exit_code == 1
    assert "no-such-id" in result.output


def test_cli_review_reject_marks_needs_recheck(extracted_dir: Path, fee: FeeEntry) -> None:
    result = CliRunner().invoke(
        app,
        [
            "review",
            "reject",
            "--authority",
            AUTHORITY_ID,
            "--id",
            fee.id,
            "--reason",
            "double check the amount",
            "--by",
            "Jane Doe",
            "--extracted-path",
            str(extracted_dir),
        ],
    )
    assert result.exit_code == 0
    assert "needs_recheck" in result.output
    assert fee.id in result.output
