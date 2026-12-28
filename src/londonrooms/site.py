"""Phase 5: static site generation from verified records only.

Project rule 4 ("only verified rows are published") is re-asserted here rather
than trusted: every record read from ``data/verified/<authority>.json`` must
already carry ``meta.status=verified``, or the build fails loudly instead of
silently publishing something a human never approved.

The site is plain, server-rendered HTML — one room page, one authority page,
and an index built around a single dense, sortable/filterable room comparison
table (plus a booking-terms table) — built with Jinja2 from the same pydantic
models that validate the data, with a little vanilla JS for sort/filter/day
lookup on the index page. No client-side framework; see the README for why.
"""

from __future__ import annotations

import base64
import calendar
import hashlib
import json
import math
import re
import shutil
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from londonrooms.answers import faq_structured_data
from londonrooms.constants import (
    GOV_UK_FROM_ABROAD_URL,
    GOV_UK_GIVE_NOTICE_URL,
    GOV_UK_MARRIAGE_VENUES_URL,
    GOV_UK_NOTICE_DOCUMENTS_URL,
    GOV_UK_PLAN_CEREMONY_URL,
    GUIDE_CHECKED_ON,
    MYGOV_GETTING_MARRIED_URL,
    NI_GUIDE_CHECKED_ON,
    NIDIRECT_CIVIL_CEREMONY_URL,
    NIDIRECT_CIVIL_PARTNERSHIP_URL,
    NIDIRECT_GIVE_NOTICE_URL,
    NIDIRECT_IMMIGRATION_URL,
    NIDIRECT_MARRIAGE_GUIDANCE_URL,
    NIDIRECT_RELIGIOUS_URL,
    NRS_ARRANGEMENTS_URL,
    NRS_FEES_DOCUMENTS_URL,
    NRS_NON_UK_URL,
    NRS_SENDING_DOCUMENTS_URL,
    SCOTLAND_GUIDE_CHECKED_ON,
    SITE_DISCLAIMER,
    SITE_DISCLAIMER_TEMPLATE,
)
from londonrooms.council_emails import CouncilEmail, approved_council_emails
from londonrooms.fee_notes import FeeNote, approved_fee_notes
from londonrooms.fee_view import (
    ALL_DAYS,
    DAY_ORDER,
    TABLE_COLUMNS,
    DaylessPrice,
    FeeOption,
    OpenDays,
    TableCell,
    dayless_options,
    dayless_price,
    fee_options,
    is_surcharge,
    lowest_offer,
    money,
    offers,
    open_days,
    table_cell,
)
from londonrooms.indexnow import public_paths, write_indexnow_files
from londonrooms.locations import (
    GeocodeCache,
    LocationEntry,
    approved_entries_by_room,
    approved_sites_by_room,
    normalise_postcode,
    room_postcode,
)
from londonrooms.models import (
    ApprovedVenueFee,
    Authority,
    BookingTerms,
    CouncilFact,
    FeeEntry,
    NoticeGuidance,
    RecordStatus,
    Room,
    RoomFact,
)
from londonrooms.photos import (
    PhotoSource,
    PhotoStore,
    approved_photo_sources,
    with_photo_sources,
    write_web_photos,
)
from londonrooms.regions import LONDON, OTHER_AREA, REGIONS, Region, region_of_authority
from londonrooms.registry import Registry, RegistryError
from londonrooms.review import RECORD_KINDS, load_verified
from londonrooms.room_reviews import RoomReview, room_ratings
from londonrooms.room_types import (
    ROOM_TYPE_DESCRIPTIONS,
    RoomType,
    RoomTypeEntry,
    approved_types_by_room,
)

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_STATIC_DIR = _TEMPLATES_DIR / "static"
#: Outlines of the UK's regions for the region picker (scripts/make_region_map.py).
_UK_REGIONS_PATH = Path(__file__).parent / "uk_regions.json"

#: The shape in uk_regions.json that stands for each site region on the map.
_MAP_SHAPE = {
    "london": "london",
    "midlands": "midlands",
    "north": "north",
    "south-east": "south-east",
    "south-west": "south-west",
    "scotland": "scotland",
    "northern-ireland": "northern-ireland",
}


def region_map(
    current: Region, built: list[Region], prefix: str, page: str = ""
) -> dict[str, Any] | None:
    """The UK map beside a region's home (or map) page heading: every region
    of the UK, the page's own highlighted, the others built into this site as
    links, the rest marked "coming soon". ``prefix`` leads to the site root;
    ``page`` (e.g. "map/") makes each link go to that page of the region.
    None while the site has a single region."""
    if len(built) < 2:
        return None
    outlines = json.loads(_UK_REGIONS_PATH.read_text(encoding="utf-8"))
    pages = {_MAP_SHAPE[one.id]: one for one in built}

    def shape(key: str, d: str, name: str) -> dict[str, Any]:
        one = pages.get(key)
        if one is None:
            short = name.removeprefix("the ")
            return {
                "d": d,
                "label": f"{short[0].upper()}{short[1:]}: coming soon",
                "name": f"{short[0].upper()}{short[1:]} (coming soon)",
                "state": "soon",
            }
        return {
            "d": d,
            "name": one.name.removeprefix("the "),
            "label": f"{one.name[0].upper()}{one.name[1:]}",
            "state": "current" if one is current else "live",
            "href": None if one is current else _region_home(one, prefix) + page,
        }

    shapes = [shape(item["id"], item["d"], item["name"]) for item in outlines["regions"]]
    return {
        "view_box": outlines["view_box"],
        "shapes": shapes,
        "ring": next((_ring(item["d"]) for item in shapes if item["state"] == "current"), None),
    }


def _ring(d: str) -> dict[str, float] | None:
    """A circle drawn around the page's region when its shape is too small to
    spot on the map (London); none for a large one."""
    numbers = [float(n) for n in re.findall(r"-?[\d.]+", d)]
    xs, ys = numbers[0::2], numbers[1::2]
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    if max(width, height) > 40:
        return None
    return {
        "cx": round((max(xs) + min(xs)) / 2, 1),
        "cy": round((max(ys) + min(ys)) / 2, 1),
        "r": round(max(width, height) / 2 + 11, 1),
    }


def _region_home(one: Region, prefix: str) -> str:
    return f"{prefix}/" if one is LONDON else f"{prefix}/{one.id}/"


class SiteError(Exception):
    """A build-time violation of the publication rules, or a missing input."""


@dataclass
class FactView:
    """One yes/no fact about a room, with where it comes from."""

    value: bool
    source_url: str
    condition: str | None = None
    #: The council's words, shown as a tooltip.
    snippet: str | None = None


#: Capacity wording that leaves the couple out of the figure. "22 guests plus
#: the couple" is not one: the recorded total adds them (24).
_COUPLE_LEFT_OUT_RE = re.compile(
    r"^plus the couple"
    r"|\bnot (?:including )?(?:\([^)]*)?the couple|does not include the couple"
    r"|in addition to the couple|the couple, registrars and .* do not count",
)
_COUPLE_COUNTED_RE = re.compile(
    r"couple|partner|getting married|people|persons|party|attend|standing"
)


def capacity_unit(includes: str | None) -> str:
    """ "guests" or "people": a figure that counts the couple is not a number of guests."""
    text = (includes or "").lower()
    if _COUPLE_LEFT_OUT_RE.search(text) or not _COUPLE_COUNTED_RE.search(text):
        return "guests"
    return "people"


def day_text(text: str) -> str:
    """A bookable-days entry as words: "bank_holiday" -> "bank holidays"."""
    if text == "bank_holiday":
        return "bank holidays"
    return text.capitalize() if text in DAY_ORDER else text


#: Room facts shown on room pages, in display order: (key, label, Room field).
ROOM_FACTS: tuple[tuple[str, str, str], ...] = (
    ("step_free_access", "Step-free access", "step_free_access"),
    ("music", "Music allowed", "music_allowed"),
    ("personal_vows", "Personal vows allowed", "personal_vows_allowed"),
)


@dataclass
class RoomPage:
    """A room and the fees/notices that reference it."""

    room: Room
    fees: list[FeeEntry] = field(default_factory=list)
    notices: list[NoticeGuidance] = field(default_factory=list)
    #: Step-free access, music, personal vows: the room record's own value when
    #: it has one, else a verified RoomFact. Absent when nothing is stated.
    facts: dict[str, FactView] = field(default_factory=dict)
    #: Every verified record shown on the room page, for its dates.
    records: list[Any] = field(default_factory=list)


@dataclass
class AuthorityPage:
    """Everything published for one authority."""

    authority: Authority
    rooms: list[RoomPage] = field(default_factory=list)
    booking_terms: BookingTerms | None = None
    #: Registrar-attendance fees for ceremonies at approved (licensed) venues.
    approved_venue_fees: list[ApprovedVenueFee] = field(default_factory=list)
    #: Verified phone numbers, email addresses and notice fees.
    council_facts: list[CouncilFact] = field(default_factory=list)
    #: Every verified record in the council's file, for the page's dates.
    records: list[Any] = field(default_factory=list)

    @property
    def phones(self) -> list[CouncilFact]:
        return [f for f in self.council_facts if f.fact == "phone"]

    @property
    def emails(self) -> list[CouncilFact]:
        return [f for f in self.council_facts if f.fact == "email"]

    @property
    def notice_fees(self) -> list[CouncilFact]:
        return [f for f in self.council_facts if f.fact == "notice_fee"]

    @property
    def authority_id(self) -> str:
        return self.authority.id


@dataclass(frozen=True)
class OtherSite:
    """Another office where a room is offered at the same price, with its pin."""

    building: str
    postcode: str
    lat: float
    lng: float
    source_url: str


@dataclass
class IndexRow:
    """One row of the index's room comparison table."""

    authority_name: str
    authority_id: str
    room_id: str
    room_name: str
    image_url: str | None
    capacity_total: int | None
    monday_to_thursday_fee: Decimal | None
    friday_fee: Decimal | None
    saturday_fee: Decimal | None
    sunday_bank_holiday_fee: Decimal | None
    registrar_fee: Decimal | None
    address: str
    building_name: str | None
    #: Days the room holds ceremonies, and days where the council contradicts itself.
    open: OpenDays
    #: Every priced fee with its days and validity, for the date search.
    options: list[FeeOption] = field(default_factory=list)
    #: The four day-column cells (Mon–Thu, Fri, Sat, Sun / bank holiday).
    cells: list[TableCell] = field(default_factory=list)
    #: The cheapest fee that names no day, for rooms with no day prices.
    dayless: DaylessPrice | None = None
    #: The same fees for the date and budget search, when no fee names a day.
    dayless_options: list[FeeOption] = field(default_factory=list)
    #: Prices without a plain day at a room that also has day prices, and the
    #: cheapest one valid today.
    offers: list[FeeOption] = field(default_factory=list)
    offer: FeeOption | None = None
    #: What ``capacity_total`` counts: "guests", or "people" when the council's
    #: figure includes the couple.
    capacity_unit: str = "guests"
    #: Map pin, only when a postcode is known *and* geocoded; never guessed.
    postcode: str | None = None
    lat: float | None = None
    lng: float | None = None
    #: "room_record" (postcode on the verified record) or "location_file"
    #: (approved entry in data/locations.yaml).
    location_basis: str | None = None
    location_source_url: str | None = None
    #: The main site's building, when the room is offered at several offices.
    site_building: str | None = None
    #: The room's other offices (approved location entries after the first),
    #: each pinned on the map and counted for "nearest first".
    other_sites: list[OtherSite] = field(default_factory=list)
    #: Approved entry in data/room_types.yaml; None until a human approves one.
    room_type: RoomType | None = None

    @property
    def area(self) -> str:
        return area_of(self.authority_id)

    @property
    def available_days(self) -> list[str]:
        return self.open.tokens

    @property
    def other_points(self) -> str:
        """The other offices' pins as "lat,lng;lat,lng" for the table's distance sort."""
        return ";".join(f"{site.lat},{site.lng}" for site in self.other_sites)

    @property
    def options_json(self) -> list[list[Any]]:
        return [
            option.to_json() for option in [*self.options, *self.offers] or self.dayless_options
        ]

    @property
    def day_fees(self) -> list[tuple[str, Decimal | None]]:
        return [
            ("Mon–Thu", self.monday_to_thursday_fee),
            ("Friday", self.friday_fee),
            ("Saturday", self.saturday_fee),
            ("Sun / bank holiday", self.sunday_bank_holiday_fee),
        ]

    @property
    def price_from(self) -> PriceFrom | None:
        """The cheapest price in the table cells, for cards: "from £X"."""
        priced = [cell for cell in self.cells if cell.amount is not None]
        if not priced:
            if self.dayless is None:
                return None
            return PriceFrom(
                amount=self.dayless.amount,
                several=self.dayless.several,
                excludes_hire=self.dayless.excludes_hire,
                stale=self.dayless.stale,
                starts=self.dayless.starts,
            )
        amounts = {cell.amount for cell in priced}
        lowest = min(amounts)  # type: ignore[type-var]
        if self.offer is not None and self.offer.amount < lowest:  # type: ignore[operator]
            return PriceFrom(
                amount=self.offer.amount,
                several=True,
                excludes_hire=self.offer.excludes_hire,
                stale=False,
                offer=True,
            )
        return PriceFrom(
            amount=lowest,  # type: ignore[arg-type]
            several=len(amounts) > 1 or any(cell.several for cell in priced),
            excludes_hire=any(cell.excludes_hire for cell in priced if cell.amount == lowest),
            stale=all(cell.stale for cell in priced),
            starts=min((cell.starts for cell in priced if cell.starts), default=None)
            if all(cell.starts for cell in priced)
            else None,
        )

    @property
    def lowest_day_fee(self) -> Decimal | None:
        """The cheapest stated day fee (registrar attendance fee excluded)."""
        stated = [amount for _, amount in self.day_fees if amount is not None]
        return min(stated) if stated else None


@dataclass(frozen=True)
class PriceFrom:
    """A room's cheapest current price, as cards show it."""

    amount: Decimal
    #: Other days or kinds of ceremony cost more: say "from".
    several: bool
    #: The cheapest price leaves out venue hire.
    excludes_hire: bool
    #: Only last-published (ended or not yet started) fees are known.
    stale: bool
    #: When they have not started yet: the day they do.
    starts: date | None = None
    #: The cheapest price is a special offer, not a price for any one day.
    offer: bool = False


#: London's areas: kept for callers that only know London.
LONDON_AREAS: dict[str, tuple[str, ...]] = LONDON.areas


def area_of(authority_id: str) -> str:
    """The area a council is grouped under in its region's search."""
    region = region_of_authority(authority_id) or LONDON
    return region.area_of(authority_id)


@dataclass(frozen=True)
class AreaCouncil:
    name: str
    #: False when no rooms of this council are published yet.
    covered: bool
    #: Name of the covered council whose register office serves this one, if any.
    served_by: str | None = None


@dataclass(frozen=True)
class CouncilArea:
    name: str
    councils: list[AreaCouncil]


def _council_areas(registry: Registry, covered_ids: set[str]) -> list[CouncilArea]:
    grouped: dict[str, list[AreaCouncil]] = {}
    served = _served_elsewhere(registry, covered_ids)
    for authority in registry.authorities:
        grouped.setdefault(area_of(authority.id), []).append(
            AreaCouncil(
                name=authority.name,
                covered=authority.id in covered_ids,
                served_by=served.get(authority.name),
            )
        )
    order = [*LONDON_AREAS, OTHER_AREA]
    return [
        CouncilArea(
            name=area,
            councils=sorted(grouped[area], key=lambda c: short_council(c.name).casefold()),
        )
        for area in order
        if area in grouped
    ]


def _served_elsewhere(registry: Registry, covered_ids: set[str]) -> dict[str, str]:
    """Uncovered council name -> name of the covered council whose register
    office serves it (from the registry's ``served_by``)."""
    names = {a.id: a.name for a in registry.authorities}
    return {
        a.name: names[a.served_by]
        for a in registry.authorities
        if a.id not in covered_ids and a.served_by in covered_ids
    }


@dataclass
class SiteData:
    """Everything the templates render, assembled from every verified authority."""

    authorities: list[AuthorityPage]
    index_rows: list[IndexRow]
    generated_at: datetime
    #: The day the site's "valid today" choices are made for (the build date,
    #: unless a test pins one).
    built_on: date | None = None
    #: Registry authorities with no published rooms yet (names), so the site can say so.
    uncovered: list[str] = field(default_factory=list)
    #: Councils with no rooms of their own whose ceremonies another covered
    #: council holds: (council name, serving council name).
    served_elsewhere: list[tuple[str, str]] = field(default_factory=list)
    #: Every registry council grouped by part of London, for the "where" search.
    areas: list[CouncilArea] = field(default_factory=list)

    @property
    def row_by_id(self) -> dict[str, IndexRow]:
        return {row.room_id: row for row in self.index_rows}

    @property
    def room_type_by_id(self) -> dict[str, RoomType]:
        return {row.room_id: row.room_type for row in self.index_rows if row.room_type}

    @property
    def budget_ceiling(self) -> int:
        """Top of the budget slider: the dearest fee still valid when the site
        was built, rounded up to the next £100 (a typed budget can go higher)."""
        today = self.generated_at.date()
        amounts = [
            option.amount
            for row in self.index_rows
            for option in row.options
            if option.days and (option.valid_to is None or option.valid_to >= today)
        ]
        if not amounts:
            return 1000
        return max(100, math.ceil(max(amounts) / 100) * 100)


def short_council(name: str) -> str:
    """ "London Borough of Hackney" -> "Hackney", "City of London Corporation" ->
    "City of London": the full name stays on the council page."""
    for prefix in ("London Borough of ", "Royal Borough of "):
        if name.startswith(prefix):
            return name[len(prefix) :]
    return name.removesuffix(" Corporation")


_COUNCIL_PREFIX_RE = re.compile(r"^(London Borough of |Royal Borough of |Council of the |The )")
_COUNCIL_SUFFIX_RE = re.compile(
    r"( Metropolitan Borough| Metropolitan District| County Borough| Borough| County| City"
    r"| Metropolitan| District)? (Council|Corporation)$"
)


def place_name(council: str) -> str:
    """The place people search for: "Derby City Council" -> "Derby"."""
    return _COUNCIL_SUFFIX_RE.sub("", _COUNCIL_PREFIX_RE.sub("", council))


#: Search engines cut a page title at about this many characters.
TITLE_MAX = 65
#: Search engines show about this many characters of a page description.
DESCRIPTION_MAX = 160
_SITE_SUFFIX = " — WeddingRoomFinder"


def _first_fitting(texts: Iterable[str], limit: int) -> str | None:
    return next((text for text in texts if len(text) <= limit), None)


def _with_site_name(title: str) -> str:
    """The site's name goes last, and only where it is not cut off: Google
    already shows it above the title."""
    return _first_fitting([title + _SITE_SUFFIX], TITLE_MAX) or title


#: Words of a council's name that do not say which place it is.
_VAGUE_PLACE_WORDS = {
    *("north", "south", "east", "west", "central", "city", "county", "tower", "borders"),
    *("highland", "isle", "isles", "islands", "valley", "thames", "tyne", "upon"),
}


def _names_place(text: str, place: str) -> bool:
    """Whether ``text`` already tells the reader where ``place`` is: "Chelsea
    Old Town Hall" does for Kensington and Chelsea."""
    words = set(re.findall(r"\w+", text.lower()))
    telling = set(re.findall(r"\w+", place.lower())) - _VAGUE_PLACE_WORDS
    return place.lower() in text.lower() or any(len(w) > 3 and w in words for w in telling)


def room_title(room: Room, authority_name: str, has_fees: bool = True) -> str:
    """Search-result title of a room page: the room, its building when there
    is space, its council, and what the page answers, in the words people
    search with ("wedding cost")."""
    council = place_name(authority_name)

    def where(*names: str | None) -> str:
        parts = [name for name in names if name]
        if not _names_place(" ".join(parts), council):
            parts.append(council)
        return ", ".join(parts)

    topics = [": wedding cost and capacity", ": wedding cost"] if has_fees else [": weddings"]
    if has_fees and room.capacity_total is None:
        topics = topics[1:]
    building = room.building_name
    if building and building.lower() in room.room_name.lower():
        building = None
    # "Dock Museum, Barrow-in-Furness" already starts with the room "Dock Museum".
    repeats = building is not None and building.lower().startswith(room.room_name.lower())
    full = where(building) if repeats else where(room.room_name, building)
    places = [full, where(room.room_name)]
    options = [place + topic for place in places for topic in topics]
    return _with_site_name(_first_fitting(options, TITLE_MAX) or options[-1])


def authority_title(authority_name: str, room_count: int, has_fees: bool = True) -> str:
    """Search-result title of a council page."""
    place = place_name(authority_name)
    if room_count == 0:
        return _with_site_name(f"{place} registrar fees for wedding venues")
    start = f"{place} register office weddings"
    if not has_fees:
        return _with_site_name(f"{start}: ceremony rooms")
    options = [f"{start}: {room_count} rooms and costs"] if room_count > 1 else []
    options += [f"{start}: room and costs" if room_count == 1 else f"{start} and costs"]
    return _with_site_name(_first_fitting(options, TITLE_MAX) or options[-1])


@dataclass(frozen=True)
class DatedPrice:
    """A lowest price with the day it ends, for search results."""

    amount: Decimal
    several: bool
    until: date

    @property
    def sentence(self) -> str:
        start = "from " if self.several else ""
        return f"Ceremony fee {start}{money(self.amount)} until {_nice_date(self.until)}."


def dated_price(row: IndexRow, fees: Iterable[FeeEntry], on: date) -> DatedPrice | None:
    """The room's lowest price, only when the council says when it ends. A
    search engine may keep showing a description after a fee changes: with its
    end date, an old one misleads nobody."""
    from londonrooms.guides import FEES_LEFT_OUT

    price = row.price_from
    if price is None or price.stale or price.starts or price.excludes_hire or price.offer:
        return None
    if row.authority_id in FEES_LEFT_OUT:
        return None
    ends = [
        fee.valid_to
        for fee in fees
        if fee.amount_gbp == price.amount
        and not is_surcharge(fee)
        and (fee.valid_from is None or fee.valid_from <= on)
        and (fee.valid_to is None or fee.valid_to >= on)
    ]
    known = [end for end in ends if end is not None]
    if not known or len(known) < len(ends):
        return None
    return DatedPrice(price.amount, price.several, min(known))


def council_has_fees(site: SiteData, page: AuthorityPage) -> bool:
    """Whether any of the council's rooms shows a price."""
    return any(site.row_by_id[one.room.id].price_from is not None for one in page.rooms)


def council_dated_price(site: SiteData, page: AuthorityPage) -> DatedPrice | None:
    """The council's lowest price, when that one has an end date."""
    priced = [
        (row.price_from.amount, row, room_page.fees)
        for room_page in page.rooms
        if (row := site.row_by_id[room_page.room.id]).price_from is not None
    ]
    if not priced:
        return None
    lowest = min(amount for amount, _, _ in priced)
    on = site.built_on or site.generated_at.date()
    found = [dated_price(row, fees, on) for amount, row, fees in priced if amount == lowest]
    dated = [price for price in found if price is not None]
    if not dated or len(dated) < len(found):
        return None
    several = len(priced) > 1 or dated[0].several
    return DatedPrice(lowest, several, min(price.until for price in dated))


def room_description(
    room: Room, authority_name: str, region: Region = LONDON, price: DatedPrice | None = None
) -> str:
    """Search-result summary of a room page, from published details only:
    where it is, its capacity when the council states one, and its lowest fee
    when that has an end date (see :func:`dated_price`)."""
    name = f"{room.room_name} at {room.building_name}" if room.building_name else room.room_name

    def beside(council: str) -> str:
        return name if council.lower() in name.lower() else f"{name}, {council}"

    place = beside(short_council(authority_name))
    long = f"{place}: a {region.adjective} register office ceremony room."
    short = f"{place}: register office ceremony room."
    bare = f"{beside(place_name(authority_name))}."
    capacity = [f"Capacity {room.capacity_total}."] if room.capacity_total is not None else []
    fee = [price.sentence] if price else []
    options = [
        " ".join([start, *capacity, *middle, *tail])
        for start, middle in ([(long, fee), (short, fee), (bare, fee)] if fee else [])
        + [(long, []), (short, [])]
        for tail in (
            ["Fees by day, rules and booking details, with links to the council's own pages."],
            ["Fees by day and booking details."],
            [],
        )
    ]
    return (
        _first_fitting(options, DESCRIPTION_MAX)
        or options[-1][: DESCRIPTION_MAX - 1].rstrip() + "…"
    )


def authority_description(
    authority_name: str, room_count: int, price: DatedPrice | None = None
) -> str:
    """Search-result summary of a council page. The title says "register
    office", the official name; this says "registry office", as many people do."""
    council = short_council(authority_name)
    start = f"{place_name(authority_name)} registry office weddings"
    if room_count == 0:
        return (
            f"{council}: what its registrars charge to attend a ceremony at an "
            "approved venue, and how to contact the register office."
        )
    if room_count == 1:
        tails = [": the room's capacity, fees by day and the days it holds ceremonies."]
        after_price = ["Capacity, fees by day and open days.", "Capacity and fees by day."]
    else:
        start += f": {room_count} ceremony rooms compared"
        tails = [
            " by capacity, fees by day and the days each holds ceremonies.",
            " by capacity and fees by day.",
        ]
        after_price = ["Capacity and fees by day, side by side.", "Capacity and fees by day."]
    options = [f"{start}. {price.sentence} {tail}" for tail in after_price] if price else []
    options += [start + tail for tail in tails]
    return (
        _first_fitting(options, DESCRIPTION_MAX)
        or options[-1][: DESCRIPTION_MAX - 1].rstrip() + "…"
    )


@dataclass(frozen=True)
class PageDates:
    """When a page's facts last changed, and when they were last checked."""

    #: The latest approval of any record the page shows.
    modified: date
    #: The later of that and the last monthly check that found one of its
    #: records unchanged on the council's page.
    reviewed: date


def page_dates(records: list[Any], confirmed: dict[str, date]) -> PageDates | None:
    """The dates of a page built from ``records``; None if none is approved.
    Never the build date: a rebuild alone changes nothing."""
    approved = [r.meta.verified_at.date() for r in records if r.meta.verified_at]
    if not approved:
        return None
    modified = max(approved)
    checks = [confirmed[r.id] for r in records if r.id in confirmed]
    return PageDates(modified=modified, reviewed=max([modified, *checks]))


def webpage_structured_data(site_url: str, page_path: str, dates: PageDates) -> dict[str, Any]:
    """schema.org data saying when the page's facts last changed and were checked."""
    return {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "url": site_url + page_path,
        "inLanguage": "en-GB",
        "isPartOf": {"@type": "WebSite", "name": "WeddingRoomFinder", "url": site_url + "/"},
        "dateModified": dates.modified.isoformat(),
        "lastReviewed": dates.reviewed.isoformat(),
    }


def all_page_dates(
    data: SiteData, confirmed: dict[str, date], region: Region = LONDON
) -> dict[str, PageDates]:
    """Dates for every page built from the data, by clean address. Pages of
    fixed text (about, privacy, contact) have none. Another region's home,
    map and guides live under /<region id>/ and it has no data page; council
    and room pages share the root with London's."""
    from londonrooms.guides import GUIDES, guides_for

    if region is not LONDON:
        london_shaped = all_page_dates(data, confirmed)
        dated: dict[str, PageDates] = {
            path: value
            for path, value in london_shaped.items()
            if path.startswith(("/authorities/", "/rooms/"))
        }
        for path in ("/", "/map/", "/guides/"):
            if path in london_shaped:
                dated[f"/{region.id}{path}"] = london_shaped[path]
        if "/" in london_shaped:
            for guide in guides_for(region):
                dated[f"/{region.id}/guides/{guide.slug}/"] = london_shaped["/"]
        return dated

    dates: dict[str, PageDates] = {}
    everything = [record for page in data.authorities for record in page.records]
    whole = page_dates(everything, confirmed)
    if whole is not None:
        for path in ("/", "/map/", "/guides/", *(f"/guides/{g.slug}/" for g in GUIDES)):
            dates[path] = whole
    for page in data.authorities:
        council = page_dates(page.records, confirmed)
        if council is not None:
            dates[f"/authorities/{page.authority_id}/"] = council
        for room_page in page.rooms:
            room = page_dates(room_page.records, confirmed)
            if room is not None:
                dates[f"/rooms/{room_page.room.id}/"] = room
    return dates


def _breadcrumbs(site_url: str, trail: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": site_url + path}
            for i, (name, path) in enumerate(trail, start=1)
        ],
    }


def home_structured_data(site_url: str, description: str) -> list[dict[str, Any]]:
    """schema.org data for the home page: the website itself."""
    return [
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "WeddingRoomFinder",
            "url": site_url + "/",
            "description": description,
            "inLanguage": "en-GB",
        }
    ]


def _region_home_path(region: Region) -> str:
    return "/" if region is LONDON else f"/{region.id}/"


def room_structured_data(
    site_url: str,
    room: Room,
    authority_id: str,
    authority_name: str,
    row: IndexRow,
    photo_file: str | None,
    region: Region = LONDON,
) -> list[dict[str, Any]]:
    """schema.org data for a room page: the room as an event venue, with only
    the details the council publishes (and the map pin shown on the site),
    plus the breadcrumb trail. Fees are left out: schema.org has no place for
    a venue's dated fee list."""
    page = f"/rooms/{room.id}/"
    venue: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "EventVenue",
        "@id": site_url + page + "#venue",
        "name": room.room_name,
        "url": site_url + page,
        "description": room_description(room, authority_name, region),
    }
    # The room's own postcode, else the reviewed building postcode the room
    # page shows (data/locations.yaml).
    postcode = room.postcode or (row.postcode if row.location_basis == "location_file" else None)
    if room.address or postcode:
        address: dict[str, Any] = {"@type": "PostalAddress", "addressCountry": "GB"}
        if room.address:
            address["streetAddress"] = room.address
        if postcode:
            address["postalCode"] = postcode
        venue["address"] = address
    if row.lat is not None and row.lng is not None:
        venue["geo"] = {"@type": "GeoCoordinates", "latitude": row.lat, "longitude": row.lng}
    if room.capacity_total is not None:
        venue["maximumAttendeeCapacity"] = room.capacity_total
    if photo_file:
        venue["image"] = f"{site_url}/photos/{photo_file}"
    if room.building_name:
        venue["containedInPlace"] = {"@type": "Place", "name": room.building_name}
    trail = [
        ("All rooms", _region_home_path(region)),
        (authority_name, f"/authorities/{authority_id}/"),
        (room.room_name, page),
    ]
    return [venue, _breadcrumbs(site_url, trail)]


def authority_structured_data(
    site_url: str,
    authority_id: str,
    authority_name: str,
    rooms: list[Room],
    region: Region = LONDON,
) -> list[dict[str, Any]]:
    """schema.org data for a council page: its rooms as a list, and the
    breadcrumb trail."""
    page = f"/authorities/{authority_id}/"
    return [
        {
            "@context": "https://schema.org",
            "@type": "ItemList",
            "name": f"{short_council(authority_name)} register office ceremony rooms",
            "url": site_url + page,
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": i,
                    "name": room.room_name,
                    "url": f"{site_url}/rooms/{room.id}/",
                }
                for i, room in enumerate(rooms, start=1)
            ],
        },
        _breadcrumbs(site_url, [("All rooms", _region_home_path(region)), (authority_name, page)]),
    ]


def _registrar_attendance_fee_amount(fees: list[FeeEntry]) -> Decimal | None:
    """A fee explicitly for registrar attendance, if the page ever stated one for this room."""
    for fee in fees:
        if fee.amount_gbp is not None and fee.day_type and "registrar" in fee.day_type.lower():
            return fee.amount_gbp
    return None


def _room_facts(room: Room, room_facts: list[RoomFact]) -> dict[str, FactView]:
    """Merge the room record's own yes/no fields with verified room facts.

    The room record wins: it was read from the room's own page. A room fact
    fills a gap; if two facts disagree, neither is shown (never guess).
    """
    merged: dict[str, FactView] = {}
    for key, _label, field_name in ROOM_FACTS:
        own = getattr(room, field_name)
        if own is not None:
            merged[key] = FactView(value=own, source_url=str(room.source_url))
            continue
        matching = [f for f in room_facts if f.fact == key]
        if matching and len({f.value for f in matching}) == 1:
            chosen = matching[0]
            merged[key] = FactView(
                value=chosen.value,
                source_url=str(chosen.source_url),
                condition=chosen.condition,
                snippet=chosen.source_snippet,
            )
    return merged


def _format_room_address(room: Room) -> str:
    """Building, address and postcode, leaving out a part the text so far already says."""
    text = ""
    for part in (room.building_name, room.address, room.postcode):
        if not part or part.casefold() in text.casefold():
            continue
        if text and part.casefold().startswith(text.casefold()):
            text = part  # the address repeats the building's name first
        else:
            text = f"{text}, {part}" if text else part
    return text


def _build_index_rows(
    authorities: list[AuthorityPage],
    locations: list[LocationEntry],
    geocode: GeocodeCache,
    room_types: list[RoomTypeEntry],
    today: date,
) -> list[IndexRow]:
    approved = approved_entries_by_room(locations)
    all_sites = approved_sites_by_room(locations)
    types = approved_types_by_room(room_types)
    rows: list[IndexRow] = []
    for page in authorities:
        for room_page in page.rooms:
            room = room_page.room
            fees = room_page.fees
            located = room_postcode(room, approved)
            options = fee_options(fees)
            days = open_days(room, options)
            cells = [
                table_cell(options, col_days, today, days.unclear) for _, col_days in TABLE_COLUMNS
            ]
            point = geocode.get(located.postcode) if located else None
            sites = (
                all_sites.get(room.id, []) if located and located.basis == "location_file" else []
            )
            other_sites = _other_sites(sites[1:], geocode) if point else []
            rows.append(
                IndexRow(
                    authority_name=page.authority.name,
                    authority_id=page.authority_id,
                    room_id=room.id,
                    room_name=room.room_name,
                    image_url=str(room.image_url) if room.image_url is not None else None,
                    capacity_total=room.capacity_total,
                    capacity_unit=capacity_unit(room.capacity_includes),
                    monday_to_thursday_fee=cells[0].amount,
                    friday_fee=cells[1].amount,
                    saturday_fee=cells[2].amount,
                    sunday_bank_holiday_fee=cells[3].amount,
                    registrar_fee=_registrar_attendance_fee_amount(fees),
                    address=_format_room_address(room),
                    building_name=room.building_name,
                    open=days,
                    options=options,
                    cells=cells,
                    dayless=dayless_price(fees, today),
                    dayless_options=[] if options else dayless_options(fees),
                    offers=offers(fees) if options else [],
                    offer=lowest_offer(offers(fees), today) if options else None,
                    postcode=located.postcode if located else None,
                    lat=point.lat if point else None,
                    lng=point.lng if point else None,
                    location_basis=located.basis if located else None,
                    location_source_url=located.source_url if located else None,
                    site_building=sites[0].building if other_sites else None,
                    other_sites=other_sites,
                    room_type=types.get(room.id),
                )
            )
    return rows


def _other_sites(entries: list[LocationEntry], geocode: GeocodeCache) -> list[OtherSite]:
    """Pins for a room's extra offices; an office whose postcode isn't geocoded is left out."""
    result: list[OtherSite] = []
    for entry in entries:
        postcode = normalise_postcode(entry.postcode) if entry.postcode else None
        point = geocode.get(postcode) if postcode else None
        if postcode and point:
            result.append(
                OtherSite(entry.building, postcode, point.lat, point.lng, str(entry.source_url))
            )
    return result


def _assert_verified(authority_id: str, records: list[Any]) -> None:
    for record in records:
        if record.meta.status is not RecordStatus.VERIFIED:
            raise SiteError(
                f"'{authority_id}': record '{record.id}' in data/verified/ is not "
                f"meta.status=verified (found {record.meta.status}); refusing to publish it"
            )


def load_site_data(
    verified_dir: Path,
    registry: Registry,
    *,
    locations: list[LocationEntry] | None = None,
    geocode: GeocodeCache | None = None,
    room_types: list[RoomTypeEntry] | None = None,
    photo_sources: list[PhotoSource] | None = None,
    today: date | None = None,
    region: Region = LONDON,
) -> SiteData:
    """Read every ``data/verified/<authority>.json`` file of one region into
    render-ready pages. Files of councils in another region are skipped (one
    that no region lists belongs to London)."""
    paths = sorted(verified_dir.glob("*.json"))
    if not paths:
        raise SiteError(f"no verified authority files found in {verified_dir}")

    authorities: list[AuthorityPage] = []
    for path in paths:
        authority_id = path.stem
        # A council no region lists counts as London's.
        if (region_of_authority(authority_id) or LONDON) is not region:
            continue
        records = load_verified(verified_dir, authority_id)
        for kind in RECORD_KINDS:
            _assert_verified(authority_id, records.records(kind))

        try:
            authority = registry.get(authority_id)
        except RegistryError as exc:
            raise SiteError(
                f"'{authority_id}.json' has no matching entry in the authority registry"
            ) from exc

        fees_by_room: dict[str, list[FeeEntry]] = defaultdict(list)
        for fee in records.fees:
            fees_by_room[fee.room_id].append(fee)
        notices_by_room: dict[str, list[NoticeGuidance]] = defaultdict(list)
        for notice in records.notice_guidance:
            notices_by_room[notice.room_id].append(notice)

        facts_by_room: dict[str, list[RoomFact]] = defaultdict(list)
        for room_fact in records.room_facts:
            for room_id in room_fact.room_ids:
                facts_by_room[room_id].append(room_fact)

        room_pages = [
            RoomPage(
                room=room,
                fees=sorted(fees_by_room.get(room.id, []), key=lambda f: f.day_type or ""),
                notices=notices_by_room.get(room.id, []),
                facts=_room_facts(room, facts_by_room.get(room.id, [])),
                records=[
                    room,
                    *fees_by_room.get(room.id, []),
                    *notices_by_room.get(room.id, []),
                    *facts_by_room.get(room.id, []),
                ],
            )
            for room in sorted(
                with_photo_sources(list(records.rooms), photo_sources or []),
                key=lambda r: r.room_name.casefold(),
            )
        ]
        booking_terms = records.booking_terms[0] if records.booking_terms else None

        authorities.append(
            AuthorityPage(
                authority=authority,
                rooms=room_pages,
                booking_terms=booking_terms,
                approved_venue_fees=list(records.approved_venue_fees),  # council's own order
                council_facts=list(records.council_facts),
                records=[record for kind in RECORD_KINDS for record in records.records(kind)],
            )
        )

    authorities.sort(key=lambda page: page.authority.name.casefold())
    covered = {page.authority_id for page in authorities}
    return SiteData(
        authorities=authorities,
        index_rows=_build_index_rows(
            authorities,
            locations or [],
            geocode or GeocodeCache(),
            room_types or [],
            (today or datetime.now(UTC).date()),
        ),
        generated_at=datetime.now(UTC),
        built_on=today or datetime.now(UTC).date(),
        uncovered=sorted(
            a.name
            for a in registry.authorities
            if a.id not in covered and a.name not in _served_elsewhere(registry, covered)
        ),
        served_elsewhere=sorted(_served_elsewhere(registry, covered).items()),
        areas=_council_areas(registry, covered),
    )


def _gbp(value: Decimal | None) -> Markup:
    """A pound amount, or nothing at all when the council does not state one (never a 0)."""
    if value is None:
        return Markup("")
    return Markup("£{}").format(format(value, ",.2f"))


def _environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "jinja"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["yesno"] = lambda value: "" if value is None else ("Yes" if value else "No")
    env.filters["gbp"] = _gbp
    env.filters["money"] = lambda value: "" if value is None else format(value, ",.2f")
    env.filters["price"] = lambda value: "" if value is None else money(value)
    env.filters["short_council"] = short_council
    env.globals["room_description"] = room_description
    env.globals["authority_description"] = authority_description
    env.globals["room_title"] = room_title
    env.globals["with_site_name"] = _with_site_name
    env.globals["authority_title"] = authority_title
    env.globals["council_has_fees"] = council_has_fees
    env.globals["dated_price"] = dated_price
    env.globals["council_dated_price"] = council_dated_price
    env.filters["nicedate"] = _nice_date
    env.filters["day_text"] = day_text
    env.filters["capfirst"] = lambda text: text[:1].upper() + text[1:]
    env.filters["validity"] = _validity_text
    env.filters["fee_order"] = _fee_order

    def disclaimer_for(region: Region, page_path: str = "") -> str:
        """The disclaimer naming the page's councils: its region's, or the
        whole UK's on a page every region shares."""
        shared = page_path in SHARED_PAGES
        whole_uk = shared and env.globals.get("other_region_ids")
        return SITE_DISCLAIMER_TEMPLATE.format(councils="UK" if whole_uk else region.adjective)

    env.globals.update(
        site_disclaimer=SITE_DISCLAIMER,
        site_disclaimer_for=disclaimer_for,
        room_type_descriptions={t.value: d for t, d in ROOM_TYPE_DESCRIPTIONS.items()},
        room_type_labels={t.value: t.label for t in RoomType},
        gov_uk_marriage_venues_url=GOV_UK_MARRIAGE_VENUES_URL,
        gov_uk_give_notice_url=GOV_UK_GIVE_NOTICE_URL,
        gov_uk_plan_ceremony_url=GOV_UK_PLAN_CEREMONY_URL,
        gov_uk_notice_documents_url=GOV_UK_NOTICE_DOCUMENTS_URL,
        gov_uk_from_abroad_url=GOV_UK_FROM_ABROAD_URL,
        guide_checked_on=GUIDE_CHECKED_ON,
        nrs_arrangements_url=NRS_ARRANGEMENTS_URL,
        nrs_sending_documents_url=NRS_SENDING_DOCUMENTS_URL,
        nrs_fees_documents_url=NRS_FEES_DOCUMENTS_URL,
        nrs_non_uk_url=NRS_NON_UK_URL,
        mygov_getting_married_url=MYGOV_GETTING_MARRIED_URL,
        scotland_guide_checked_on=SCOTLAND_GUIDE_CHECKED_ON,
        nidirect_civil_ceremony_url=NIDIRECT_CIVIL_CEREMONY_URL,
        nidirect_give_notice_url=NIDIRECT_GIVE_NOTICE_URL,
        nidirect_marriage_guidance_url=NIDIRECT_MARRIAGE_GUIDANCE_URL,
        nidirect_civil_partnership_url=NIDIRECT_CIVIL_PARTNERSHIP_URL,
        nidirect_immigration_url=NIDIRECT_IMMIGRATION_URL,
        nidirect_religious_url=NIDIRECT_RELIGIOUS_URL,
        ni_guide_checked_on=NI_GUIDE_CHECKED_ON,
        region=LONDON,
    )
    return env


def fees_checked_on(fees: list[Any], confirmed: dict[str, date]) -> date | None:
    """The day every one of ``fees`` was last checked against its source page:
    for each fee, the later of its approval and the last monthly check that
    found it unchanged; across the fees, the earliest. None if unknown."""
    days = []
    for fee in fees:
        approved = fee.meta.verified_at.date() if fee.meta.verified_at else None
        candidates = [d for d in (approved, confirmed.get(fee.id)) if d is not None]
        if not candidates:
            return None
        days.append(max(candidates))
    return min(days) if days else None


def fees_checked_line(fees: list[Any], confirmed: dict[str, date]) -> str | None:
    """ "Fees checked against the council's page on 1 January 2027." or None."""
    checked = fees_checked_on(fees, confirmed)
    if checked is None:
        return None
    sources = {str(fee.source_url) for fee in fees}
    page = "page" if len(sources) == 1 else "pages"
    return f"Fees checked against the council's {page} on {_nice_date(checked)}."


def _nice_date(value: date | datetime | None) -> str:
    """1 April 2026."""
    return "" if value is None else value.strftime("%-d %B %Y")


def _validity_text(fee: Any, others: list[Any] | None = None, checked: date | None = None) -> str:
    """Plain validity for couples: "1 Apr 2026 to 31 Mar 2027", "From 1 Apr 2027",
    or "Current price (checked 15 November 2026)" when the council gives no date.

    ``checked`` is the last day the fee was found on the council's page, so the
    price and the "Fees checked" line below it give the same date.

    With ``others`` (the room's other fees), an open-ended fee that a later fee
    for the same days replaces says so: "From 1 April 2026 until 31 March 2027".
    """
    if fee.valid_from is None:
        return ""
    if fee.valid_to is None and others:
        later = [
            o.valid_from
            for o in others
            if o is not fee
            and o.valid_from is not None
            and o.valid_from > fee.valid_from
            and getattr(o, "day_type_normalised", None) == getattr(fee, "day_type_normalised", None)
        ]
        if later:
            end = min(later) - timedelta(days=1)
            return f"{_nice_date(fee.valid_from)} to {_nice_date(end)}"
    if (
        getattr(fee, "validity_basis", None) is not None
        and fee.validity_basis.value == "as_verified"
    ):
        return f"Current price (checked {_nice_date(checked or fee.valid_from)})"
    if fee.valid_to is not None:
        return f"{_nice_date(fee.valid_from)} to {_nice_date(fee.valid_to)}"
    return f"From {_nice_date(fee.valid_from)}"


def _fee_order(fees: list[Any]) -> list[Any]:
    """Fees in week order (Monday first, bank holidays last), then by start date."""

    def key(fee: Any) -> tuple[int, str, str]:
        days = fee.day_type_normalised or []
        first = min((ALL_DAYS.index(d) for d in days), default=len(ALL_DAYS))
        start = fee.valid_from.isoformat() if fee.valid_from else ""
        return (first, start, getattr(fee, "time_band", None) or "")

    return sorted(fees, key=key)


def _render_council_pages(env: Environment, data: SiteData, out_dir: Path) -> None:
    """Every council page and room page of one region, at the site root."""
    from londonrooms.answers import council_answer, council_faq
    from londonrooms.guides import GuideRow, qualifying_fees

    on = data.built_on or data.generated_at.date()
    for page in data.authorities:
        authority_dir = out_dir / "authorities" / page.authority_id
        fee_rows = [
            GuideRow(rp.room, page.authority_id, page.authority.name, fee, rp.fees)
            for rp in page.rooms
            for fee in qualifying_fees(rp.fees, on)
        ]
        _render(
            env,
            "authority.html.jinja",
            authority_dir / "index.html",
            site=data,
            authority=page,
            answer=council_answer(page, fee_rows),
            faq=council_faq(page, on),
            static_prefix="../..",
        )
        for room_page in page.rooms:
            room_dir = out_dir / "rooms" / room_page.room.id
            _render(
                env,
                "room.html.jinja",
                room_dir / "index.html",
                site=data,
                authority=page,
                room=room_page,
                static_prefix="../..",
            )


def _guide_template(region: Region) -> str:
    """The beginner's guide for ``region``: Scotland and Northern Ireland have
    their own marriage law."""
    own = {"scotland": "guide_scotland.html.jinja", "northern-ireland": "guide_ni.html.jinja"}
    return own.get(region.id, "guide.html.jinja")


#: The topic each kind of guide is filed under on the Guides page.
_GUIDE_TOPICS = {
    "how": "How it works",
    "cheapest": "Fees and costs",
    "cost": "Fees and costs",
    "area": "Fees and costs",
    "saturday": "Weekend weddings",
    "sunday": "Weekend weddings",
    "large": "Larger weddings",
}
GUIDE_TOPIC_ORDER = ["How it works", "Fees and costs", "Weekend weddings", "Larger weddings"]


def _guide_checked_on(region: Region) -> str:
    """When the region's "how civil weddings work" guide was last checked."""
    return {
        "scotland": SCOTLAND_GUIDE_CHECKED_ON,
        "northern-ireland": NI_GUIDE_CHECKED_ON,
    }.get(region.id, GUIDE_CHECKED_ON)


def _guide_content(
    kind: str, data: SiteData, on: date
) -> tuple[list[Any], list[Any], list[tuple[str, list[Any]]]]:
    """The rows, council costs and area rows one kind of guide lists."""
    from londonrooms import guides

    rows_for = {
        "cheapest": guides.cheapest_rows,
        "saturday": guides.saturday_rows,
        "sunday": guides.sunday_rows,
        "large": guides.large_rows,
    }.get(kind)
    rows = rows_for(data, on) if rows_for else []
    costs = guides.council_costs(data, on) if kind == "cost" else []
    areas = guides.area_rows(data, on) if kind == "area" else []
    return rows, costs, areas


def guide_cards(data: SiteData, region: Region, photos: dict[str, str]) -> list[dict[str, Any]]:
    """The region's guides as cards for the Guides page: "how civil weddings
    work" first, then the guides for common searches. Each card's picture is
    the site's own photo of a room the guide lists (the first whose picture is
    not already on another card of the region: rooms in one building can share
    a photo), so nothing is shown that the guide does not cover; ``href`` is
    relative to the site root."""
    from londonrooms import guides

    region_guides = guides.GUIDES if region is LONDON else guides.guides_for(region)
    on = data.built_on or data.generated_at.date()
    base = "" if region is LONDON else f"{region.id}/"
    short = region.name.removeprefix("the ")
    used: set[str] = set()

    def pick(room_ids: list[str]) -> str | None:
        with_photo = [room_id for room_id in room_ids if room_id in photos]
        chosen = next((r for r in with_photo if photos[r] not in used), None) or next(
            iter(with_photo), None
        )
        if chosen:
            used.add(photos[chosen])
        return chosen

    cards = []
    for guide in region_guides:
        rows, costs, areas = _guide_content(guide.kind, data, on)
        room_ids = (
            [r.room.id for r in rows]
            + [c.lowest.room.id for c in costs]
            + [r.room.id for _, area in areas for r in area]
        )
        cards.append(
            {
                "href": f"{base}guides/{guide.slug}/",
                "title": guide.title,
                "description": guide.description,
                "topic": _GUIDE_TOPICS[guide.kind],
                "region_id": region.id,
                "region_name": short,
                "room_id": pick(room_ids),
                "date": f"Updated {_nice_date(on)}",
            }
        )
    how = {
        "href": f"{base}guide/",
        "title": f"How civil weddings work in {region.name}",
        "description": (
            "Giving notice, the fees every couple pays, kinds of ceremony and your dates, "
            "step by step, with links to the official guidance."
        ),
        "topic": _GUIDE_TOPICS["how"],
        "region_id": region.id,
        "region_name": short,
        "room_id": pick([row.room_id for row in data.index_rows]),
        "date": f"Checked {_guide_checked_on(region)}",
    }
    return [how, *cards]


#: The files the withdrawn data downloads wrote under /data/.
_OLD_DOWNLOADS = ("rooms.csv", "fees.csv", "weddingroomfinder.json", "index.html")


def _remove_old_downloads(out_dir: Path) -> None:
    """Remove the data download files a previous build wrote, and their
    folder if it is then empty: never anything else in it."""
    folder = out_dir / "data"
    for name in _OLD_DOWNLOADS:
        (folder / name).unlink(missing_ok=True)
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()


def _render_guides(
    env: Environment, data: SiteData, out_dir: Path, region: Region = LONDON, up: str = ".."
) -> None:
    """The guide pages for common searches (see londonrooms.guides), written
    under ``out_dir``; ``up`` leads from ``out_dir`` back to the site root.
    The Guides page lists every built region's guides (``guide_cards``)."""
    from londonrooms import guides

    region_guides = guides.GUIDES if region is LONDON else guides.guides_for(region)
    on = data.built_on or data.generated_at.date()
    _render(
        env,
        "guides.html.jinja",
        out_dir / "guides" / "index.html",
        site=data,
        guides=region_guides,
        topics=GUIDE_TOPIC_ORDER,
        static_prefix=up,
    )
    for guide in region_guides:
        rows, costs, areas = _guide_content(guide.kind, data, on)
        answer = _guide_answer(guide.kind, rows, costs, areas, region)
        _render(
            env,
            "guide_list.html.jinja",
            out_dir / "guides" / guide.slug / "index.html",
            site=data,
            guide=guide,
            guides=region_guides,
            rows=rows,
            costs=costs,
            areas=areas,
            answer=answer,
            large_min=guides.LARGE_ROOM_MIN,
            static_prefix=f"../{up}",
        )


def _guide_answer(
    kind: str, rows: Any, costs: Any, areas: Any, region: Region = LONDON
) -> str | None:
    """The sentence that opens a guide (see londonrooms.answers)."""
    from londonrooms import answers
    from londonrooms.guides import LARGE_ROOM_MIN

    if kind == "cheapest":
        return answers.lowest_fee_answer(rows, "register office ceremony fee", region)
    if kind == "saturday":
        return answers.lowest_fee_answer(rows, "Saturday register office ceremony fee", region)
    if kind == "sunday":
        parts = [
            answers.lowest_fee_answer(rows, "Sunday register office ceremony fee", region),
            answers.count_answer(rows, "a Sunday ceremony fee", region),
        ]
        return " ".join(p for p in parts if p) or None
    if kind == "large":
        return answers.largest_room_answer(rows, LARGE_ROOM_MIN, region)
    if kind == "cost":
        return answers.cost_range_answer(costs, region)
    if kind == "area":
        return answers.area_answer(areas)
    return None


def _render(env: Environment, template_name: str, out_path: Path, **context: Any) -> None:
    """Render one page. ``page_path`` (its clean address, e.g. ``/rooms/x/``)
    feeds the canonical link; the 404 page, served at every missing address,
    has none."""
    root: Path | None = env.globals.get("out_root")  # type: ignore[assignment]
    # Links to the region's own home, map and guides. London's live at the
    # site root; another region's under /<region id>/.
    region = env.globals.get("region", LONDON)
    if "static_prefix" in context and "region_prefix" not in context:
        prefix = context["static_prefix"]
        # Pages every region shares (about, contact...) learn from their address
        # which region the visitor came from (static/links.js).
        context["from_region"] = (
            f"region={region.id}" if isinstance(region, Region) and region is not LONDON else ""
        )
        context["region_prefix"] = (
            f"{prefix}/{region.id}"
            if isinstance(region, Region) and region is not LONDON
            else prefix
        )
    if root is not None and out_path.name == "index.html":
        folder = out_path.parent.relative_to(root).as_posix()
        context.setdefault("page_path", "/" if folder == "." else f"/{folder}/")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(env.get_template(template_name).render(**context), encoding="utf-8")


#: Pages left out of the sitemap and marked noindex: they hold nothing until
#: a visitor fills them in their own browser.
_PRIVATE_PAGES = ("/shortlist/",)


#: AI assistants that search the web to answer a question and link to their
#: sources: welcome everywhere.
AI_SEARCH_CRAWLERS = (
    "OAI-SearchBot",
    "ChatGPT-User",
    "Claude-SearchBot",
    "Claude-User",
    "PerplexityBot",
    "Perplexity-User",
)
#: Crawlers (and Google's and Apple's opt-out tokens) that gather pages to
#: train AI models: welcome to the text, kept out of the paths below.
AI_TRAINING_CRAWLERS = ("GPTBot", "ClaudeBot", "CCBot", "Google-Extended", "Applebot-Extended")
#: The room photos are copies of council and venue pictures, not the site's
#: own to offer for AI training.
AI_TRAINING_DISALLOWED = ("/photos/",)


def robots_lines() -> list[str]:
    """robots.txt: everyone welcome; AI training kept away from the photos."""
    return [
        "# WeddingRoomFinder welcomes search engines and AI assistants.",
        "User-agent: *",
        "Allow: /",
        "",
        "# AI assistants that search the web to answer questions and link to their sources.",
        *(f"User-agent: {name}" for name in AI_SEARCH_CRAWLERS),
        "Allow: /",
        "",
        "# AI training: the text is welcome. The room photos are copies of council and",
        "# venue pictures, which are not ours to offer for training.",
        *(f"User-agent: {name}" for name in AI_TRAINING_CRAWLERS),
        *(f"Disallow: {path}" for path in AI_TRAINING_DISALLOWED),
        "Allow: /",
    ]


#: Pages that belong to no one region: every region links to the same copy.
SHARED_PAGES = ("/about/", "/contact/", "/privacy/", "/reviews/", "/shortlist/")


def llms_txt(site_url: str, data: SiteData, extras: Sequence[tuple[Region, SiteData]] = ()) -> str:
    """``llms.txt`` (llmstxt.org): a plain summary of the site for AI
    assistants, with links to the pages that answer most questions."""
    from londonrooms.guides import GUIDES

    pages = [page for one in (data, *(more for _, more in extras)) for page in one.authorities]
    rooms = sum(len(page.rooms) for page in pages)
    owner = "the UK's" if extras else LONDON.possessive
    lines = [
        "# WeddingRoomFinder",
        "",
        "> An independent, free website comparing the ceremony rooms of "
        f"{owner} register "
        f"offices: {rooms} rooms across {len(pages)} councils, with each room's "
        "fees, the dates those fees are valid, capacity, and the days it holds ceremonies.",
        "",
        "How to read the data:",
        "",
        "- Every fact comes from the council's own published pages. Each page links to the "
        "council page it came from, and every fact was checked by a person before it was "
        "published.",
        "- Fees are shown with the dates they are valid for. Councils usually change their "
        "fees each April, so always give a fee with its dates.",
        "- When a council does not state something, the site leaves it out. It never "
        "estimates a fee or a capacity.",
        "- Each fee shows the date it was last checked against the council's page, where "
        "we have one.",
        "- The site is not run by, or connected to, any council, the General Register Office "
        "or GOV.UK. Couples should confirm fees, rooms and dates with the council before "
        "booking. It is not legal advice.",
        "",
        *_llms_regions(site_url, data, extras),
        "## Guides",
        "",
        *(f"- [{g.title}]({site_url}/guides/{g.slug}/): {g.description}" for g in GUIDES),
        "",
        "## Councils",
        "",
        "Each council page lists its ceremony rooms and fees, the notice fee and booking "
        "terms where published, and answers common questions.",
        "",
        *(
            f"- [{page.authority.name}]({site_url}/authorities/{page.authority_id}/): "
            + (f"{len(page.rooms)} ceremony room" + ("" if len(page.rooms) == 1 else "s"))
            for page in pages
        ),
    ]
    if data.served_elsewhere:
        lines += [
            "",
            "Councils whose ceremonies are held by another council's register office:",
            "",
            *(f"- {name}: served by {host}" for name, host in data.served_elsewhere),
        ]
    lines += [
        "",
        "## Optional",
        "",
        f"- [All rooms]({site_url}/): every room in one table, with a search by date, "
        "budget and guests",
        f"- [Map]({site_url}/map/): the rooms on a map of {LONDON.name}",
        f"- [About]({site_url}/about/): what the site is, and where the room photos come from",
        f"- [Sitemap]({site_url}/sitemap.xml): every page",
    ]
    return "\n".join(lines) + "\n"


def _llms_regions(
    site_url: str, data: SiteData, extras: Sequence[tuple[Region, SiteData]]
) -> list[str]:
    """The regions the site covers, each with its search page; nothing when
    only London is built."""
    if not extras:
        return []
    homes = [(LONDON, data, f"{site_url}/")]
    homes += [(one, more, f"{site_url}/{one.id}/") for one, more in extras]
    return [
        "## Regions",
        "",
        *(
            f"- [{one.name.removeprefix('the ')}]({url}): "
            f"{sum(len(page.rooms) for page in site.authorities)} rooms across "
            f"{len(site.authorities)} councils"
            for one, site, url in homes
        ),
        "",
    ]


def write_llms_txt(
    out_dir: Path,
    site_url: str,
    data: SiteData,
    extras: Sequence[tuple[Region, SiteData]] = (),
) -> Path:
    path = out_dir / "llms.txt"
    path.write_text(llms_txt(site_url, data, extras), encoding="utf-8")
    return path


def write_sitemap_and_robots(
    out_dir: Path, site_url: str | None, lastmod: dict[str, PageDates] | None = None
) -> None:
    """Write ``robots.txt`` (crawlers welcome) and, with a site address,
    ``sitemap.xml`` listing every page by its clean address, with the day
    its facts last changed where known."""
    robots = robots_lines()
    if site_url:
        base = site_url.rstrip("/")
        changed = lastmod or {}
        entries = "".join(
            f"  <url><loc>{xml_escape(base + path)}</loc>"
            + (
                f"<lastmod>{changed[path].modified.isoformat()}</lastmod>"
                if path in changed
                else ""
            )
            + "</url>\n"
            for path in public_paths(out_dir, _PRIVATE_PAGES)
        )
        (out_dir / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{entries}</urlset>\n",
            encoding="utf-8",
        )
        robots += ["", f"Sitemap: {base}/sitemap.xml"]
    (out_dir / "robots.txt").write_text("\n".join(robots) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class ContactForm:
    """Where the contact form posts. The owner's address is held by the form
    service and never reaches the site."""

    url: str
    access_key: str | None = None

    def __post_init__(self) -> None:
        if not self.url.startswith("https://"):
            raise SiteError(f"contact form URL must use https: {self.url}")
        if "@" in self.url or (self.access_key and "@" in self.access_key):
            raise SiteError("contact form settings must not contain an email address")


CONTACT_TOPICS = {
    "wrong-fee": "A fee is wrong or out of date",
    "room-details": "Room details are wrong (capacity, days, address)",
    "missing": "A room or council is missing",
    "removal": "A photo or text should be removed",
    "other": "Something else",
}


#: The home page's "Help me choose: 4 quick questions" guided start. Hidden
#: for now; set to True to bring it back (template, script and privacy line
#: are all kept).
GUIDED_START = False

#: Outside hosts the site's own scripts fetch from (privacy page lists them).
_CONNECT_HOSTS = ("https://api.postcodes.io",)
#: Cloudflare Web Analytics: the counting script, and where it reports.
ANALYTICS_SCRIPT = "https://static.cloudflareinsights.com/beacon.min.js"
_ANALYTICS_REPORT_HOST = "https://cloudflareinsights.com"
_TURNSTILE_HOST = "https://challenges.cloudflare.com"
#: The map's background pictures (map.js, location-map.js).
_MAP_TILE_HOST = "https://tile.openstreetmap.org"
#: How long a browser remembers to open the site over https only. A week to
#: begin with, because it cannot be taken back early; then a year (31536000).
HTTPS_ONLY_SECONDS = 604_800
#: Where to report a security problem: the site's own address.
SECURITY_CONTACT = "mailto:enquiries@weddingroomfinder.co.uk"
_INLINE_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.S)


def write_headers_file(
    out_dir: Path,
    contact: ContactForm | None,
    *,
    analytics: bool = False,
    robot_check: bool = False,
    photo_origins: Iterable[str] = (),
) -> Path:
    """Write ``_headers`` for Cloudflare Pages: security headers, and long
    caching only for files whose names change when they do (fonts, Leaflet).

    The content security policy allows scripts from this site plus each
    inline script the built pages contain, by SHA-256 fingerprint, so an
    injected script cannot run. Pictures may come from this site, the map's
    tiles and ``photo_origins``: the sites of council photos with no saved copy.
    """
    hashes = sorted(
        {
            "'sha256-"
            + base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
            + "'"
            for html in out_dir.rglob("*.html")
            for body in _INLINE_SCRIPT_RE.findall(html.read_text(encoding="utf-8"))
        }
    )
    form_origin = ""
    if contact is not None:
        parts = urlsplit(contact.url)
        form_origin = f"{parts.scheme}://{parts.netloc}"
    turnstile = [_TURNSTILE_HOST] if robot_check else []
    policy = "; ".join(
        [
            "default-src 'self'",
            "script-src "
            + " ".join(["'self'", *([ANALYTICS_SCRIPT] if analytics else []), *turnstile, *hashes]),
            # The robot check on the enquiry form runs in a frame of its own.
            "frame-src " + " ".join(turnstile or ["'none'"]),
            # Leaflet positions the map with style attributes.
            "style-src 'self' 'unsafe-inline'",
            "img-src " + " ".join(["'self'", "data:", _MAP_TILE_HOST, *sorted(set(photo_origins))]),
            "font-src 'self'",
            "connect-src "
            + " ".join(
                [
                    "'self'",
                    *_CONNECT_HOSTS,
                    *([_ANALYTICS_REPORT_HOST] if analytics else []),
                    *filter(None, [form_origin]),
                ]
            ),
            "form-action " + " ".join(["'self'", *filter(None, [form_origin])]),
            "frame-ancestors 'none'",
            "base-uri 'self'",
            "object-src 'none'",
        ]
    )
    lines = [
        "/*",
        f"  Content-Security-Policy: {policy}",
        f"  Strict-Transport-Security: max-age={HTTPS_ONLY_SECONDS}",
        "  X-Content-Type-Options: nosniff",
        "  Referrer-Policy: strict-origin-when-cross-origin",
        "  Permissions-Policy: geolocation=(), camera=(), microphone=(), interest-cohort=()",
        "",
        "/static/fonts/*",
        "  Cache-Control: public, max-age=31536000, immutable",
        "",
        "/static/vendor/*",
        "  Cache-Control: public, max-age=31536000, immutable",
        "",
        "/photos/*",
        "  Cache-Control: public, max-age=604800",
        "",
        "/llms.txt",
        "  Content-Type: text/plain; charset=utf-8",
        "",
    ]
    path = out_dir / "_headers"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_security_txt(out_dir: Path, site_url: str, today: date) -> Path:
    """Write ``/.well-known/security.txt`` (RFC 9116): where to report a
    security problem. The standard asks for an end date under a year away;
    every publish moves it on."""
    base = site_url.rstrip("/")
    path = out_dir / ".well-known" / "security.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        f"Contact: {SECURITY_CONTACT}\n"
        f"Expires: {(today + timedelta(days=360)).isoformat()}T00:00:00Z\n"
        "Preferred-Languages: en\n"
        f"Canonical: {base}/.well-known/security.txt\n",
        encoding="utf-8",
    )
    return path


@dataclass
class SiteBuildResult:
    out_dir: Path
    authorities: int
    rooms: int
    fees: int
    pinned_rooms: int = 0
    map_sites: int = 0


PLACEHOLDER_PHOTO = "placeholder-room.jpg"
PLACEHOLDER_THUMB = "placeholder-room-thumb.jpg"


def placeholder_src(prefix: str, small: bool = False) -> str:
    """The illustrated ceremony room shown wherever a room has no photo
    (a smaller copy for tables, cards and lists)."""
    return f"{prefix}/static/{PLACEHOLDER_THUMB if small else PLACEHOLDER_PHOTO}"


def _money_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value, ",.2f")
    return text[:-3] if text.endswith(".00") else text


def _any_day_price(row: IndexRow) -> str | None:
    """ "£62", for a room whose prices name no day and so fill no day column."""
    price = row.price_from
    if price is None or any(cell.amount is not None for cell in row.cells):
        return None
    text = f"from {money(price.amount)}" if price.several else money(price.amount)
    if price.excludes_hire:
        text += " + venue hire"
    if price.starts:
        return f"{text} (starts {_nice_date(price.starts)})"
    return f"{text} (last published)" if price.stale else text


def _room_json(
    row: IndexRow, local_photos: dict[str, str] | None = None, root: str = ".."
) -> dict[str, Any]:
    """One room for the pages' scripts (map pop-ups, shortlist): stated values only."""
    money = _money_text
    card: dict[str, Any] = {
        "room_id": row.room_id,
        "room_name": row.room_name,
        "authority_id": row.authority_id,
        "authority_name": row.authority_name,
        "area": row.area,
        # Map pages live in map/, so local photos are one level up (``root``).
        # A room with no photo shows the site's illustrated placeholder.
        "image_url": (
            f"{root}/photos/thumbs/{local_photos[row.room_id]}"
            if local_photos and row.room_id in local_photos
            else row.image_url or placeholder_src(root, small=True)
        ),
        "placeholder_url": placeholder_src(root, small=True),
        "capacity": row.capacity_total,
        "capacity_unit": row.capacity_unit,
        "any_day_price": _any_day_price(row),
        # Current fee per table column, with "Thu only" / "from" notes.
        "day_fees": [
            {
                "label": label,
                "amount": money(cell.amount),
                "note": cell.note,
                "several": cell.several,
                "lines": list(cell.lines),
                "changes_on": (cell.changes_on.strftime("%-d %b %Y") if cell.changes_on else None),
                "excludes_hire": cell.excludes_hire,
                "conflict": cell.conflict,
                "stale": cell.stale,
                "starts": cell.starts.strftime("%-d %b %Y") if cell.starts else None,
            }
            for (label, _), cell in zip(TABLE_COLUMNS, row.cells, strict=True)
        ],
        # Numbers for the map's search: fee per column
        # (Mon–Thu, Fri, Sat, Sun/bank holiday) and the
        # weekday tokens the room holds ceremonies on.
        "options": row.options_json,
        "available_days": row.available_days,
        "unclear_days": row.open.unclear,
        "some_weeks_days": row.open.now_and_then,
        "holidays": (region_of_authority(row.authority_id) or LONDON).holidays,
        "building": row.building_name,
        "registrar_fee": money(row.registrar_fee),
        "room_type": row.room_type.value if row.room_type else None,
        "room_type_label": row.room_type.label if row.room_type else None,
        "address": row.address,
        "postcode": row.postcode,
        "location_basis": row.location_basis,
        "location_source_url": row.location_source_url,
    }
    if row.other_sites:  # only rooms offered at several offices carry this key
        card["other_postcodes"] = [site.postcode for site in row.other_sites]
    return card


def _map_sites(
    rows: list[IndexRow], local_photos: dict[str, str] | None = None, root: str = ".."
) -> list[dict[str, Any]]:
    """Group pinned rooms by point: one map marker per site, with its lowest day fee."""
    sites: dict[tuple[float, float], list[IndexRow]] = defaultdict(list)
    for row in rows:
        if row.lat is not None and row.lng is not None:
            sites[(round(row.lat, 5), round(row.lng, 5))].append(row)
            # A room offered at several offices is shown at each of them.
            for other in row.other_sites:
                at = sites[(round(other.lat, 5), round(other.lng, 5))]
                if row not in at:
                    at.append(row)

    def money(value: Decimal | None) -> str | None:
        if value is None:
            return None
        text = format(value, ",.2f")
        return text[:-3] if text.endswith(".00") else text

    result: list[dict[str, Any]] = []
    for (lat, lng), site_rows in sites.items():
        # A venue's pin shows its cheapest non-statutory fee: a £62 statutory
        # slot would make a whole venue look cheaper than a real ceremony there.
        priced = [row for row in site_rows if row.lowest_day_fee is not None]
        non_statutory = [row for row in priced if row.room_type is not RoomType.STATUTORY]
        fees = [row.lowest_day_fee for row in (non_statutory or priced) if row.lowest_day_fee]
        only_statutory = bool(priced) and not non_statutory
        result.append(
            {
                "lat": lat,
                "lng": lng,
                "lowest_fee": money(min(fees)) if fees else None,
                "lowest_fee_value": float(min(fees)) if fees else None,
                "only_statutory": only_statutory,
                "rooms": [
                    _room_json(row, local_photos, root)
                    for row in sorted(site_rows, key=lambda r: r.room_name.casefold())
                ],
            }
        )
    result.sort(key=lambda site: (site["lat"], site["lng"]))
    return result


#: Which council address each room's enquiries go to. Read by the Worker in
#: enquiry/, so a page can never choose who receives an email.
ENQUIRY_DIRECTORY = "enquiry-rooms.json"

#: Every council and room name, for the search box in the header (search.js).
SEARCH_INDEX = "search-index.json"


def search_index(regions: Iterable[tuple[Region, SiteData]]) -> dict[str, list[list[object]]]:
    """Names to search, as short lists to keep the file small.

    Regions: id, name, where its room list is. Councils: name, page id,
    position of the region, number of rooms and, for a council whose
    register office another one runs, that council's name (the page id is then
    that council's). Rooms: name, building, position of the council, id.
    """
    listed: list[list[object]] = []
    councils: list[list[object]] = []
    rooms: list[list[object]] = []
    served: list[list[object]] = []
    for at, (region, data) in enumerate(regions):
        # The first region's list is the site's home page.
        listed.append([region.id, region.name, f"{region.id}/" if at else ""])
        page_ids = {page.authority.name: page.authority_id for page in data.authorities}
        for page in sorted(data.authorities, key=lambda one: one.authority.name):
            rooms.extend(
                [one.room.room_name, one.room.building_name or "", len(councils), one.room.id]
                for one in page.rooms
            )
            councils.append([page.authority.name, page.authority_id, at, len(page.rooms)])
        served.extend(
            [council.name, page_ids[council.served_by], at, 0, council.served_by]
            for area in data.areas
            for council in area.councils
            if not council.covered and council.served_by
        )
    return {"regions": listed, "councils": councils + served, "rooms": rooms}


def enquiry_directory(
    regions: Iterable[SiteData], council_emails: dict[str, str] | None = None
) -> dict[str, dict[str, str]]:
    """Rooms couples can ask about: those whose council has an approved email.

    The verified email comes first, then the owner's approved list.
    """
    listed = council_emails or {}
    return {
        room_page.room.id: {
            "place": ", ".join(
                dict.fromkeys(
                    filter(None, [room_page.room.room_name, room_page.room.building_name])
                )
            ),
            "council_id": page.authority_id,
            "council": page.authority.name,
            "email": email,
        }
        for site_data in regions
        for page in site_data.authorities
        if (
            email := (page.emails[0].value if page.emails else None)
            or listed.get(page.authority_id, "")
        )
        for room_page in page.rooms
    }


def build_site(
    verified_dir: Path,
    registry: Registry,
    out_dir: Path,
    *,
    locations: list[LocationEntry] | None = None,
    geocode: GeocodeCache | None = None,
    room_types: list[RoomTypeEntry] | None = None,
    photos: PhotoStore | None = None,
    photo_sources: list[PhotoSource] | None = None,
    fee_notes: list[FeeNote] | None = None,
    today: date | None = None,
    contact: ContactForm | None = None,
    guided_start: bool = GUIDED_START,
    enquiry_form: bool = False,
    turnstile_site_key: str | None = None,
    council_emails: list[CouncilEmail] | None = None,
    reviews: list[RoomReview] | None = None,
    site_url: str | None = None,
    checked: dict[str, date] | None = None,
    analytics_token: str | None = None,
    indexnow_key: str | None = None,
    region: Region = LONDON,
    extra_regions: tuple[Region, ...] = (),
) -> SiteBuildResult:
    """Render one region's static site into ``out_dir``. Raises :class:`SiteError`.

    Councils of other regions in the registry, and their verified files, are
    left out, so adding a region changes nothing on another region's pages.

    Each of ``extra_regions`` gets its own home page, map and guides under
    /<region id>/; its council and room pages sit beside the first region's,
    and the shared pages (about, contact, shortlist, sitemap...) cover all."""
    if enquiry_form and not turnstile_site_key:
        raise SiteError(
            "the enquiry form needs its robot check: set LONDONROOMS_TURNSTILE_SITE_KEY"
        )
    full_registry = registry

    def region_data(one: Region) -> SiteData:
        return load_site_data(
            verified_dir,
            Registry(a for a in full_registry.authorities if a.region == one.id),
            locations=locations,
            geocode=geocode,
            room_types=room_types,
            photo_sources=photo_sources,
            today=today,
            region=one,
        )

    data = region_data(region)
    extras = [(one, region_data(one)) for one in extra_regions]
    env = _environment()

    out_dir.mkdir(parents=True, exist_ok=True)
    # Generated page folders are rebuilt from scratch, so a room or authority
    # that is no longer verified never lingers as a stale page.
    for generated in (
        "authorities",
        "rooms",
        "map",
        "guide",
        "guides",
        "about",
        "contact",
        "privacy",
    ):
        if (out_dir / generated).exists():
            shutil.rmtree(out_dir / generated)
    for other in REGIONS.values():
        if other is not region and (out_dir / other.id).is_dir():
            shutil.rmtree(out_dir / other.id)
    # Local web copies of room photos; anything not saved stays on its original URL.
    photos_out = out_dir / "photos"
    if photos is not None:
        rooms = [
            room_page.room
            for site_data in (data, *(more for _, more in extras))
            for page in site_data.authorities
            for room_page in page.rooms
        ]
        local_photos = write_web_photos(photos, photos.local_files(rooms), photos_out)
    else:
        local_photos = {}
        if photos_out.exists():
            shutil.rmtree(photos_out)

    def photo_src(room_id: str, original: object, prefix: str, small: bool = False) -> str | None:
        """The room's photo: the site's own copy (a small one for tables,
        cards and lists), else the original URL."""
        if room_id in local_photos:
            folder = "photos/thumbs" if small else "photos"
            return f"{prefix}/{folder}/{local_photos[room_id]}"
        return None if original is None else str(original)

    sources = approved_photo_sources(photo_sources or [])
    credits = {room_id: str(source.page_url) for room_id, source in sources.items()}
    attributions = {room_id: source.credit for room_id, source in sources.items() if source.credit}

    def photo_credit(room_id: str, original: object) -> tuple[str, str]:
        """Where the photo came from: the page it was found on, else the image
        itself (a council photo), with the host name shown beside the link."""
        url = credits.get(room_id) or str(original)
        host = urlsplit(url).netloc.removeprefix("www.")
        return url, host

    def photo_attribution(room_id: str) -> str | None:
        """The author and licence an openly licensed photo must show, if any."""
        return attributions.get(room_id)

    # The note of an approved source says when its picture shows the outside.
    of_building = {
        room_id
        for room_id, source in sources.items()
        if source.note and re.search(r"\boutside\b|not the room", source.note, re.IGNORECASE)
    }

    def photo_alt(room_id: str, room_name: str) -> str:
        """What the picture is, for people who cannot see it."""
        credit = attributions.get(room_id) or ""
        if "AI-generated" in credit:
            return f"AI-generated picture for {room_name}"
        if "AI" in credit.split():
            return f"AI-enhanced photo for {room_name}"
        if room_id in of_building:
            return f"Outside of the building where {room_name} is"
        return f"Photo of {room_name}"

    env.globals["photo_alt"] = photo_alt
    env.globals["photo_shows_building"] = of_building.__contains__
    every_room = [
        room_page.room
        for site_data in (data, *(more for _, more in extras))
        for page in site_data.authorities
        for room_page in page.rooms
    ]
    linked_photos = [
        urlsplit(str(room.image_url))
        for room in every_room
        if room.image_url is not None and room.id not in local_photos
    ]
    env.globals["linked_photo_hosts"] = sorted(
        {url.netloc.removeprefix("www.") for url in linked_photos}
    )
    env.globals["photo_src"] = photo_src
    env.globals["placeholder_src"] = placeholder_src
    env.globals["photo_credit"] = photo_credit
    env.globals["photo_attribution"] = photo_attribution
    from londonrooms.guides import FEES_LEFT_OUT

    env.globals["fees_left_out"] = FEES_LEFT_OUT.get
    env.globals["fee_note"] = approved_fee_notes(fee_notes or []).get
    env.globals["photo_file"] = local_photos.get
    env.globals["home_structured_data"] = home_structured_data
    env.globals["room_structured_data"] = room_structured_data
    env.globals["faq_structured_data"] = faq_structured_data
    env.globals["authority_structured_data"] = authority_structured_data
    env.globals["contact_form"] = contact
    env.globals["room_ratings"] = room_ratings(reviews or [])
    env.globals["month_names"] = list(calendar.month_name)[1:]
    env.globals["build_year"] = (today or date.today()).year
    enquiry_rooms = (
        enquiry_directory(
            [data, *(more for _, more in extras)], approved_council_emails(council_emails or [])
        )
        if enquiry_form
        else {}
    )
    env.globals["enquiry_form"] = enquiry_form
    env.globals["turnstile_site_key"] = turnstile_site_key
    env.globals["enquiry_rooms"] = enquiry_rooms
    directory_path = out_dir / ENQUIRY_DIRECTORY
    if enquiry_form:
        directory_path.write_text(
            json.dumps(enquiry_rooms, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    else:
        directory_path.unlink(missing_ok=True)
    env.globals["analytics_token"] = analytics_token
    env.globals["analytics_script"] = ANALYTICS_SCRIPT
    confirmed = checked or {}
    dates = all_page_dates(data, confirmed)
    for one, more in extras:
        dates.update(all_page_dates(more, confirmed, one))
    env.globals["page_dates"] = dates
    env.globals["webpage_structured_data"] = webpage_structured_data
    env.filters["validity"] = lambda fee, others=None: _validity_text(
        fee, others, fees_checked_on([fee], confirmed) if hasattr(fee, "id") else None
    )
    env.globals["fees_checked_line"] = lambda fees: fees_checked_line(fees, confirmed)
    env.globals["guided_start"] = guided_start
    env.globals["site_url"] = site_url.rstrip("/") if site_url else None
    env.globals["private_pages"] = _PRIVATE_PAGES
    env.globals["out_root"] = out_dir
    env.globals["contact_topics"] = CONTACT_TOPICS
    env.globals["room_facts"] = ROOM_FACTS
    built = [region, *(one for one, _ in extras)]
    (out_dir / SEARCH_INDEX).write_text(
        json.dumps(
            search_index([(region, data), *extras]), ensure_ascii=False, separators=(",", ":")
        ),
        encoding="utf-8",
    )
    env.globals["shared_pages"] = SHARED_PAGES
    env.globals["other_region_ids"] = " ".join(one.id for one in extra_regions)
    env.globals["region_map_shown"] = len(built) > 1
    _render(
        env,
        "index.html.jinja",
        out_dir / "index.html",
        site=data,
        static_prefix=".",
        region_map=region_map(region, built, "."),
    )
    map_sites = _map_sites(data.index_rows, local_photos)
    _render(
        env,
        "map.html.jinja",
        out_dir / "map" / "index.html",
        site=data,
        map_sites=map_sites,
        region_map=region_map(region, built, "..", "map/"),
        unmapped_rows=[row for row in data.index_rows if row.lat is None],
        unmapped_json=[_room_json(row, local_photos) for row in data.index_rows if row.lat is None],
        static_prefix="..",
    )

    _render(
        env,
        _guide_template(region),
        out_dir / "guide" / "index.html",
        site=data,
        static_prefix="..",
    )
    _render(
        env, "about.html.jinja", out_dir / "about" / "index.html", site=data, static_prefix=".."
    )
    _render(
        env, "contact.html.jinja", out_dir / "contact" / "index.html", site=data, static_prefix=".."
    )
    _render(
        env, "privacy.html.jinja", out_dir / "privacy" / "index.html", site=data, static_prefix=".."
    )
    _render(
        env, "reviews.html.jinja", out_dir / "reviews" / "index.html", site=data, static_prefix=".."
    )
    env.globals["guide_cards"] = [
        card
        for one, one_data in [(region, data), *extras]
        for card in guide_cards(one_data, one, local_photos)
    ]
    env.globals["guide_regions"] = [(one.id, one.name.removeprefix("the ")) for one in built]
    _render_guides(env, data, out_dir)
    # The data downloads were withdrawn (owner decision, 24 December 2026):
    # remove any a previous build left behind.
    _remove_old_downloads(out_dir)
    # Served by the host for any missing address, at any depth: root-absolute links.
    _render(env, "404.html.jinja", out_dir / "404.html", site=data, static_prefix="")
    _render(
        env,
        "shortlist.html.jinja",
        out_dir / "shortlist" / "index.html",
        site=data,
        rooms_json=[
            _room_json(row, local_photos)
            for site_data in (data, *(more for _, more in extras))
            for row in site_data.index_rows
        ],
        static_prefix="..",
    )

    _render_council_pages(env, data, out_dir)

    for one, more in extras:
        env.globals["region"] = one
        region_dir = out_dir / one.id
        _render(
            env,
            "index.html.jinja",
            region_dir / "index.html",
            site=more,
            static_prefix="..",
            root_dir="../",
            region_map=region_map(one, built, ".."),
        )
        _render(
            env,
            "map.html.jinja",
            region_dir / "map" / "index.html",
            site=more,
            map_sites=_map_sites(more.index_rows, local_photos, "../.."),
            unmapped_rows=[row for row in more.index_rows if row.lat is None],
            unmapped_json=[
                _room_json(row, local_photos, "../..") for row in more.index_rows if row.lat is None
            ],
            static_prefix="../..",
            map_root="../..",
            region_map=region_map(one, built, "../..", "map/"),
        )
        _render_guides(env, more, region_dir, one, up="../..")
        _render(
            env,
            _guide_template(one),
            region_dir / "guide" / "index.html",
            site=more,
            static_prefix="../..",
        )
        _render_council_pages(env, more, out_dir)
    env.globals["region"] = region

    static_out = out_dir / "static"
    if static_out.exists():
        shutil.rmtree(static_out)
    shutil.copytree(_STATIC_DIR, static_out)
    write_headers_file(
        out_dir,
        contact,
        analytics=bool(analytics_token),
        robot_check=enquiry_form,
        photo_origins={f"https://{url.netloc}" for url in linked_photos if url.scheme == "https"},
    )
    write_sitemap_and_robots(out_dir, site_url, dates)
    if site_url:
        write_llms_txt(out_dir, site_url.rstrip("/"), data, extras)
        write_security_txt(out_dir, site_url, today or datetime.now(UTC).date())
    if site_url and indexnow_key:
        write_indexnow_files(out_dir, indexnow_key, _PRIVATE_PAGES)
    # Files the host must never serve (Finder's folder notes, editor leftovers).
    (out_dir / ".assetsignore").write_text(".DS_Store\n._*\n*.swp\n", encoding="utf-8")

    return SiteBuildResult(
        out_dir=out_dir,
        authorities=len(data.authorities),
        rooms=sum(len(page.rooms) for page in data.authorities),
        fees=sum(len(room.fees) for page in data.authorities for room in page.rooms),
        # Rooms, not pins: a room shown at several offices counts once.
        pinned_rooms=len({room["room_id"] for site in map_sites for room in site["rooms"]}),
        map_sites=len(map_sites),
    )
