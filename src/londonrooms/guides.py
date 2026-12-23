"""Guide pages for common searches ("cheapest register office wedding in
London", "Saturday", "large groups", "how much"), built from the published
data only.

Every fee listed is a verified fee valid on the build date, shown with its
validity period and the council's own wording for what it covers. Fees for
venues that charge their own hire on top are left out: their total is not
published. Nothing is estimated: a room without a qualifying fee is not
listed, and a capacity the council does not state is left blank.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING

from londonrooms.fee_view import excludes_hire, is_surcharge
from londonrooms.regions import LONDON, Region

if TYPE_CHECKING:
    from londonrooms.models import FeeEntry, Room
    from londonrooms.site import AuthorityPage, SiteData

#: Rooms holding at least this many people make the "larger weddings" guide.
LARGE_ROOM_MIN = 50
#: The fee guides list this many rooms; the comparison table has them all.
TOP_ROWS = 25

#: Councils whose fees the guides leave out, and why. Their fees still show on
#: their own room and council pages. Remove an entry once a current council
#: page confirms the fees again.
FEES_LEFT_OUT = {
    "hillingdon": "no current council page confirms its fees (December 2026)",
}


@dataclass(frozen=True)
class GuideRow:
    """One room in a guide table, with the fee that put it there."""

    room: Room
    authority_id: str
    authority_name: str
    fee: FeeEntry | None
    #: The room's other fees, so the validity text can say when a fee ends.
    others: list[FeeEntry] = field(default_factory=list)


@dataclass(frozen=True)
class CouncilCost:
    """The lowest and highest qualifying fee one council publishes."""

    authority_id: str
    authority_name: str
    lowest: GuideRow
    highest: GuideRow
    rooms: int


@dataclass(frozen=True)
class Guide:
    slug: str
    title: str
    description: str
    kind: str


def guides_for(region: Region) -> list[Guide]:
    """The guides of one region, their wording and addresses taken from it."""
    adj, place, slug = region.adjective, region.name, region.id
    return [
        Guide(
            slug=f"cheapest-register-office-wedding-{slug}",
            title=f"The lowest register office ceremony fees in {place}",
            description=(
                f"{adj} register office ceremony rooms by their lowest published fee, "
                "cheapest first, each with its dates and the council's own wording."
            ),
            kind="cheapest",
        ),
        Guide(
            slug=f"saturday-register-office-wedding-{slug}",
            title=f"Register office weddings on a Saturday in {place}",
            description=(
                f"{adj} register office rooms that hold ceremonies on Saturdays, "
                "with each room's lowest published Saturday fee and its dates."
            ),
            kind="saturday",
        ),
        Guide(
            slug=f"sunday-register-office-wedding-{slug}",
            title=f"Register office weddings on a Sunday in {place}",
            description=(
                f"{adj} register office rooms that publish a Sunday ceremony fee, "
                "with each room's lowest Sunday fee and its dates."
            ),
            kind="sunday",
        ),
        Guide(
            slug=f"register-office-wedding-larger-groups-{slug}",
            title=f"{adj} register office rooms for larger weddings",
            description=(
                f"{adj} register office ceremony rooms that hold {LARGE_ROOM_MIN} people or more, "
                "largest first, as each council states it."
            ),
            kind="large",
        ),
        Guide(
            slug=f"register-office-wedding-cost-{slug}",
            title=f"How much a register office wedding costs in {place}",
            description=(
                f"The lowest and highest ceremony fee each {adj} council publishes for its "
                "register office rooms, with the dates each fee applies."
            ),
            kind="cost",
        ),
        *(
            [
                Guide(
                    slug=f"cheapest-register-office-wedding-by-area-{slug}",
                    title=f"The lowest register office fees in each part of {place}",
                    description=(
                        f"The {adj} register office rooms with the lowest published "
                        f"ceremony fee in {region.areas_phrase()}, with their dates."
                    ),
                    kind="area",
                )
            ]
            if region.areas
            else []
        ),
    ]


GUIDES = guides_for(LONDON)

#: Rooms listed per part of London in the area guide.
AREA_ROWS = 5


def _valid_on(fee: FeeEntry, on: date) -> bool:
    return (fee.valid_from is None or fee.valid_from <= on) and (
        fee.valid_to is None or on <= fee.valid_to
    )


def qualifying_fees(fees: list[FeeEntry], on: date, day: str | None = None) -> list[FeeEntry]:
    """Priced fees valid on ``on`` (for ``day`` when given), without the ones
    that leave out a venue's own hire charge or are a charge on top of the
    ceremony fee (e.g. a bank holiday supplement)."""
    return [
        fee
        for fee in fees
        if fee.amount_gbp is not None
        and _valid_on(fee, on)
        and not excludes_hire(fee)
        and not is_surcharge(fee)
        and (day is None or day in (fee.day_type_normalised or []))
    ]


def _rooms(pages: list[AuthorityPage]) -> list[tuple[AuthorityPage, Room, list[FeeEntry]]]:
    return [(page, rp.room, rp.fees) for page in pages for rp in page.rooms]


def _guide_fees(
    page: AuthorityPage, fees: list[FeeEntry], on: date, day: str | None = None
) -> list[FeeEntry]:
    return [] if page.authority_id in FEES_LEFT_OUT else qualifying_fees(fees, on, day)


def _lowest_rows(site: SiteData, on: date, day: str | None) -> list[GuideRow]:
    rows = []
    for page, room, fees in _rooms(site.authorities):
        found = _guide_fees(page, fees, on, day)
        if found:
            fee = min(found, key=lambda f: (f.amount_gbp, f.id))
            rows.append(GuideRow(room, page.authority_id, page.authority.name, fee, fees))
    return sorted(rows, key=lambda r: (r.fee.amount_gbp, r.authority_name, r.room.room_name))  # type: ignore[union-attr]


def cheapest_rows(site: SiteData, on: date) -> list[GuideRow]:
    """The TOP_ROWS rooms with the lowest qualifying fee, cheapest first."""
    return _lowest_rows(site, on, None)[:TOP_ROWS]


def saturday_rows(site: SiteData, on: date) -> list[GuideRow]:
    """The TOP_ROWS rooms with the lowest qualifying Saturday fee, cheapest first."""
    return _lowest_rows(site, on, "saturday")[:TOP_ROWS]


def sunday_rows(site: SiteData, on: date) -> list[GuideRow]:
    """Every room with a qualifying Sunday fee, cheapest first."""
    return _lowest_rows(site, on, "sunday")


def area_rows(
    site: SiteData, on: date, region: Region = LONDON
) -> list[tuple[str, list[GuideRow]]]:
    """For each part of the region, its AREA_ROWS cheapest rooms."""
    rows = _lowest_rows(site, on, None)
    return [
        (area, [r for r in rows if region.area_of(r.authority_id) == area][:AREA_ROWS])
        for area in region.areas
        if any(region.area_of(r.authority_id) == area for r in rows)
    ]


def large_rows(site: SiteData, on: date) -> list[GuideRow]:
    """Rooms the council says hold LARGE_ROOM_MIN or more, largest first,
    with their lowest qualifying fee when they have one."""
    rows = []
    for page, room, fees in _rooms(site.authorities):
        if room.capacity_total is not None and room.capacity_total >= LARGE_ROOM_MIN:
            found = _guide_fees(page, fees, on)
            fee = min(found, key=lambda f: (f.amount_gbp, f.id)) if found else None
            rows.append(GuideRow(room, page.authority_id, page.authority.name, fee, fees))
    return sorted(rows, key=lambda r: (-(r.room.capacity_total or 0), r.room.room_name))


def council_costs(site: SiteData, on: date) -> list[CouncilCost]:
    """Per council, its lowest and highest qualifying fee across its rooms."""
    result = []
    for page in site.authorities:
        rows = [
            GuideRow(rp.room, page.authority_id, page.authority.name, fee, rp.fees)
            for rp in page.rooms
            for fee in _guide_fees(page, rp.fees, on)
        ]
        if not rows:
            continue
        by_amount = sorted(rows, key=lambda r: (r.fee.amount_gbp, r.fee.id))  # type: ignore[union-attr]
        result.append(
            CouncilCost(
                page.authority_id,
                page.authority.name,
                lowest=by_amount[0],
                highest=by_amount[-1],
                rooms=len({r.room.id for r in rows}),
            )
        )
    return sorted(result, key=lambda c: (c.lowest.fee.amount_gbp, c.authority_name))  # type: ignore[union-attr]
