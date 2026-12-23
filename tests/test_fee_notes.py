from pathlib import Path

import pytest

from londonrooms.fee_notes import FeeNoteError, approved_fee_notes, load_fee_notes


def test_only_approved_notes_are_used(tmp_path: Path) -> None:
    path = tmp_path / "fee_notes.yaml"
    path.write_text(
        "notes:\n"
        "- {room_id: a, note: Approved., approved_by: Project owner, approved_at: 2026-12-23}\n"
        "- {room_id: b, note: Not yet.}\n",
        encoding="utf-8",
    )
    assert approved_fee_notes(load_fee_notes(path)) == {"a": "Approved."}


def test_a_missing_file_means_no_notes_and_a_bad_one_is_refused(tmp_path: Path) -> None:
    assert load_fee_notes(tmp_path / "none.yaml") == []
    bad = tmp_path / "bad.yaml"
    bad.write_text("notes:\n- {room_id: a}\n", encoding="utf-8")
    with pytest.raises(FeeNoteError):
        load_fee_notes(bad)
