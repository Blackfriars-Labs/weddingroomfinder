"""Notes the project owner adds to a room's fees, shown on its page.

Some councils publish fees that need reading: one fee with no days, or a
range ("from £150 to £487.50") with no word on which days each end applies
to. When the owner decides how to read such a page, the verified fees carry
that reading (their ``day_type`` says "assumed") and a note in
``data/fee_notes.yaml`` tells visitors so, on the room's page, above its
fees. Only approved notes are shown.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError


class FeeNoteError(Exception):
    """``data/fee_notes.yaml`` cannot be read."""


class FeeNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    room_id: str
    note: str
    approved_by: str | None = None
    approved_at: date | None = None

    @property
    def approved(self) -> bool:
        return bool(self.approved_by) and self.approved_at is not None


def load_fee_notes(path: Path) -> list[FeeNote]:
    """Read the notes file; a missing file means no notes."""
    if not path.exists():
        return []
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return [FeeNote.model_validate(item) for item in raw.get("notes", [])]
    except (yaml.YAMLError, ValidationError, AttributeError) as exc:
        raise FeeNoteError(f"{path}: {exc}") from exc


def approved_fee_notes(notes: list[FeeNote]) -> dict[str, str]:
    """Room id -> note text, approved notes only."""
    return {note.room_id: note.note for note in notes if note.approved}
