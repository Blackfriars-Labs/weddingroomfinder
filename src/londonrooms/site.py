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

import re
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from londonrooms.constants import (
    GOV_UK_GIVE_NOTICE_URL,
    GOV_UK_MARRIAGE_VENUES_URL,
    HOW_TO_USE_NOTE,
    SITE_DISCLAIMER,
)
from londonrooms.models import Authority, BookingTerms, FeeEntry, NoticeGuidance, RecordStatus, Room
from londonrooms.registry import Registry, RegistryError
from londonrooms.review import RECORD_KINDS, load_verified

#: Canonical weekly order; "bank_holiday" is handled separately since it is
#: not a day of the week and never implied by a "Monday to Friday"-style range.
_DAY_ORDER = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONDAY_TO_THURSDAY_DAYS = {"monday", "tuesday", "wednesday", "thursday"}
_FRIDAY_DAYS = {"friday"}
_SATURDAY_DAYS = {"saturday"}
_SUNDAY_OR_BANK_HOLIDAY_DAYS = {"sunday", "bank_holiday"}
_DAY_RANGE_RE = re.compile(
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"\s*(?:to|-|–|—)\s*"
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
)

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_STATIC_DIR = _TEMPLATES_DIR / "static"


class SiteError(Exception):
    """A build-time violation of the publication rules, or a missing input."""


@dataclass
class RoomPage:
    """A room and the fees/notices that reference it."""

    room: Room
    fees: list[FeeEntry] = field(default_factory=list)
    notices: list[NoticeGuidance] = field(default_factory=list)


@dataclass
class AuthorityPage:
    """Everything published for one authority."""

    authority: Authority
    rooms: list[RoomPage] = field(default_factory=list)
    booking_terms: BookingTerms | None = None

    @property
    def authority_id(self) -> str:
        return self.authority.id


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
    first_availability: str
    available_days: list[str]


@dataclass
class SiteData:
    """Everything the templates render, assembled from every verified authority."""

    authorities: list[AuthorityPage]
    index_rows: list[IndexRow]
    generated_at: datetime


def _expand_day_text(text: str) -> set[str]:
    """Canonical day tokens implied by one free-text ``bookable_days`` entry."""
    lowered = text.lower()
    days: set[str] = set()
    if "bank holiday" in lowered:
        days.add("bank_holiday")
    match = _DAY_RANGE_RE.search(lowered)
    if match:
        start, end = _DAY_ORDER.index(match.group(1)), _DAY_ORDER.index(match.group(2))
        if start <= end:
            days.update(_DAY_ORDER[start : end + 1])
        else:
            days.update(_DAY_ORDER[start:] + _DAY_ORDER[: end + 1])
        return days
    for day in _DAY_ORDER:
        if day in lowered:
            days.add(day)
    return days


def _available_days(room: Room, fees: list[FeeEntry]) -> list[str]:
    """Days a room is known to be bookable on, from its fees and its own text."""
    days: set[str] = set()
    for fee in fees:
        if fee.day_type_normalised:
            days.update(fee.day_type_normalised)
    if room.bookable_days:
        for text in room.bookable_days:
            days.update(_expand_day_text(text))
    order = [*_DAY_ORDER, "bank_holiday"]
    return sorted(days, key=order.index)


def _fee_bucket_amount(fees: list[FeeEntry], bucket_days: set[str]) -> Decimal | None:
    """The lowest current (earliest valid_from) fee per day_type overlapping ``bucket_days``.

    A room can have more than one price for the same bucket (different day_types,
    or a daytime/evening time_band on the same day_type); showing a single plain
    number means picking one, so this takes the cheapest of the currently-applicable
    options rather than inventing or arbitrarily picking the first.
    """
    best: dict[tuple[str | None, str | None], FeeEntry] = {}
    for fee in fees:
        if fee.amount_gbp is None or not fee.day_type_normalised:
            continue
        if not (set(fee.day_type_normalised) & bucket_days):
            continue
        key = (fee.day_type, fee.time_band)
        current = best.get(key)
        if current is None or (
            fee.valid_from is not None
            and (current.valid_from is None or fee.valid_from < current.valid_from)
        ):
            best[key] = fee
    if not best:
        return None
    return min(fee.amount_gbp for fee in best.values() if fee.amount_gbp is not None)


def _registrar_attendance_fee_amount(fees: list[FeeEntry]) -> Decimal | None:
    """A fee explicitly for registrar attendance, if the page ever stated one for this room."""
    for fee in fees:
        if fee.amount_gbp is not None and fee.day_type and "registrar" in fee.day_type.lower():
            return fee.amount_gbp
    return None


def _first_availability_display(fees: list[FeeEntry]) -> str:
    dates = [fee.valid_from for fee in fees if fee.valid_from is not None]
    return min(dates).isoformat() if dates else "not stated"


def _format_room_address(room: Room) -> str:
    parts = [part for part in (room.building_name, room.address, room.postcode) if part]
    return ", ".join(parts) if parts else "not stated"


def _build_index_rows(authorities: list[AuthorityPage]) -> list[IndexRow]:
    rows: list[IndexRow] = []
    for page in authorities:
        for room_page in page.rooms:
            room = room_page.room
            fees = room_page.fees
            rows.append(
                IndexRow(
                    authority_name=page.authority.name,
                    authority_id=page.authority_id,
                    room_id=room.id,
                    room_name=room.room_name,
                    image_url=str(room.image_url) if room.image_url is not None else None,
                    capacity_total=room.capacity_total,
                    monday_to_thursday_fee=_fee_bucket_amount(fees, _MONDAY_TO_THURSDAY_DAYS),
                    friday_fee=_fee_bucket_amount(fees, _FRIDAY_DAYS),
                    saturday_fee=_fee_bucket_amount(fees, _SATURDAY_DAYS),
                    sunday_bank_holiday_fee=_fee_bucket_amount(fees, _SUNDAY_OR_BANK_HOLIDAY_DAYS),
                    registrar_fee=_registrar_attendance_fee_amount(fees),
                    address=_format_room_address(room),
                    first_availability=_first_availability_display(fees),
                    available_days=_available_days(room, fees),
                )
            )
    return rows


def _assert_verified(authority_id: str, records: list[Any]) -> None:
    for record in records:
        if record.meta.status is not RecordStatus.VERIFIED:
            raise SiteError(
                f"'{authority_id}': record '{record.id}' in data/verified/ is not "
                f"meta.status=verified (found {record.meta.status}); refusing to publish it"
            )


def load_site_data(verified_dir: Path, registry: Registry) -> SiteData:
    """Read every ``data/verified/<authority>.json`` file into render-ready pages."""
    paths = sorted(verified_dir.glob("*.json"))
    if not paths:
        raise SiteError(f"no verified authority files found in {verified_dir}")

    authorities: list[AuthorityPage] = []
    for path in paths:
        authority_id = path.stem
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

        room_pages = [
            RoomPage(
                room=room,
                fees=sorted(fees_by_room.get(room.id, []), key=lambda f: f.day_type or ""),
                notices=notices_by_room.get(room.id, []),
            )
            for room in sorted(records.rooms, key=lambda r: r.room_name.casefold())
        ]
        booking_terms = records.booking_terms[0] if records.booking_terms else None

        authorities.append(
            AuthorityPage(authority=authority, rooms=room_pages, booking_terms=booking_terms)
        )

    authorities.sort(key=lambda page: page.authority.name.casefold())
    return SiteData(
        authorities=authorities,
        index_rows=_build_index_rows(authorities),
        generated_at=datetime.now(UTC),
    )


def _environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "jinja"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["yesno"] = lambda value: (
        "Not stated" if value is None else ("Yes" if value else "No")
    )
    env.filters["money"] = lambda value: "not stated" if value is None else format(value, ",.2f")
    env.globals.update(
        site_disclaimer=SITE_DISCLAIMER,
        how_to_use_note=HOW_TO_USE_NOTE,
        gov_uk_marriage_venues_url=GOV_UK_MARRIAGE_VENUES_URL,
        gov_uk_give_notice_url=GOV_UK_GIVE_NOTICE_URL,
    )
    return env


def _render(env: Environment, template_name: str, out_path: Path, **context: Any) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(env.get_template(template_name).render(**context), encoding="utf-8")


@dataclass
class SiteBuildResult:
    out_dir: Path
    authorities: int
    rooms: int
    fees: int


def build_site(verified_dir: Path, registry: Registry, out_dir: Path) -> SiteBuildResult:
    """Render the full static site into ``out_dir``. Raises :class:`SiteError`."""
    data = load_site_data(verified_dir, registry)
    env = _environment()

    out_dir.mkdir(parents=True, exist_ok=True)
    _render(env, "index.html.jinja", out_dir / "index.html", site=data, static_prefix=".")

    for page in data.authorities:
        authority_dir = out_dir / "authorities" / page.authority_id
        _render(
            env,
            "authority.html.jinja",
            authority_dir / "index.html",
            site=data,
            authority=page,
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

    static_out = out_dir / "static"
    if static_out.exists():
        shutil.rmtree(static_out)
    shutil.copytree(_STATIC_DIR, static_out)

    return SiteBuildResult(
        out_dir=out_dir,
        authorities=len(data.authorities),
        rooms=sum(len(page.rooms) for page in data.authorities),
        fees=sum(len(room.fees) for page in data.authorities for room in page.rooms),
    )
