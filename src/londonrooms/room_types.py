"""What kind of ceremony each room is for: a reviewed classification.

Couples compare very different things otherwise: a £62 statutory ceremony
(the legal minimum, two witnesses) sits next to a whole-day venue hire for
200 guests. Councils rarely label this explicitly, so each room's type is a
*proposal* with its basis and reason, stored in ``data/room_types.yaml``, and
is used on the site only once a human has approved it (project rules 1 and 4),
exactly like building postcodes in :mod:`londonrooms.locations`.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from londonrooms.models import FeeEntry, Room


class RoomType(StrEnum):
    STATUTORY = "statutory"
    CEREMONY_ROOM = "ceremony_room"
    VENUE_HIRE = "venue_hire"

    @property
    def label(self) -> str:
        return ROOM_TYPE_LABELS[self]


ROOM_TYPE_LABELS: dict[RoomType, str] = {
    RoomType.STATUTORY: "Statutory",
    RoomType.CEREMONY_ROOM: "Ceremony room",
    RoomType.VENUE_HIRE: "Venue hire",
}

#: One-line explanations shown to couples (tooltips and the legend).
ROOM_TYPE_DESCRIPTIONS: dict[RoomType, str] = {
    RoomType.STATUTORY: (
        "The legal minimum: a short ceremony with the couple and two witnesses, "
        "usually no music, readings or personal vows."
    ),
    RoomType.CEREMONY_ROOM: "A ceremony room for you and your guests.",
    RoomType.VENUE_HIRE: "Hire of a whole venue or hall, often for several hours.",
}

Basis = Literal["council_flag", "room_name", "fee_wording", "price_pattern", "default"]

#: A room whose cheapest day fee is at or below this is proposed as statutory
#: by price alone. The statutory register office fee is set nationally and
#: sits well below every non-statutory council ceremony room in the data.
STATUTORY_PRICE_CEILING = Decimal("100")

#: Couple plus two witnesses.
STATUTORY_MAX_CAPACITY = 4

_STATUTORY_NAME_RE = re.compile(r"\bstatutory\b|\bsimple ceremony\b", re.IGNORECASE)
#: Wording that means hiring a whole venue for hours, not a ceremony slot.
#: Plain "hire" is not enough: "ceremony room hire" is an ordinary ceremony,
#: and "the hire fee for the venue is not included" says the opposite.
_HIRE_RE = re.compile(
    r"\b\d+\s*hours?\s+hire\b|\bexclusive use\b|\baccess from \d",
    re.IGNORECASE,
)


class RoomTypeError(ValueError):
    """Raised for an unreadable or invalid room type file."""


class RoomTypeEntry(BaseModel):
    """One room's type in ``data/room_types.yaml``."""

    model_config = ConfigDict(extra="forbid")

    room_id: str
    authority_id: str
    room_name: str
    type: RoomType
    basis: Basis
    reason: str
    approved_by: str | None = None
    approved_at: date | None = None

    @property
    def approved(self) -> bool:
        return bool(self.approved_by and self.approved_at)


def propose_type(
    room: Room, fees: list[FeeEntry], lowest_day_fee: Decimal | None
) -> tuple[RoomType, Basis, str]:
    """The proposed type for one room, with the evidence behind it."""
    if room.is_simple_ceremony_room is True:
        return (
            RoomType.STATUTORY,
            "council_flag",
            "The council describes it as a simple/statutory ceremony room.",
        )
    if _STATUTORY_NAME_RE.search(room.room_name):
        return (
            RoomType.STATUTORY,
            "room_name",
            f"The council names it '{room.room_name}'.",
        )
    priced = [fee for fee in fees if fee.amount_gbp is not None]
    hire_wording = [
        next(t for t in (fee.includes, fee.day_type) if t and _HIRE_RE.search(t))
        for fee in priced
        if any(t and _HIRE_RE.search(t) for t in (fee.includes, fee.day_type))
    ]
    # Venue hire only when *every* priced fee is described as hire; one
    # exclusive-use option beside ordinary ceremony fees is not enough.
    if priced and len(hire_wording) == len(priced):
        return (RoomType.VENUE_HIRE, "fee_wording", f"Fee wording: '{hire_wording[0]}'.")
    # Price alone is not enough when the room seats more than a statutory
    # ceremony's couple and two witnesses (a cheap Monday slot in a 10-seat room).
    small = room.capacity_total is None or room.capacity_total <= STATUTORY_MAX_CAPACITY
    if lowest_day_fee is not None and lowest_day_fee <= STATUTORY_PRICE_CEILING and small:
        guests = (
            f" for up to {room.capacity_total} people" if room.capacity_total is not None else ""
        )
        return (
            RoomType.STATUTORY,
            "price_pattern",
            f"Cheapest fee £{lowest_day_fee:,.2f}{guests}, in line with the statutory "
            "register office fee; not labelled as statutory by the council.",
        )
    return (
        RoomType.CEREMONY_ROOM,
        "default",
        "Not marked statutory and no venue-hire wording in its fees.",
    )


# --------------------------------------------------------------------------- #
# The file
# --------------------------------------------------------------------------- #

ROOM_TYPES_HEADER = """\
# What kind of ceremony each room is for (see londonrooms.room_types).
#
# `type` is a PROPOSAL until approved. `basis` says where it came from:
#   council_flag   the council describes the room as simple/statutory
#   room_name      the council's own room name says statutory/simple
#   fee_wording    the room's fee wording mentions hire or exclusive use
#   price_pattern  inferred from price only: check these first
#   default        none of the above, so an ordinary ceremony room
#
# Edit `type` if a proposal is wrong, then approve:
#   londonrooms room-types approve --room <room-id> --by "Your Name"
#   londonrooms room-types approve --all --by "Your Name"
#
# Unapproved entries are never shown on the site.
"""


def load_room_types(path: Path) -> list[RoomTypeEntry]:
    if not path.exists():
        return []
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        entries = [RoomTypeEntry.model_validate(item) for item in raw.get("rooms") or []]
    except (yaml.YAMLError, ValidationError, AttributeError) as exc:
        raise RoomTypeError(f"{path}: {exc}") from exc
    ids = [entry.room_id for entry in entries]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise RoomTypeError(f"{path}: duplicate room ids: {', '.join(duplicates)}")
    return entries


def write_room_types(path: Path, entries: list[RoomTypeEntry]) -> None:
    body = yaml.safe_dump(
        {"rooms": [entry.model_dump(mode="json") for entry in entries]},
        sort_keys=False,
        allow_unicode=True,
        width=100,
    )
    path.write_text(ROOM_TYPES_HEADER + "\n" + body, encoding="utf-8")


def sync_room_types(
    entries: list[RoomTypeEntry],
    proposals: list[tuple[Room, RoomType, Basis, str]],
) -> list[RoomTypeEntry]:
    """Add a proposal for every room without an entry; existing entries are kept.

    Entries for rooms that are no longer verified are dropped.
    """
    by_id = {entry.room_id: entry for entry in entries}
    current = {room.id for room, *_ in proposals}
    result = [entry for entry in entries if entry.room_id in current]
    for room, room_type, basis, reason in proposals:
        if room.id in by_id:
            continue
        result.append(
            RoomTypeEntry(
                room_id=room.id,
                authority_id=room.authority_id,
                room_name=room.room_name,
                type=room_type,
                basis=basis,
                reason=reason,
            )
        )
    return result


def approve_room_types(
    path: Path,
    *,
    by: str,
    room_id: str | None = None,
    approve_all: bool = False,
    today: date | None = None,
) -> list[RoomTypeEntry]:
    """Approve one entry, or every unapproved entry; returns those approved."""
    if (room_id is None) == (not approve_all):
        raise RoomTypeError("give exactly one of a room id or --all")
    entries = load_room_types(path)
    stamp = today or datetime.now(UTC).date()
    approved: list[RoomTypeEntry] = []
    for index, entry in enumerate(entries):
        wanted = approve_all and not entry.approved or entry.room_id == room_id
        if not wanted:
            continue
        entries[index] = entry.model_copy(update={"approved_by": by, "approved_at": stamp})
        approved.append(entries[index])
    if room_id is not None and not approved:
        raise RoomTypeError(f"no room '{room_id}' in {path}")
    write_room_types(path, entries)
    return approved


def approved_types_by_room(entries: list[RoomTypeEntry]) -> dict[str, RoomType]:
    return {entry.room_id: entry.type for entry in entries if entry.approved}
