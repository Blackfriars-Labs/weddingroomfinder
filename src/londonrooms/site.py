"""Phase 5: static site generation from verified records only.

Project rule 4 ("only verified rows are published") is re-asserted here rather
than trusted: every record read from ``data/verified/<authority>.json`` must
already carry ``meta.status=verified``, or the build fails loudly instead of
silently publishing something a human never approved.

The site is plain, server-rendered HTML — one room page, one authority page,
and an index with three comparison tables (rooms, fees, booking terms) — built
with Jinja2 from the same pydantic models that validate the data. No
client-side framework; see the README for why.
"""

from __future__ import annotations

import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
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
class SiteData:
    """Everything the templates render, assembled from every verified authority."""

    authorities: list[AuthorityPage]
    generated_at: datetime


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
    return SiteData(authorities=authorities, generated_at=datetime.now(UTC))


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
