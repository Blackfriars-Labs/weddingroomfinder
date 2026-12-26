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

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from londonrooms.fee_view import fee_options, open_days
from londonrooms.regions import LONDON, Region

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

    return short_council(name).removesuffix(" City Council")


def lowest_fee_answer(rows: Sequence[GuideRow], what: str, region: Region = LONDON) -> str | None:
    """ "The lowest {what} in London is £61 for ...". ``rows`` cheapest first."""
    if not rows or rows[0].fee is None:
        return None
    top = rows[0]
    assert top.fee is not None
    return (
        f"The lowest {what} in {region.name} is "
        f"{fee_phrase(top.fee, top.others, top.room, _short(top.authority_name))}."
    )


def count_answer(rows: Sequence[GuideRow], what: str, region: Region = LONDON) -> str | None:
    if not rows:
        return None
    noun = "room publishes" if len(rows) == 1 else "rooms publish"
    return f"{len(rows)} {region.adjective} register office {noun} {what}."


def largest_room_answer(
    rows: Sequence[GuideRow], minimum: int, region: Region = LONDON
) -> str | None:
    """rows: largest first."""
    if not rows or rows[0].room.capacity_total is None:
        return None
    top = rows[0]
    rooms = "room has" if len(rows) == 1 else "rooms have"
    return (
        f"The largest {region.adjective} register office ceremony room is {top.room.room_name} "
        f"({_short(top.authority_name)}), with a stated capacity of {top.room.capacity_total}. "
        f"{len(rows)} {rooms} a stated capacity of {minimum} or more."
    )


def cost_range_answer(costs: Sequence[CouncilCost], region: Region = LONDON) -> str | None:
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
        f"Across {len(priced)} {region.adjective} councils, "
        f"register office ceremony fees run from {lo}, to {hi}."
    )


def area_answer(
    areas: Sequence[tuple[str, Sequence[GuideRow]]], region: Region = LONDON
) -> str | None:
    """ "The lowest ceremony fee in Central London is £62 for ...; in East London ..."."""
    from londonrooms.fee_view import money

    parts = []
    for area, rows in areas:
        fee = rows[0].fee if rows else None
        if fee is not None and fee.amount_gbp is not None:
            top = rows[0]
            parts.append(
                f"{region.area_label(area)} {money(fee.amount_gbp)} "
                f"({top.room.room_name}, {_short(top.authority_name)})"
            )
    if not parts:
        return None
    return (
        f"The lowest register office ceremony fee in each part of {region.name}: "
        + "; ".join(parts)
        + "."
    )


def council_answer(page: AuthorityPage, rows: Sequence[GuideRow]) -> str | None:
    """The opening of a council page: its rooms, its fee range, its largest
    room. ``rows`` holds each room's qualifying fees (any order)."""
    council = _short(page.authority.name)
    rooms = [rp.room for rp in page.rooms]
    if not rooms:
        return None
    # The official name, and the one many people use.
    kind = "register office (or “registry office”) ceremony"
    count = f"one {kind} room" if len(rooms) == 1 else f"{len(rooms)} {kind} rooms"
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


# --------------------------------------------------------------------------- #
# Council questions and answers
# --------------------------------------------------------------------------- #

#: Yes/no room facts asked about on council pages:
#: (key, question, phrase when allowed, phrase when not).
_FACT_QUESTIONS = (
    (
        "music",
        "Can we have music at our ceremony in {council}?",
        "music is allowed in {rooms}",
        "music is not allowed in {rooms}",
    ),
    (
        "personal_vows",
        "Can we say our own vows in {council}?",
        "personal vows are allowed in {rooms}",
        "personal vows are not allowed in {rooms}",
    ),
    (
        "step_free_access",
        "Which {council} ceremony rooms have step-free access?",
        "{rooms} {has} step-free access",
        "{rooms} {does_not} have step-free access",
    ),
)


def _join(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _day_is_unclear(room: Room, fees: Sequence[FeeEntry], day: str) -> bool:
    """The council prices this day, but the days it states for the room leave it out."""
    return day in open_days(room, fee_options(fees)).unclear


def _day_answer(rows: Sequence[GuideRow], day_name: str) -> str | None:
    priced = sorted(
        (r for r in rows if r.fee is not None),
        key=lambda r: (r.fee.amount_gbp, r.fee.id),  # type: ignore[union-attr]
    )
    if not priced:
        return None
    sure = [r for r in priced if not _day_is_unclear(r.room, r.others, day_name.lower())]
    if not sure:
        low = priced[0]
        assert low.fee is not None
        return (
            f"Check with the council: it publishes a {day_name} fee, but the days it states "
            f"for the room leave {day_name} out. The lowest is "
            f"{fee_phrase(low.fee, low.others, low.room, None)}."
        )
    priced = sure
    rooms = len({r.room.id for r in priced})
    low = priced[0]
    assert low.fee is not None
    room_word = "room publishes" if rooms == 1 else "rooms publish"
    which = "The lowest is" if len(priced) > 1 else "It is"
    return (
        f"Yes: {rooms} {room_word} a {day_name} fee. {which} "
        f"{fee_phrase(low.fee, low.others, low.room, None)}."
    )


def council_faq(page: AuthorityPage, on: date) -> list[tuple[str, str]]:
    """Questions a couple asks about one council, each answered only from
    its verified data. A question the data cannot answer is left out."""
    from londonrooms.fee_view import money
    from londonrooms.guides import GuideRow, qualifying_fees

    council = _short(page.authority.name)
    faq: list[tuple[str, str]] = []

    def rows(day: str | None) -> list[GuideRow]:
        return [
            GuideRow(rp.room, page.authority_id, page.authority.name, fee, rp.fees)
            for rp in page.rooms
            for fee in qualifying_fees(rp.fees, on, day)
        ]

    opening = council_answer(page, rows(None))
    all_rows = rows(None)
    if opening and all_rows:
        fees = [s for s in opening.split(". ") if s.startswith("Its ceremony fee")]
        if fees:
            faq.append(
                (
                    f"How much does a register office wedding cost in {council}?",
                    fees[0]
                    .replace("Its ceremony fee is", "The ceremony fee is", 1)
                    .replace("Its ceremony fees", "Ceremony fees", 1)
                    .rstrip(".")
                    + ".",
                )
            )
    for day in ("Saturday", "Sunday"):
        answer = _day_answer(rows(day.lower()), day)
        if answer:
            faq.append((f"Can we get married on a {day} in {council}?", answer))

    sized = sorted(
        (rp.room for rp in page.rooms if rp.room.capacity_total is not None),
        key=lambda room: (-(room.capacity_total or 0), room.room_name),
    )
    if sized:
        listed = "; ".join(f"{room.room_name}, {room.capacity_total}" for room in sized)
        faq.append(
            (
                f"How many guests can come to a register office wedding in {council}?",
                f"The council states these capacities: {listed}.",
            )
        )

    notice = [
        f
        for f in page.notice_fees
        if f.amount_gbp is not None
        and (f.valid_from is None or f.valid_from <= on)
        and (f.valid_to is None or on <= f.valid_to)
    ]
    if notice:
        parts = []
        for f in sorted(notice, key=lambda f: (f.amount_gbp, f.id)):
            label = f" {f.label}" if f.label else ""
            repeats = f.day_type and f.label and f.day_type.lower() in f.label.lower()
            day = f" ({f.day_type})" if f.day_type and not repeats else ""
            validity = _validity(f, notice)  # type: ignore[arg-type]
            when = f", {validity}" if validity else ""
            parts.append(f"{money(f.amount_gbp)}{label}{day}{when}")  # type: ignore[arg-type]
        faq.append(
            (
                f"How much does it cost to give notice in {council}?",
                f"If you live in {council}: " + "; ".join(parts) + ".",
            )
        )

    terms = page.booking_terms
    if terms is not None and terms.deposit_gbp_or_pct:
        deposit = terms.deposit_gbp_or_pct.strip().rstrip(".")
        if re.fullmatch(r"£?\d+(\.\d{1,2})?", deposit):
            said = f"a deposit of {money(Decimal(deposit.lstrip('£')))}"
        else:
            said = f"this about the deposit: {deposit}"
        faq.append(
            (
                f"Is there a deposit to book a ceremony in {council}?",
                f"The council's booking terms give {said}.",
            )
        )

    for key, question, yes, no in _FACT_QUESTIONS:
        # Rooms grouped by answer and by the council's condition, so a shared
        # condition is said once, after the phrase it qualifies.
        groups: dict[tuple[bool, str], list[str]] = {}
        for rp in page.rooms:
            fact = rp.facts.get(key)
            if fact is not None:
                groups.setdefault((fact.value, fact.condition or ""), []).append(rp.room.room_name)
        if not groups:
            continue
        parts = []
        for (value, condition), names in sorted(groups.items(), key=lambda g: not g[0][0]):
            phrase = (yes if value else no).format(
                rooms=_join(names),
                has="has" if len(names) == 1 else "have",
                does_not="does not" if len(names) == 1 else "do not",
            )
            parts.append(phrase + (f" ({condition})" if condition else ""))
        parts[0] = "the council says " + parts[0]
        answer = "; ".join(parts)
        faq.append((question.format(council=council), answer[0].upper() + answer[1:] + "."))
    return faq


def faq_structured_data(faq: Sequence[tuple[str, str]]) -> dict[str, object]:
    """schema.org FAQPage for the questions shown on the page."""
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": question,
                "acceptedAnswer": {"@type": "Answer", "text": answer},
            }
            for question, answer in faq
        ],
    }
