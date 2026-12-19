"""Tests for the reviewed room types (statutory / ceremony room / venue hire)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from londonrooms.models import FeeEntry, Room
from londonrooms.room_types import (
    RoomType,
    RoomTypeEntry,
    RoomTypeError,
    approve_room_types,
    approved_types_by_room,
    load_room_types,
    propose_type,
    sync_room_types,
    write_room_types,
)


def _fee(fee: FeeEntry, **update: object) -> FeeEntry:
    return fee.model_copy(update=update)


def test_council_flag_makes_a_room_statutory(room: Room, fee: FeeEntry) -> None:
    flagged = room.model_copy(update={"is_simple_ceremony_room": True})
    assert propose_type(flagged, [fee], Decimal("180"))[:2] == (
        RoomType.STATUTORY,
        "council_flag",
    )


def test_room_name_makes_a_room_statutory(room: Room, fee: FeeEntry) -> None:
    named = room.model_copy(update={"room_name": "Statutory ceremony room"})
    assert propose_type(named, [fee], Decimal("180"))[1] == "room_name"


def test_venue_hire_needs_hire_wording_on_every_priced_fee(room: Room, fee: FeeEntry) -> None:
    hire = _fee(fee, includes="Resident rate; minimum 5 hour hire")
    assert propose_type(room, [hire], Decimal("1595"))[0] is RoomType.VENUE_HIRE
    ordinary = _fee(fee, id="other", includes="ceremony room hire and two certificates")
    # "ceremony room hire" alone is an ordinary ceremony, and one exclusive-use
    # option beside ordinary fees does not make the room a venue hire.
    assert propose_type(room, [ordinary], Decimal("180"))[0] is RoomType.CEREMONY_ROOM
    assert propose_type(room, [hire, ordinary], Decimal("180"))[0] is RoomType.CEREMONY_ROOM


def test_a_statutory_level_price_is_proposed_as_statutory_with_its_reason(
    room: Room, fee: FeeEntry
) -> None:
    small = room.model_copy(update={"capacity_total": 2})
    room_type, basis, reason = propose_type(small, [fee], Decimal("62"))
    assert (room_type, basis) == (RoomType.STATUTORY, "price_pattern")
    assert "not labelled as statutory" in reason
    # A cheap slot in a room seating more than a couple and two witnesses is not enough.
    larger = room.model_copy(update={"capacity_total": 10})
    assert propose_type(larger, [fee], Decimal("61"))[0] is RoomType.CEREMONY_ROOM


def test_everything_else_is_a_ceremony_room(room: Room, fee: FeeEntry) -> None:
    assert propose_type(room, [fee], Decimal("180"))[:2] == (RoomType.CEREMONY_ROOM, "default")
    assert propose_type(room, [], None)[0] is RoomType.CEREMONY_ROOM


def test_sync_keeps_existing_entries_and_drops_unpublished_rooms(room: Room) -> None:
    edited = RoomTypeEntry(
        room_id=room.id,
        authority_id=room.authority_id,
        room_name=room.room_name,
        type=RoomType.VENUE_HIRE,
        basis="default",
        reason="edited by hand",
    )
    gone = edited.model_copy(update={"room_id": "gone"})
    result = sync_room_types(
        [edited, gone], [(room, RoomType.CEREMONY_ROOM, "default", "proposal")]
    )
    assert [(e.room_id, e.type) for e in result] == [(room.id, RoomType.VENUE_HIRE)]


def test_only_approved_entries_are_used(tmp_path: Path, room: Room) -> None:
    path = tmp_path / "room_types.yaml"
    entries = sync_room_types([], [(room, RoomType.STATUTORY, "room_name", "named")])
    write_room_types(path, entries)
    assert approved_types_by_room(load_room_types(path)) == {}

    approved = approve_room_types(path, by="Jane Doe", room_id=room.id, today=date(2026, 12, 1))
    assert len(approved) == 1
    assert approved_types_by_room(load_room_types(path)) == {room.id: RoomType.STATUTORY}


def test_approve_needs_a_room_or_all_and_a_known_room(tmp_path: Path, room: Room) -> None:
    path = tmp_path / "room_types.yaml"
    write_room_types(path, sync_room_types([], [(room, RoomType.STATUTORY, "room_name", "x")]))
    with pytest.raises(RoomTypeError, match="exactly one"):
        approve_room_types(path, by="Jane Doe")
    with pytest.raises(RoomTypeError, match="no room"):
        approve_room_types(path, by="Jane Doe", room_id="missing")
    assert len(approve_room_types(path, by="Jane Doe", approve_all=True)) == 1


def test_duplicate_room_ids_are_rejected(tmp_path: Path, room: Room) -> None:
    path = tmp_path / "room_types.yaml"
    entry = sync_room_types([], [(room, RoomType.STATUTORY, "room_name", "x")])[0]
    write_room_types(path, [entry, entry])
    with pytest.raises(RoomTypeError, match="duplicate"):
        load_room_types(path)
