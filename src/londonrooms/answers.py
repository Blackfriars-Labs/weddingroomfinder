"""Answer-first sentences: the one or two sentences at the top of a guide or
council page that answer its question outright, so a reader (or an AI
assistant quoting the page) gets the fact, its validity and its source in
one place.

Every sentence is assembled from the same verified data as the tables below
it: a figure, the room and council it belongs to, the council's own words for
what it covers, and the dates it is valid. When the data cannot answer, the
function returns None and the page says nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from londonrooms.guides import CouncilCost, GuideRow
    from londonrooms.models import FeeEntry, Room
    from londonrooms.site import AuthorityPage


def _validity(fee: FeeEntry, others: Sequence[FeeEntry]) -> str:
    from londonrooms.site import _validity_text

    text = _validity_text(fee, list(others))
    if text.startswith("Current price"):
        return "the council's current price" + text.removeprefix("Current price")
    if text.startswith("From"):
        return "valid f" + text.removeprefix("F")
    return f"valid {text}" if text else ""


def fee_phrase(fee: FeeEntry, others: Sequence[FeeEntry], room: Room, council: str | None) -> str:
    """ "£61 for The Elizabeth Room (Wandsworth), for “Monday”, valid ..."."""
    from londonrooms.fee_view import money

    covers = ", ".join(part for part in (fee.day_type, fee.time_band) if part)
    where = f" ({council})" if council else ""
    amount = money(fee.amount_gbp) if fee.amount_gbp is not None else "A fee"
    parts = [f"{amount} for {room.room_name}{where}"]
    if covers:
        parts.append(f"for “{covers}”")
    validity = _validity(fee, others)
    if validity:
        parts.append(validity)
    return ", ".join(parts)


def _short(name: str) -> str:
    from londonrooms.site import short_council

    return short_council(name)


def lowest_fee_answer(rows: Sequence[GuideRow], what: str) -> str | None:
    """ "The lowest {what} in London is £61 for ...". ``rows`` cheapest first."""
    if not rows or rows[0].fee is None:
        return None
    top = rows[0]
    assert top.fee is not None
    return (
        f"The lowest {what} in London is "
        f"{fee_phrase(top.fee, top.others, top.room, _short(top.authority_name))}."
    )


def count_answer(rows: Sequence[GuideRow], what: str) -> str | None:
    if not rows:
        return None
    noun = "room publishes" if len(rows) == 1 else "rooms publish"
    return f"{len(rows)} London register office {noun} {what}."


def largest_room_answer(rows: Sequence[GuideRow], minimum: int) -> str | None:
    """rows: largest first."""
    if not rows or rows[0].room.capacity_total is None:
        return None
    top = rows[0]
    rooms = "room has" if len(rows) == 1 else "rooms have"
    return (
        f"The largest London register office ceremony room is {top.room.room_name} "
        f"({_short(top.authority_name)}), with a stated capacity of {top.room.capacity_total}. "
        f"{len(rows)} {rooms} a stated capacity of {minimum} or more."
    )


def cost_range_answer(costs: Sequence[CouncilCost]) -> str | None:
    """costs: lowest first, as the cost guide lists them."""
    priced = [c for c in costs if c.lowest.fee is not None and c.highest.fee is not None]
    if not priced:
        return None
    low = min(priced, key=lambda c: (c.lowest.fee.amount_gbp, c.authority_name))  # type: ignore[union-attr]
    high = max(priced, key=lambda c: (c.highest.fee.amount_gbp, c.authority_name))  # type: ignore[union-attr]
    assert low.lowest.fee is not None and high.highest.fee is not None
    lo = fee_phrase(low.lowest.fee, low.lowest.others, low.lowest.room, _short(low.authority_name))
    hi = fee_phrase(
        high.highest.fee, high.highest.others, high.highest.room, _short(high.authority_name)
    )
    return (
        f"Across {len(priced)} London councils, register office ceremony fees run from {lo}, "
        f"to {hi}."
    )


def area_answer(areas: Sequence[tuple[str, Sequence[GuideRow]]]) -> str | None:
    """ "The lowest ceremony fee in Central London is £62 for ...; in East London ..."."""
    from londonrooms.fee_view import money

    parts = []
    for area, rows in areas:
        fee = rows[0].fee if rows else None
        if fee is not None and fee.amount_gbp is not None:
            top = rows[0]
            parts.append(
                f"{area} London {money(fee.amount_gbp)} "
                f"({top.room.room_name}, {_short(top.authority_name)})"
            )
    if not parts:
        return None
    return (
        "The lowest register office ceremony fee in each part of London: " + "; ".join(parts) + "."
    )


def council_answer(page: AuthorityPage, rows: Sequence[GuideRow]) -> str | None:
    """The opening of a council page: its rooms, its fee range, its largest
    room. ``rows`` holds each room's qualifying fees (any order)."""
    council = _short(page.authority.name)
    rooms = [rp.room for rp in page.rooms]
    if not rooms:
        return None
    count = "one ceremony room" if len(rooms) == 1 else f"{len(rooms)} ceremony rooms"
    sentences = [f"WeddingRoomFinder lists {count} for {council}."]
    priced = sorted(
        (r for r in rows if r.fee is not None),
        key=lambda r: (r.fee.amount_gbp, r.fee.id),  # type: ignore[union-attr]
    )
    if priced:
        low, high = priced[0], priced[-1]
        assert low.fee is not None and high.fee is not None
        lo = fee_phrase(low.fee, low.others, low.room, None)
        if low.fee.amount_gbp == high.fee.amount_gbp:
            sentences.append(f"Its ceremony fee is {lo}.")
        else:
            hi = fee_phrase(high.fee, high.others, high.room, None)
            sentences.append(f"Its ceremony fees run from {lo}, to {hi}.")
    sized = [room for room in rooms if room.capacity_total is not None]
    if sized:
        biggest = max(sized, key=lambda room: (room.capacity_total or 0, room.room_name))
        if len(rooms) == 1:
            sentences.append(f"The room has a stated capacity of {biggest.capacity_total}.")
        else:
            sentences.append(
                f"The largest is {biggest.room_name}, with a stated capacity of "
                f"{biggest.capacity_total}."
            )
    return " ".join(sentences)
