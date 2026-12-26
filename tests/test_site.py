"""Tests for Phase 5: static site generation from verified records only."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from html import unescape as html_unescape
from pathlib import Path

import pytest
from typer.testing import CliRunner

from londonrooms.cli import app
from londonrooms.models import (
    Authority,
    BookingTerms,
    FeeEntry,
    NoticeGuidance,
    RecordStatus,
    Room,
)
from londonrooms.registry import Registry
from londonrooms.review import AuthorityRecords, approve_all_pending, write_verified
from londonrooms.site import ContactForm, SiteError, build_site, load_site_data

AUTHORITY_ID = "example-borough"


@pytest.fixture
def registry(authority: Authority) -> Registry:
    return Registry([authority])


@pytest.fixture
def verified_dir(
    tmp_path: Path,
    room: Room,
    fee: FeeEntry,
    booking_terms: BookingTerms,
    notice_guidance: NoticeGuidance,
) -> Path:
    extracted_dir = tmp_path / "extracted"
    verified_dir = tmp_path / "verified"
    payload = {
        "authority_id": AUTHORITY_ID,
        "extracted_at": datetime(2026, 11, 1, tzinfo=UTC).isoformat(),
        "model": "claude-test",
        "usage": {"input_tokens": 100, "output_tokens": 50},
        "pages_extracted": 1,
        "snapshots": [],
        "failed_pages": [],
        "rooms": [room.model_dump(mode="json")],
        "fees": [fee.model_dump(mode="json")],
        "booking_terms": [booking_terms.model_dump(mode="json")],
        "notice_guidance": [notice_guidance.model_dump(mode="json")],
        "warnings": [],
    }
    extracted_dir.mkdir(parents=True, exist_ok=True)
    (extracted_dir / f"{AUTHORITY_ID}.json").write_text(json.dumps(payload), encoding="utf-8")

    approve_all_pending(
        extracted_dir,
        verified_dir,
        AUTHORITY_ID,
        reviewer="Jane Doe",
        now=datetime(2026, 11, 7, tzinfo=UTC),
    )
    return verified_dir


def test_load_site_data_groups_fees_and_notices_by_room(
    verified_dir: Path, registry: Registry, room: Room, fee: FeeEntry
) -> None:
    data = load_site_data(verified_dir, registry)
    assert len(data.authorities) == 1
    page = data.authorities[0]
    assert page.authority.id == AUTHORITY_ID
    assert len(page.rooms) == 1
    room_page = page.rooms[0]
    assert room_page.room.id == room.id
    assert [f.id for f in room_page.fees] == [fee.id]
    assert len(room_page.notices) == 1
    assert page.booking_terms is not None


def test_load_site_data_requires_verified_dir_with_content(
    tmp_path: Path, registry: Registry
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SiteError, match="no verified authority files"):
        load_site_data(empty, registry)


def test_load_site_data_requires_a_matching_registry_entry(
    verified_dir: Path, tmp_path: Path
) -> None:
    empty_registry = Registry([])
    with pytest.raises(SiteError, match="no matching entry"):
        load_site_data(verified_dir, empty_registry)


def test_load_site_data_rejects_an_unverified_record(
    tmp_path: Path, registry: Registry, room: Room
) -> None:
    verified = tmp_path / "verified"
    unverified_room = room.model_copy(
        update={"meta": room.meta.model_copy(update={"status": RecordStatus.UNVERIFIED})}
    )
    write_verified(verified, AuthorityRecords(authority_id=AUTHORITY_ID, rooms=[unverified_room]))
    with pytest.raises(SiteError, match="is not meta.status=verified"):
        load_site_data(verified, registry)


def test_build_site_writes_index_authority_and_room_pages(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    out_dir = tmp_path / "site"
    result = build_site(verified_dir, registry, out_dir)

    assert result.authorities == 1
    assert result.rooms == 1
    assert result.fees == 1

    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "The Oak Room" in index
    assert "London Borough of Example" in index

    authority_page = (out_dir / "authorities" / AUTHORITY_ID / "index.html").read_text(
        encoding="utf-8"
    )
    assert "London Borough of Example" in authority_page
    assert "£50" in authority_page  # deposit

    room_page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert "The Oak Room" in room_page
    assert "£180" in room_page
    assert (out_dir / "static" / "style.css").exists()


def test_build_site_is_idempotent_on_static_assets(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    build_site(verified_dir, registry, out_dir)
    assert (out_dir / "static" / "style.css").exists()


def _write_one_authority_registry(tmp_path: Path) -> Path:
    path = tmp_path / "authorities.yaml"
    path.write_text(
        f"- id: {AUTHORITY_ID}\n"
        "  name: London Borough of Example\n"
        "  fees_page_urls:\n"
        "    - https://www.example.gov.uk/ceremonies/fees\n",
        encoding="utf-8",
    )
    return path


def test_cli_site_build_reports_counts(verified_dir: Path, tmp_path: Path) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    out_dir = tmp_path / "site"
    result = CliRunner().invoke(
        app,
        [
            "site",
            "build",
            "--path",
            str(registry_path),
            "--verified-path",
            str(verified_dir),
            "--out",
            str(out_dir),
        ],
    )
    assert result.exit_code == 0
    assert "1 authorities, 1 rooms, 1 fees" in result.output
    assert (out_dir / "index.html").exists()


def test_cli_site_build_fails_without_verified_data(tmp_path: Path) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    empty = tmp_path / "empty"
    empty.mkdir()
    result = CliRunner().invoke(
        app,
        [
            "site",
            "build",
            "--path",
            str(registry_path),
            "--verified-path",
            str(empty),
            "--out",
            str(tmp_path / "site"),
        ],
    )
    assert result.exit_code == 1
    assert "no verified authority files" in result.output


def test_map_page_pins_only_geocoded_rooms_with_their_lowest_day_fee(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    from londonrooms.locations import GeocodeCache, GeoPoint

    out_dir = tmp_path / "site"
    cache = GeocodeCache(points={"EX1 1AA": GeoPoint(51.5, -0.1)})
    result = build_site(verified_dir, registry, out_dir, geocode=cache)

    assert (result.pinned_rooms, result.map_sites) == (1, 1)
    page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    payload = page.split('<script id="map-data" type="application/json">')[1].split("</script>")[0]
    sites = json.loads(payload)
    assert len(sites) == 1
    assert sites[0]["lowest_fee"] == "180"
    card = sites[0]["rooms"][0]
    assert card["room_name"] == "The Oak Room"
    assert card["postcode"] == "EX1 1AA"
    assert card["location_basis"] == "room_record"
    assert "Not on the map yet" not in page


def test_map_page_lists_rooms_without_a_geocoded_postcode(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    result = build_site(verified_dir, registry, out_dir)  # no geocode cache: nothing pinned
    assert result.pinned_rooms == 0
    page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    assert "Not on the map yet (1 room)" in page


def test_authority_page_shows_approved_venue_fees_and_index_does_not(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from londonrooms.models import ApprovedVenueFee
    from londonrooms.review import load_verified

    records = load_verified(verified_dir, AUTHORITY_ID)
    venue_fee = ApprovedVenueFee.model_validate(
        {
            "id": "example-borough-approved-venue-saturday",
            "authority_id": AUTHORITY_ID,
            "day_type": "Saturday",
            "amount_gbp": "690.50",
            "valid_from": "2026-04-01",
            "source_url": "https://example.gov.uk/approved-venues",
            "source_snippet": "Saturday £690.50",
            "fetched_at": "2026-11-07T12:00:00+00:00",
            "meta": {
                "status": "verified",
                "verified_by": "Jane Doe",
                "verified_at": "2026-11-08T00:00:00+00:00",
            },
        }
    )
    records.approved_venue_fees = [venue_fee]
    write_verified(verified_dir, records)

    out_dir = tmp_path / "site"
    result = build_site(verified_dir, registry, out_dir)
    assert result.rooms == 1  # not counted as a room

    page = (out_dir / "authorities" / AUTHORITY_ID / "index.html").read_text(encoding="utf-8")
    assert "Ceremonies at an approved venue" in page
    assert "£690.50" in page
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "690.50" not in index


def test_build_site_removes_pages_for_rooms_no_longer_published(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    stale = out_dir / "rooms" / "example-borough-old-room" / "index.html"
    stale.parent.mkdir(parents=True)
    stale.write_text("old", encoding="utf-8")
    build_site(verified_dir, registry, out_dir)
    assert not stale.exists()


def _approved_type(room: Room, room_type: str) -> list[object]:
    from londonrooms.room_types import RoomTypeEntry

    return [
        RoomTypeEntry.model_validate(
            {
                "room_id": room.id,
                "authority_id": room.authority_id,
                "room_name": room.room_name,
                "type": room_type,
                "basis": "room_name",
                "reason": "test",
                "approved_by": "Jane Doe",
                "approved_at": "2026-12-01",
            }
        )
    ]


def test_index_and_room_page_show_an_approved_room_type_and_lead_to_the_calendar(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, room_types=_approved_type(room, "statutory"))  # type: ignore[arg-type]
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'data-value="Statutory"' in index
    assert "On your date" in index
    assert "booking-url" not in index  # the date column leads to the room's own calendar
    room_page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert 'class="type-badge type-statutory"' in room_page
    # Couples are sent to the calendar on this page, not to the council's website.
    assert '<a href="#calendar">Pick a date in Days and prices</a>' in room_page
    assert 'How to book</th><td><a href="#calendar">Pick a date below' in room_page
    assert "This room on the council's website" not in room_page
    # The council's own page is a quiet link at the end of its page here.
    council_page = (out_dir / "authorities" / room.authority_id / "index.html").read_text(
        encoding="utf-8"
    )
    assert "The council's ceremonies page" in council_page.split("</section>")[-1]


def test_unapproved_room_types_are_not_shown(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    entries = _approved_type(room, "statutory")
    unapproved = [e.model_copy(update={"approved_by": None}) for e in entries]  # type: ignore[attr-defined]
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, room_types=unapproved)
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'data-value=""' in index
    assert 'data-value="Statutory"' not in index
    assert 'class="type-legend"' not in index


def test_map_pin_price_leaves_out_statutory_rooms_unless_that_is_all(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    from londonrooms.locations import GeocodeCache, GeoPoint

    cache = GeocodeCache(points={"EX1 1AA": GeoPoint(51.5, -0.1)})
    out_dir = tmp_path / "site"
    build_site(
        verified_dir,
        registry,
        out_dir,
        geocode=cache,
        room_types=_approved_type(room, "statutory"),  # type: ignore[arg-type]
    )
    page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    payload = page.split('<script id="map-data" type="application/json">')[1].split("</script>")[0]
    site = json.loads(payload)[0]
    # Only a statutory room here, so its fee is still shown, flagged as such.
    assert site["lowest_fee"] == "180"
    assert site["only_statutory"] is True
    assert site["rooms"][0]["room_type"] == "statutory"


def test_map_rooms_carry_search_data_and_room_page_links_to_its_pin(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    from londonrooms.locations import GeocodeCache, GeoPoint

    cache = GeocodeCache(points={"EX1 1AA": GeoPoint(51.5, -0.1)})
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, geocode=cache)
    page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    payload = page.split('<script id="map-data" type="application/json">')[1].split("</script>")[0]
    card = json.loads(payload)[0]["rooms"][0]
    assert any(option[1] == 180.0 for option in card["options"])
    assert isinstance(card["available_days"], list)
    assert 'id="map-guests"' in page and "dates.js" in page

    room_page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert f"map/#room={room.id}" in room_page
    # At the bottom of the room page, a zoomable map of where the room is.
    where = room_page.index('<h2 id="location-title">Where it is</h2>')
    assert where > room_page.index("Room details")
    pins_tag = '<script id="location-pins" type="application/json">'
    pins = room_page.split(pins_tag)[1].split("</script>")[0]
    assert json.loads(pins) == [{"lat": 51.5, "lng": -0.1, "label": room.room_name}]
    assert "leaflet.js" in room_page and "location-map.js" in room_page


def test_room_page_has_no_map_link_when_the_room_is_not_pinned(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    room_page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert "View on map" not in room_page
    assert "Where it is" not in room_page and "leaflet" not in room_page


def test_index_rows_carry_quick_search_data(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'id="guests-input"' in index and 'id="budget-input"' in index
    assert "data-capacity=" in index and "data-options=" in index


def test_guide_page_is_built_linked_and_cites_gov_uk(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    guide = (out_dir / "guide" / "index.html").read_text(encoding="utf-8")
    assert "How civil weddings work" in guide
    assert "at least 29 days" in guide
    assert "https://www.gov.uk/marriages-civil-partnerships/give-notice" in guide
    assert "not legal advice" in guide
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'href="./guide/"' in index or 'href="guide/"' in index


def test_council_photos_are_marked_so_failed_loads_can_be_hidden(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    room_page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert "static/images.js" in room_page
    if room.image_url:
        assert "data-council-photo" in room_page
    assert (out_dir / "static" / "images.js").exists()


def test_an_open_licence_photo_shows_its_author_and_licence(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from datetime import date

    from londonrooms.photos import PhotoSource
    from londonrooms.review import load_verified

    records = load_verified(verified_dir, AUTHORITY_ID)
    bare = records.rooms[0].model_copy(update={"image_url": None})
    records.rooms = [bare]
    write_verified(verified_dir, records)
    source = PhotoSource(
        room_id=bare.id,
        image_url="https://upload.example.org/hall.jpg",
        page_url="https://commons.example.org/wiki/File:Hall.jpg",
        credit="A. Photographer, CC BY-SA 4.0",
        approved_by="Project owner",
        approved_at=date(2026, 12, 23),
    )
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, photo_sources=[source])
    page = (out_dir / "rooms" / bare.id / "index.html").read_text(encoding="utf-8")
    assert "commons.example.org/wiki/File:Hall.jpg" in page
    assert "A. Photographer, CC BY-SA 4.0" in page


def test_pages_use_the_local_photo_copy_when_one_is_saved(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    import io

    from PIL import Image
    from pydantic import HttpUrl

    from londonrooms.photos import PhotoEntry, PhotoStore
    from londonrooms.review import load_verified

    records = load_verified(verified_dir, AUTHORITY_ID)
    room = records.rooms[0].model_copy(
        update={"image_url": HttpUrl("https://example.gov.uk/oak.jpg")}
    )
    records.rooms = [room]
    write_verified(verified_dir, records)
    assert room.image_url is not None
    photo_dir = tmp_path / "photos"
    photo_dir.mkdir()
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30)).save(buffer, "JPEG")
    (photo_dir / f"{room.id}.jpg").write_bytes(buffer.getvalue())
    store = PhotoStore(directory=photo_dir)
    store.entries[room.id] = PhotoEntry(
        room_id=room.id,
        source_url=str(room.image_url),
        file=f"{room.id}.jpg",
        content_type="image/jpeg",
        sha256="x",
        bytes=len(buffer.getvalue()),
        fetched_at=datetime(2026, 12, 18, tzinfo=UTC),
    )
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, photos=store)
    assert (out_dir / "photos" / f"{room.id}.webp").exists()
    # Tables and cards use the small copy; the room page uses the large one.
    assert (out_dir / "photos" / "thumbs" / f"{room.id}.webp").exists()
    assert (out_dir / "photos" / "share" / f"{room.id}.jpg").exists()
    assert f'src="./photos/thumbs/{room.id}.webp"' in (out_dir / "index.html").read_text(
        encoding="utf-8"
    )
    room_page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert f'src="../../photos/{room.id}.webp"' in room_page
    assert str(room.image_url) in room_page  # credit links to the original


def test_rooms_carry_a_from_price_for_cards(
    verified_dir: Path, registry: Registry, fee: FeeEntry, tmp_path: Path
) -> None:
    data = load_site_data(verified_dir, registry)
    row = data.index_rows[0]
    assert row.price_from is not None
    assert row.price_from.amount == fee.amount_gbp
    assert row.price_from.several is False

    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'class="view-switch"' in index and 'class="cell-summary"' in index
    authority = (out_dir / "authorities" / AUTHORITY_ID / "index.html").read_text(encoding="utf-8")
    assert "summary-price" in authority


def test_every_london_council_has_one_area() -> None:
    from londonrooms.site import LONDON_AREAS, area_of

    ids = [i for ids in LONDON_AREAS.values() for i in ids]
    assert len(ids) == len(set(ids)) == 33
    assert area_of("westminster") == "Central"
    assert area_of("not-a-council") == "Other"


def test_where_search_groups_councils_and_marks_uncovered_ones(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "<optgroup" in index and 'value="area:' in index
    assert 'data-area="' in index and 'id="near-input"' in index
    assert "static/near.js" in index
    map_page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    assert 'id="map-near"' in map_page and "static/near.js" in map_page


def test_shortlist_page_and_estimate_are_built(
    verified_dir: Path, registry: Registry, room: Room, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    shortlist = (out_dir / "shortlist" / "index.html").read_text(encoding="utf-8")
    assert 'id="shortlist-data"' in shortlist and room.id in shortlist
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert f'data-save-room="{room.id}"' in index
    room_page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert 'id="estimate"' in room_page and "static/estimate.js" in room_page


def test_guided_start_is_off_by_default(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'id="guided"' not in index and 'id="guided-open"' not in index
    assert "guided.js" not in index and "guided-first" not in index
    privacy = (out_dir / "privacy" / "index.html").read_text(encoding="utf-8")
    assert "guided start" not in privacy
    assert "checked by hand" not in index


def test_home_page_has_a_guided_start_hidden_until_scripts_run(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, guided_start=True)
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert '<section class="panel guided" id="guided"' in index
    assert 'id="guided" aria-labelledby="guided-title" hidden' in index
    assert "static/guided.js" in index
    assert index.count('class="guided-step"') == 4


def test_map_counts_every_room_with_the_tables_search_rule(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    map_page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    # Rooms without a pin still count: their data is on the page too.
    assert 'id="map-unmapped"' in map_page and 'id="map-open-only"' in map_page
    dates_js = (out_dir / "static" / "dates.js").read_text(encoding="utf-8")
    map_js = (out_dir / "static" / "map.js").read_text(encoding="utf-8")
    compare_js = (out_dir / "static" / "compare.js").read_text(encoding="utf-8")
    assert "function searchReason" in dates_js
    assert "Dates.searchReason" in map_js and "Dates.searchReason" in compare_js


def test_budget_has_a_minimum_and_a_maximum_with_a_slider(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    map_page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    for page, min_id, max_id in (
        (index, "budget-min-input", "budget-input"),
        (map_page, "map-budget-min", "map-budget"),
    ):
        assert f'id="{min_id}"' in page and f'id="{max_id}"' in page
        assert 'data-slide="min"' in page and 'data-slide="max"' in page
        assert "budget.js" in page
    dates_js = (out_dir / "static" / "dates.js").read_text(encoding="utf-8")
    assert '"budgetmin"' in dates_js and '"under-budget"' in dates_js


def test_budget_slider_tops_out_at_the_dearest_current_fee(
    verified_dir: Path, registry: Registry
) -> None:
    from londonrooms.site import load_site_data

    data = load_site_data(verified_dir, registry)
    ceiling = data.budget_ceiling
    assert ceiling % 100 == 0
    dearest = max(
        (o.amount for row in data.index_rows for o in row.options if o.days), default=None
    )
    if dearest is not None:
        assert ceiling >= dearest


def test_a_council_served_by_another_points_to_it_instead_of_not_covered(
    verified_dir: Path, authority: Authority, tmp_path: Path
) -> None:
    city = Authority(id="city-of-london", name="City of London Corporation", served_by=authority.id)
    other = Authority(id="havering", name="London Borough of Havering")
    registry = Registry([authority, city, other])
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert f'<option value="{authority.name}">City of London (see ' in index
    assert "City of London:</strong> ceremonies are held by the" in index
    assert "<strong>Not covered yet:</strong> London Borough of Havering." in index
    assert not [p for p in registry.coverage_problems() if "served_by" in p]
    bad = Registry([Authority(id="city-of-london", name="City", served_by="nowhere")])
    assert any("served_by nowhere" in p for p in bad.coverage_problems())


def test_about_page_explains_the_sources_and_is_linked_from_every_page(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    about = (out_dir / "about" / "index.html").read_text(encoding="utf-8")
    assert "not run by, or connected to, any council" in about
    for removed in (
        "Where it comes from",
        "How each detail is checked",
        "What it never does",
        "What it cannot tell you",
        "never an estimate",
    ):
        assert removed not in about
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'href="./about/"' in index


def test_contact_form_posts_to_the_form_service_and_shows_no_email(
    verified_dir: Path, registry: Registry, room: Room, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    contact = ContactForm("https://api.web3forms.com/submit", "public-key-123")
    build_site(verified_dir, registry, out_dir, contact=contact)
    page = (out_dir / "contact" / "index.html").read_text(encoding="utf-8")
    assert 'action="https://api.web3forms.com/submit"' in page
    assert 'name="access_key" value="public-key-123"' in page
    assert 'name="botcheck"' in page and "static/contact.js" in page
    assert 'name="email"' not in page and 'name="name"' not in page
    room_page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert f"contact/?topic=wrong-fee&amp;page=rooms/{room.id}/" in room_page
    for html in out_dir.rglob("*.html"):
        text = html.read_text(encoding="utf-8")
        if html.parent.name == "privacy":  # the site's own address, and no other
            text = text.replace("mailto:enquiries@weddingroomfinder.co.uk", "")
        assert "mailto:" not in text or "authorities" in str(html)


def test_without_a_contact_form_no_link_points_to_it(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    assert "contact/index.html" not in (out_dir / "index.html").read_text(encoding="utf-8")
    assert "not available yet" in (out_dir / "contact" / "index.html").read_text(encoding="utf-8")


def test_contact_form_settings_refuse_an_email_address_or_plain_http() -> None:
    with pytest.raises(SiteError):
        ContactForm("https://formsubmit.co/someone@example.org")
    with pytest.raises(SiteError):
        ContactForm("http://api.web3forms.com/submit")


def test_privacy_page_lists_browser_storage_and_outside_services(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(
        verified_dir, registry, out_dir, contact=ContactForm("https://api.web3forms.com/submit")
    )
    privacy = (out_dir / "privacy" / "index.html").read_text(encoding="utf-8")
    assert "no cookies" in privacy
    for service in ("postcodes.io", "OpenStreetMap", "Web3Forms"):
        assert service in privacy
    assert 'href="./privacy/"' in (out_dir / "index.html").read_text(encoding="utf-8")
    # The page must name every outside host the site's own code contacts.
    static = out_dir / "static"
    for host in ("api.postcodes.io", "tile.openstreetmap.org"):
        assert any(host in js.read_text(encoding="utf-8") for js in static.glob("*.js"))


def test_map_loads_leaflet_from_the_site_itself(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    map_page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    assert "unpkg.com" not in map_page
    assert "static/vendor/leaflet-1.9.4/leaflet.js" in map_page
    vendor = out_dir / "static" / "vendor" / "leaflet-1.9.4"
    assert {p.name for p in vendor.iterdir()} >= {"leaflet.js", "leaflet.css", "LICENSE"}
    for html in out_dir.rglob("*.html"):
        assert "unpkg.com" not in html.read_text(encoding="utf-8")


def test_headers_file_allows_each_inline_script_and_the_form_service(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    import base64
    import hashlib
    import re

    out_dir = tmp_path / "site"
    build_site(
        verified_dir, registry, out_dir, contact=ContactForm("https://api.web3forms.com/submit")
    )
    headers = (out_dir / "_headers").read_text(encoding="utf-8")
    policy = next(line for line in headers.splitlines() if "Content-Security-Policy" in line)
    inline = {
        body
        for html in out_dir.rglob("*.html")
        for body in re.findall(r"<script>(.*?)</script>", html.read_text(encoding="utf-8"), re.S)
    }
    assert inline, "the home and guide pages have inline scripts"
    for body in inline:
        digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
        assert f"'sha256-{digest}'" in policy
    assert "connect-src 'self' https://api.postcodes.io https://api.web3forms.com" in policy
    assert "form-action 'self' https://api.web3forms.com" in policy
    assert "unsafe-eval" not in policy
    assert "/static/fonts/*\n  Cache-Control: public, max-age=31536000, immutable" in headers


def test_browsers_are_told_to_use_https_only(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    every_page = (out_dir / "_headers").read_text(encoding="utf-8").split("\n\n")[0]
    assert every_page.startswith("/*\n")
    assert "\n  Strict-Transport-Security: max-age=604800" in every_page
    # Other names under the domain, and browsers' built-in lists, are left alone.
    assert "includeSubDomains" not in every_page and "preload" not in every_page


@pytest.mark.parametrize(
    ("photo", "allowed"),
    [
        (None, ""),
        ("https://www.example.gov.uk/oak.jpg", " https://www.example.gov.uk"),
        ("http://plain.example.gov.uk/oak.jpg", ""),
    ],
)
def test_pictures_load_only_from_the_sites_the_pages_use(
    verified_dir: Path, registry: Registry, tmp_path: Path, photo: str | None, allowed: str
) -> None:
    for path in verified_dir.glob("*.json"):
        text = re.sub(
            r'"image_url": ("[^"]*"|null)',
            f'"image_url": {json.dumps(photo)}',
            path.read_text(encoding="utf-8"),
        )
        path.write_text(text, encoding="utf-8")
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    headers = (out_dir / "_headers").read_text(encoding="utf-8")
    images = re.search(r"img-src ([^;]*);", headers)
    assert images is not None
    assert images[1] == "'self' data: https://tile.openstreetmap.org" + allowed


def test_security_txt_says_where_to_report_a_problem(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(
        verified_dir, registry, out_dir, site_url="https://example.org/", today=date(2026, 12, 26)
    )
    assert (out_dir / ".well-known" / "security.txt").read_text(encoding="utf-8").splitlines() == [
        "Contact: mailto:enquiries@weddingroomfinder.co.uk",
        "Expires: 2027-12-21T00:00:00Z",
        "Preferred-Languages: en",
        "Canonical: https://example.org/.well-known/security.txt",
    ]


def test_build_tells_the_host_to_skip_finder_files(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    assert ".DS_Store" in (out_dir / ".assetsignore").read_text(encoding="utf-8").splitlines()


def test_privacy_page_says_who_to_write_to_and_what_rights_people_have(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)  # with the enquiry form off: these always apply
    privacy = (out_dir / "privacy" / "index.html").read_text(encoding="utf-8")
    for section in ("who-runs-this-site", "outside-the-uk", "your-rights"):
        assert f'id="{section}"' in privacy
    assert "mailto:enquiries@weddingroomfinder.co.uk" in privacy
    assert "https://ico.org.uk/make-a-complaint/" in privacy


def test_privacy_page_names_the_host(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    page = (out_dir / "privacy" / "index.html").read_text(encoding="utf-8")
    assert "<strong>Cloudflare</strong> hosts the site" in page


def test_not_found_page_uses_links_that_work_at_any_depth(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    page = (out_dir / "404.html").read_text(encoding="utf-8")
    assert 'href="/static/style.css"' in page and 'href="/"' in page


def test_sitemap_lists_every_public_page_by_its_clean_address(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, site_url="https://example.org/")
    sitemap = (out_dir / "sitemap.xml").read_text(encoding="utf-8")
    room_id = next(p.name for p in (out_dir / "rooms").iterdir() if p.is_dir())
    assert "<loc>https://example.org/</loc>" in sitemap
    assert f"<loc>https://example.org/rooms/{room_id}/</loc>" in sitemap
    assert "<loc>https://example.org/map/</loc>" in sitemap
    assert "index.html" not in sitemap and "shortlist" not in sitemap and "404" not in sitemap
    robots = (out_dir / "robots.txt").read_text(encoding="utf-8")
    assert "Sitemap: https://example.org/sitemap.xml" in robots

    room_page = (out_dir / "rooms" / room_id / "index.html").read_text(encoding="utf-8")
    assert f'<link rel="canonical" href="https://example.org/rooms/{room_id}/">' in room_page
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://example.org/">' in index
    assert "index.html" not in re.sub(r"<script.*?</script>", "", index, flags=re.S)
    shortlist = (out_dir / "shortlist" / "index.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex">' in shortlist and "canonical" not in shortlist
    assert "canonical" not in (out_dir / "404.html").read_text(encoding="utf-8")


def test_without_a_site_address_there_is_no_sitemap(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    assert not (out_dir / "sitemap.xml").exists()
    assert "Sitemap" not in (out_dir / "robots.txt").read_text(encoding="utf-8")


def test_every_page_has_its_own_description(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)

    def description(page: Path) -> str:
        return re.search(r'<meta name="description" content="([^"]*)">', page.read_text("utf-8"))[1]  # type: ignore[index]

    pages = [p for p in out_dir.rglob("index.html") if "shortlist" not in p.parts]
    found = {description(p) for p in pages}
    assert len(found) == len(pages), "no two pages share a description"
    for text in found:
        assert 50 <= len(text) <= 160, text
    room_dir = next(p for p in (out_dir / "rooms").iterdir() if p.is_dir())
    room_text = description(room_dir / "index.html")
    assert "register office ceremony room" in room_text
    # The example fee ended on 31 March 2026: an ended price is never shown.
    assert "£" not in room_text
    assert "Compare 1 register office ceremony rooms across 1 London councils" in description(
        out_dir / "index.html"
    )


def test_room_description_states_only_published_details() -> None:
    from londonrooms.models import Room
    from londonrooms.site import room_description

    base = dict(id="x-room-a", authority_id="x", room_name="Oak Room")
    room = Room.model_construct(**base, building_name="Town Hall", capacity_total=None)
    text = room_description(room, "London Borough of Example")
    assert text.startswith("Oak Room at Town Hall, Example: ")
    assert "Capacity" not in text
    room = Room.model_construct(**base, building_name=None, capacity_total=40)
    assert "Capacity 40." in room_description(room, "London Borough of Example")


def test_place_names_are_what_people_search_for() -> None:
    from londonrooms.site import place_name

    for council, place in {
        "London Borough of Hackney": "Hackney",
        "Royal Borough of Kensington and Chelsea": "Kensington and Chelsea",
        "City of London Corporation": "City of London",
        "Derby City Council": "Derby",
        "Durham County Council": "Durham",
        "Conwy County Borough Council": "Conwy",
        "The Highland Council": "Highland",
        "Council of the Isles of Scilly": "Isles of Scilly",
        "Comhairle nan Eilean Siar": "Comhairle nan Eilean Siar",
    }.items():
        assert place_name(council) == place


def test_titles_say_what_the_page_answers() -> None:
    from londonrooms.models import Room
    from londonrooms.site import authority_title, room_title

    assert authority_title("Cumberland Council", 7) == (
        "Cumberland register office weddings: 7 rooms and costs"
    )
    assert authority_title("Bromley Council", 1) == (
        "Bromley register office weddings: room and costs"
    )
    assert authority_title("Bournemouth, Christchurch and Poole Council", 6) == (
        "Bournemouth, Christchurch and Poole register office weddings and costs"
    )
    # No fees published, or no rooms: the title promises neither.
    assert "cost" not in authority_title("Bury Council", 2, has_fees=False)
    assert "rooms" not in authority_title("Mid and East Antrim Borough Council", 0)

    def title(council: str, fees: bool = True, **details: object) -> str:
        base = dict(id="x", authority_id="x", building_name=None, capacity_total=40)
        return room_title(Room.model_construct(**{**base, **details}), council, fees)

    hall = dict(room_name="West Room", building_name="Leeds Civic Hall")
    # The council is not repeated when the building already names the place.
    assert title("Leeds City Council", **hall) == (
        "West Room, Leeds Civic Hall: wedding cost and capacity"
    )
    assert title("Leeds City Council", capacity_total=None, **hall) == (
        "West Room, Leeds Civic Hall: wedding cost — WeddingRoomFinder"
    )
    assert "cost" not in title("Leeds City Council", fees=False, **hall)
    assert title("Bath Council", room_name="Oak Room") == (
        "Oak Room, Bath: wedding cost and capacity — WeddingRoomFinder"
    )
    # A building that names part of the council's place is enough, a vague word is not.
    assert (
        title(
            "Royal Borough of Kensington and Chelsea",
            room_name="The Brydon Room",
            building_name="Chelsea Old Town Hall",
        )
        == "The Brydon Room, Chelsea Old Town Hall: wedding cost and capacity"
    )
    assert "West Sussex" in title(
        "West Sussex County Council", room_name="Oak Room", building_name="West Lodge"
    )
    assert "Tower Hamlets" in title(
        "London Borough of Tower Hamlets", room_name="Tower Suite", building_name="Town Hall"
    )
    # A building named after the room is said once.
    assert title(
        "Derry City and Strabane District Council",
        room_name="The Guildhall",
        building_name="The Guildhall, Derry",
    ).startswith("The Guildhall, Derry: wedding cost")
    # A long building gives way before the council does.
    assert title("Bath Council", room_name="Oak Room", building_name="B" * 60) == (
        "Oak Room, Bath: wedding cost and capacity — WeddingRoomFinder"
    )


def test_search_results_show_a_price_only_with_its_end_date(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    def built(day: date) -> tuple[str, str]:
        out_dir = tmp_path / f"site-{day}"
        build_site(verified_dir, registry, out_dir, today=day)
        found = []
        for kind in ("rooms", "authorities"):
            folder = next(p for p in (out_dir / kind).iterdir() if p.is_dir())
            text = (folder / "index.html").read_text(encoding="utf-8")
            match = re.search(r'<meta name="description" content="([^"]*)">', text)
            assert match is not None
            found.append(match[1])
        return found[0], found[1]

    # The example fee runs from 1 April 2025 to 31 March 2026.
    for text in built(date(2025, 6, 1)):
        assert re.search(r"Ceremony fee (from )?£[\d,.]+ until 31 March 2026\.", text), text
        assert len(text) <= 160
    for text in built(date(2026, 4, 1)):
        assert "£" not in text

    for path in verified_dir.glob("*.json"):
        records = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r'"valid_to": "[^"]*"', '"valid_to": null', records), "utf-8")
    for text in built(date(2025, 6, 2)):
        assert "£" not in text


def test_pages_carry_schema_org_data_built_from_published_details(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, site_url="https://example.org")

    def blocks(page: Path) -> list[dict]:
        html = page.read_text(encoding="utf-8")
        found = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        items = [json.loads(blob) for blob in found]
        return [i for item in items for i in (item if isinstance(item, list) else [item])]

    home = blocks(out_dir / "index.html")
    assert home[0]["@type"] == "WebSite" and home[0]["url"] == "https://example.org/"

    room_dir = next(p for p in (out_dir / "rooms").iterdir() if p.is_dir())
    venue, crumbs, webpage = blocks(room_dir / "index.html")
    assert webpage["@type"] == "WebPage"
    assert venue["@type"] == "EventVenue"
    assert venue["url"] == f"https://example.org/rooms/{room_dir.name}/"
    assert "offers" not in venue and "priceRange" not in venue
    assert [i["position"] for i in crumbs["itemListElement"]] == [1, 2, 3]

    council_dir = next(p for p in (out_dir / "authorities").iterdir() if p.is_dir())
    room_list, _, faq, _ = blocks(council_dir / "index.html")
    assert faq["@type"] == "FAQPage"
    assert room_list["@type"] == "ItemList" and room_list["itemListElement"]


def test_no_schema_org_data_without_a_site_address(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    assert "application/ld+json" not in (out_dir / "index.html").read_text(encoding="utf-8")


def test_pages_have_link_previews_with_a_picture(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, site_url="https://example.org")
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert '<meta property="og:url" content="https://example.org/">' in index
    assert '<meta property="og:image" content="https://example.org/static/share-card.png">' in index
    assert '<meta name="twitter:card" content="summary_large_image">' in index
    assert (out_dir / "static" / "share-card.png").exists()
    room_dir = next(p for p in (out_dir / "rooms").iterdir() if p.is_dir())
    room_page = (room_dir / "index.html").read_text(encoding="utf-8")
    title = re.search(r"<title>(.*?)</title>", room_page)[1]  # type: ignore[index]
    assert f'<meta property="og:title" content="{title}">' in room_page
    assert "og:image" in room_page
    shortlist = (out_dir / "shortlist" / "index.html").read_text(encoding="utf-8")
    assert "og:title" not in shortlist


def test_guide_pages_list_dated_fees_from_the_data(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from datetime import date

    from londonrooms.guides import GUIDES

    out_dir = tmp_path / "site"
    # The example fee runs from 1 April 2025 to 31 March 2026.
    build_site(verified_dir, registry, out_dir, today=date(2025, 6, 1))
    index = (out_dir / "guides" / "index.html").read_text(encoding="utf-8")
    for guide in GUIDES:
        page = (out_dir / "guides" / guide.slug / "index.html").read_text(encoding="utf-8")
        assert guide.title in page and f'href="../guides/{guide.slug}/"' in index
        # Every listed fee carries its validity cell and its source link.
        assert page.count('class="num strong"') == page.count('class="cell-valid"')
    cheapest = (out_dir / "guides" / GUIDES[0].slug / "index.html").read_text(encoding="utf-8")
    assert "council page" in cheapest and "£" in cheapest
    home = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'href="./guides/"' in home and ">Guides</a>" in home  # in the header
    # The Guides page: "how civil weddings work" first and large, then every
    # guide as a card filed under a topic.
    assert index.count('<li class="guide-card') == len(GUIDES) + 1
    assert (
        '<li class="guide-card is-featured" data-topic="How it works" data-region="london">'
        in index
    )
    assert 'href="../guide/"' in index
    assert 'data-topic="Weekend weddings"' in index and "static/guides.js" in index
    assert 'data-filter="region"' not in index  # one region: no region filter


def test_guides_leave_out_fees_not_valid_on_the_day_or_without_hire() -> None:
    from datetime import date
    from decimal import Decimal

    from londonrooms.guides import qualifying_fees
    from londonrooms.models import FeeEntry

    def fee(**kw: object) -> FeeEntry:
        base = dict(
            id="f", room_id="r", amount_gbp=Decimal("100"), day_type_normalised=["saturday"]
        )
        return FeeEntry.model_construct(**{**base, **kw})

    on = date(2026, 12, 20)
    ended = fee(valid_from=date(2025, 4, 1), valid_to=date(2026, 3, 31))
    current = fee(valid_from=date(2026, 4, 1), valid_to=date(2027, 3, 31))
    hire = fee(
        valid_from=date(2026, 4, 1), includes="Registrar fee only; venue hire is not included"
    )
    unpriced = fee(amount_gbp=None)
    assert qualifying_fees([ended, current, hire, unpriced], on) == [current]
    assert qualifying_fees([current], on, "monday") == []


def test_guides_leave_out_fees_of_councils_listed_as_unconfirmed(
    verified_dir: Path, registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import date

    from londonrooms import guides

    monkeypatch.setattr(guides, "FEES_LEFT_OUT", {"example-borough": "test"})
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, today=date(2025, 6, 1))
    page = (out_dir / "guides" / guides.GUIDES[0].slug / "index.html").read_text(encoding="utf-8")
    assert "council page" not in page


def test_room_page_says_when_its_fees_were_checked(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room, fee: FeeEntry
) -> None:
    from datetime import date

    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    # Approved on 7 November 2026: that is when the fee was checked.
    assert "Fees checked against the council&#39;s page on 7 November 2026." in page

    # A later monthly check that found the fee unchanged moves the date on.
    build_site(verified_dir, registry, out_dir, checked={fee.id: date(2027, 1, 1)})
    page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert "on 1 January 2027." in page


def test_fees_checked_on_is_the_earliest_and_unknown_when_any_is_unknown(
    fee: FeeEntry,
) -> None:
    from datetime import date

    from londonrooms.models import RecordMeta, RecordStatus
    from londonrooms.site import fees_checked_line, fees_checked_on

    def approved(fee_id: str, day: int) -> FeeEntry:
        meta = RecordMeta(
            status=RecordStatus.VERIFIED,
            verified_by="Project owner",
            verified_at=datetime(2026, 12, day, tzinfo=UTC),
        )
        return fee.model_copy(update={"id": fee_id, "meta": meta})

    a, b = approved("a", 10), approved("b", 20)
    assert fees_checked_on([a, b], {}) == date(2026, 12, 10)
    assert fees_checked_on([a, b], {"a": date(2027, 1, 1)}) == date(2026, 12, 20)
    assert fees_checked_on([a, fee.model_copy(update={"id": "c"})], {}) is None
    assert fees_checked_line([], {}) is None
    two_pages = b.model_copy(update={"source_url": "https://www.example.gov.uk/other"})
    assert "council's pages" in (fees_checked_line([a, two_pages], {}) or "")


def test_analytics_only_when_a_token_is_set_and_the_privacy_page_says_so(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    plain = tmp_path / "plain"
    build_site(verified_dir, registry, plain)
    assert "cloudflareinsights" not in (plain / "index.html").read_text(encoding="utf-8")
    assert "cloudflareinsights" not in (plain / "_headers").read_text(encoding="utf-8")
    privacy = (plain / "privacy" / "index.html").read_text(encoding="utf-8")
    assert "keeps no visit logs" in privacy
    assert "Web Analytics" not in privacy

    counted = tmp_path / "counted"
    build_site(verified_dir, registry, counted, analytics_token="abc123")
    for page in ("index.html", f"rooms/{room.id}/index.html", "privacy/index.html"):
        html = (counted / page).read_text(encoding="utf-8")
        assert 'src="https://static.cloudflareinsights.com/beacon.min.js"' in html
        assert 'data-cf-beacon=\'{"token": "abc123"}\'' in html
    headers = (counted / "_headers").read_text(encoding="utf-8")
    csp = next(line for line in headers.splitlines() if "Content-Security-Policy" in line)
    assert "script-src 'self' https://static.cloudflareinsights.com" in csp
    assert "https://cloudflareinsights.com" in csp.split("connect-src")[1].split(";")[0]
    privacy = (counted / "privacy" / "index.html").read_text(encoding="utf-8")
    assert "Cloudflare Web Analytics" in privacy
    assert "sets no cookies" in privacy
    assert "keeps no visit logs" not in privacy


def test_robots_welcomes_ai_crawlers_and_keeps_training_out_of_the_photos() -> None:
    from urllib.robotparser import RobotFileParser

    from londonrooms.site import AI_SEARCH_CRAWLERS, AI_TRAINING_CRAWLERS, robots_lines

    parser = RobotFileParser()
    parser.parse(robots_lines())
    base = "https://weddingroomfinder.co.uk"
    for agent in ("Googlebot", "Bingbot", *AI_SEARCH_CRAWLERS):
        assert parser.can_fetch(agent, f"{base}/rooms/x/"), agent
        assert parser.can_fetch(agent, f"{base}/photos/x.jpg"), agent
    for agent in AI_TRAINING_CRAWLERS:
        assert parser.can_fetch(agent, f"{base}/rooms/x/"), agent
        assert parser.can_fetch(agent, f"{base}/guides/"), agent
        assert not parser.can_fetch(agent, f"{base}/photos/x.jpg"), agent
        assert not parser.can_fetch(agent, f"{base}/photos/share/x.jpg"), agent


def test_guides_and_council_pages_open_with_an_answer_from_the_data(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from datetime import date

    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, today=date(2025, 6, 1))

    def answer(path: str) -> str:
        page = (out_dir / path / "index.html").read_text(encoding="utf-8")
        found = re.search(r'<p class="answer">([^<]*)</p>', page)
        assert found, path
        return found.group(1).replace("&#34;", '"').replace("&#39;", "'")

    cheapest = answer("guides/cheapest-register-office-wedding-london")
    assert cheapest.startswith("The lowest register office ceremony fee in London is £180")
    assert "The Oak Room (Example)" in cheapest
    assert "Monday to Thursday" in cheapest
    assert "valid 1 April 2025 to 31 March 2026" in cheapest

    assert "stated capacity of 60" in answer("guides/register-office-wedding-larger-groups-london")
    # The example council is in no part of London, so the area guide says nothing.
    by_area = out_dir / "guides/cheapest-register-office-wedding-by-area-london/index.html"
    assert 'class="answer"' not in by_area.read_text(encoding="utf-8")

    council = answer(f"authorities/{AUTHORITY_ID}")
    assert council.startswith(
        "WeddingRoomFinder lists one register office (or “registry office”) ceremony room "
        "for Example."
    )
    assert "Its ceremony fee is £180 for The Oak Room" in council
    assert "The room has a stated capacity of 60." in council

    # The example room publishes no Saturday or Sunday fee: no answer is invented.
    for guide in ("saturday", "sunday"):
        page = (out_dir / f"guides/{guide}-register-office-wedding-london/index.html").read_text(
            encoding="utf-8"
        )
        assert 'class="answer"' not in page


def test_no_fee_sentence_when_no_fee_is_valid(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from datetime import date

    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, today=date(2027, 6, 1))  # the fee has ended
    page = (out_dir / "authorities" / AUTHORITY_ID / "index.html").read_text(encoding="utf-8")
    assert "lists one register office (or “registry office”) ceremony room for Example." in page
    assert "Its ceremony fee" not in page


def test_area_answer_names_each_part_of_london() -> None:
    from datetime import date
    from decimal import Decimal

    from londonrooms.answers import area_answer
    from londonrooms.guides import GuideRow
    from londonrooms.models import FeeEntry, Room

    room = Room.model_construct(id="r", room_name="Oak Room", capacity_total=None)
    fee = FeeEntry.model_construct(id="f", amount_gbp=Decimal("62"), valid_from=date(2026, 4, 1))
    row = GuideRow(room, "islington", "London Borough of Islington", fee, [fee])
    assert area_answer([("Central", [row]), ("North", [])]) == (
        "The lowest register office ceremony fee in each part of London: "
        "Central London £62 (Oak Room, Islington)."
    )
    assert area_answer([("North", [])]) is None


def test_council_page_answers_only_the_questions_its_data_answers(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from datetime import date

    out_dir = tmp_path / "site"
    build_site(
        verified_dir, registry, out_dir, today=date(2025, 6, 1), site_url="https://example.org"
    )
    page = (out_dir / "authorities" / AUTHORITY_ID / "index.html").read_text(encoding="utf-8")
    visible = re.findall(r"<h3>([^<]*)</h3>\s*<p>([^<]*)</p>", page)
    questions = [html_unescape(q) for q, _ in visible]
    answers = {html_unescape(q): html_unescape(a) for q, a in visible}

    assert questions == [
        "How much does a register office wedding cost in Example?",
        "How many guests can come to a register office wedding in Example?",
        "Is there a deposit to book a ceremony in Example?",
        "Which Example ceremony rooms have step-free access?",
    ]
    cost = answers["How much does a register office wedding cost in Example?"]
    assert cost.startswith("The ceremony fee is £180 for The Oak Room, for “Monday to Thursday”")
    assert "valid 1 April 2025 to 31 March 2026" in cost
    assert answers["Is there a deposit to book a ceremony in Example?"] == (
        "The council's booking terms give a deposit of £50."
    )
    assert answers["Which Example ceremony rooms have step-free access?"] == (
        "The council says The Oak Room has step-free access."
    )
    # No Saturday or Sunday fee is published, so neither question is asked.
    assert "Saturday" not in " ".join(questions) and "Sunday" not in " ".join(questions)

    # The same questions, word for word, as schema.org FAQPage data.
    found = re.search(r'<script type="application/ld\+json">(\{[^<]*"FAQPage"[^<]*)</script>', page)
    assert found
    faq = json.loads(found.group(1))
    assert [q["name"] for q in faq["mainEntity"]] == questions
    assert [q["acceptedAnswer"]["text"] for q in faq["mainEntity"]] == [
        answers[q] for q in questions
    ]


def test_page_dates_come_from_approvals_and_checks_never_the_build(fee: FeeEntry) -> None:
    from datetime import date

    from londonrooms.models import RecordMeta, RecordStatus
    from londonrooms.site import PageDates, page_dates

    def approved(fee_id: str, day: int) -> FeeEntry:
        meta = RecordMeta(
            status=RecordStatus.VERIFIED,
            verified_by="Project owner",
            verified_at=datetime(2026, 12, day, tzinfo=UTC),
        )
        return fee.model_copy(update={"id": fee_id, "meta": meta})

    a, b = approved("a", 10), approved("b", 20)
    assert page_dates([a, b], {}) == PageDates(date(2026, 12, 20), date(2026, 12, 20))
    assert page_dates([a, b], {"a": date(2027, 1, 1)}) == PageDates(
        date(2026, 12, 20), date(2027, 1, 1)
    )
    assert page_dates([], {}) is None


def test_data_pages_tell_machines_when_their_facts_changed(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from datetime import date

    out_dir = tmp_path / "site"
    data = load_site_data(verified_dir, registry)
    room_page = data.authorities[0].rooms[0]
    newest = max(r.meta.verified_at for r in room_page.records).date()
    fee_id = room_page.fees[0].id
    build_site(
        verified_dir,
        registry,
        out_dir,
        site_url="https://example.org",
        checked={fee_id: date(2030, 1, 1)},
    )

    def webpage(path: str) -> dict[str, object] | None:
        html = (out_dir / path).read_text(encoding="utf-8")
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html):
            found = json.loads(block)
            if isinstance(found, dict) and found.get("@type") == "WebPage":
                return found
        return None

    room = webpage(f"rooms/{room_page.room.id}/index.html")
    assert room is not None
    assert room["dateModified"] == newest.isoformat()
    assert room["lastReviewed"] == "2030-01-01"
    assert room["url"] == f"https://example.org/rooms/{room_page.room.id}/"
    assert webpage(f"authorities/{AUTHORITY_ID}/index.html") is not None
    assert webpage("index.html") is not None
    assert webpage("about/index.html") is None, "fixed text has no data dates"
    assert (
        "lastReviewed"
        not in (out_dir / "rooms" / room_page.room.id / "index.html")
        .read_text(encoding="utf-8")
        .split("<body")[1]
    ), "no date is shown on the page"

    sitemap = (out_dir / "sitemap.xml").read_text(encoding="utf-8")
    assert (
        f"<loc>https://example.org/rooms/{room_page.room.id}/</loc>"
        f"<lastmod>{newest.isoformat()}</lastmod>"
    ) in sitemap
    assert "<loc>https://example.org/about/</loc></url>" in sitemap


def test_llms_txt_summarises_the_site_and_links_every_council(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, site_url="https://example.org/")
    text = (out_dir / "llms.txt").read_text(encoding="utf-8")
    assert text.startswith("# WeddingRoomFinder\n\n> ")
    assert f"(https://example.org/authorities/{AUTHORITY_ID}/)" in text
    assert "(https://example.org/guides/cheapest-register-office-wedding-london/)" in text
    assert "always give a fee with its dates" in text
    assert "charset=utf-8" in (out_dir / "_headers").read_text(encoding="utf-8")

    plain = tmp_path / "plain"
    build_site(verified_dir, registry, plain)
    assert not (plain / "llms.txt").exists()


def test_the_data_is_not_offered_for_download(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    # Files an earlier build wrote are removed; anything else in the folder stays.
    old = out_dir / "data"
    old.mkdir(parents=True)
    for name in ("rooms.csv", "fees.csv", "weddingroomfinder.json", "index.html"):
        (old / name).write_text("old", encoding="utf-8")
    build_site(verified_dir, registry, out_dir, site_url="https://example.org/")
    assert not old.exists()
    home = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "Download the data" not in home and "/data/" not in home
    assert "/data/" not in (out_dir / "llms.txt").read_text(encoding="utf-8")
    assert "text/csv" not in (out_dir / "_headers").read_text(encoding="utf-8")
    assert "/data/" not in (out_dir / "sitemap.xml").read_text(encoding="utf-8")

    (out_dir / "data").mkdir()
    (out_dir / "data" / "keep.txt").write_text("mine", encoding="utf-8")
    build_site(verified_dir, registry, out_dir, site_url="https://example.org/")
    assert (out_dir / "data" / "keep.txt").exists()


def test_pages_tell_the_scripts_their_region(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)

    for page in out_dir.rglob("*.html"):
        assert (
            '<html lang="en" data-region="London" data-holidays="england-wales">'
            in page.read_text(encoding="utf-8")
        ), page
    map_page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    assert 'data-centre="51.5072,-0.1276,10"' in map_page
    dates = (out_dir / "static" / "dates.js").read_text(encoding="utf-8")
    assert "part of London" not in dates
    assert 'getAttribute("data-region")' in dates


def test_another_regions_councils_stay_off_the_london_site(
    verified_dir: Path, authority: Authority, tmp_path: Path
) -> None:
    birmingham = Authority.model_validate(
        {"id": "birmingham", "name": "Birmingham City Council", "region": "midlands"}
    )
    # A verified file for Birmingham, too: it must be skipped, not rejected.
    source = next(verified_dir.glob("*.json"))
    (verified_dir / "birmingham.json").write_text(
        source.read_text(encoding="utf-8").replace(AUTHORITY_ID, "birmingham"), encoding="utf-8"
    )
    out_dir = tmp_path / "site"
    build_site(verified_dir, Registry([authority, birmingham]), out_dir)

    for page in out_dir.rglob("*.html"):
        assert "Birmingham" not in page.read_text(encoding="utf-8"), page
    assert not (out_dir / "authorities" / "birmingham").exists()


def _with_birmingham(verified_dir: Path, authority: Authority) -> Registry:
    birmingham = Authority.model_validate(
        {"id": "birmingham", "name": "Birmingham City Council", "region": "midlands"}
    )
    source = verified_dir / f"{AUTHORITY_ID}.json"
    (verified_dir / "birmingham.json").write_text(
        source.read_text(encoding="utf-8").replace(AUTHORITY_ID, "birmingham"), encoding="utf-8"
    )
    return Registry([authority, birmingham])


def test_an_extra_region_gets_its_own_home_map_and_guides(
    verified_dir: Path, authority: Authority, tmp_path: Path
) -> None:
    import re

    from londonrooms.regions import MIDLANDS

    out_dir = tmp_path / "site"
    build_site(
        verified_dir,
        _with_birmingham(verified_dir, authority),
        out_dir,
        site_url="https://example.org",
        extra_regions=(MIDLANDS,),
    )

    home = (out_dir / "midlands" / "index.html").read_text(encoding="utf-8")
    assert '<html lang="en" data-region="the Midlands" data-holidays="england-wales">' in home
    assert "UK register office rooms, compared" in home  # one tagline for every region
    assert 'href="https://example.org/midlands/"' in home  # canonical
    assert (out_dir / "midlands" / "map" / "index.html").exists()
    assert (out_dir / "midlands" / "guides" / "index.html").exists()
    # Council and room pages sit beside London's, and name their own region.
    council = (out_dir / "authorities" / "birmingham" / "index.html").read_text(encoding="utf-8")
    assert "London" not in council
    assert 'href="../../midlands/map/"' in council
    # London's home page is unchanged by the extra region.
    london = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "Birmingham" not in london
    # Every local link on every page leads to a file that was written.
    for page in out_dir.rglob("*.html"):
        for link in re.findall(r'(?:href|src)="([^"#?]*)', page.read_text(encoding="utf-8")):
            if link and not link.startswith(("http", "mailto:", "tel:", "data:", "/")):
                assert (page.parent / link).resolve().exists(), (page, link)
    sitemap = (out_dir / "sitemap.xml").read_text(encoding="utf-8")
    assert "https://example.org/midlands/map/" in sitemap
    assert "https://example.org/authorities/birmingham/" in sitemap


def test_a_region_left_out_of_the_build_is_taken_off_the_site(
    verified_dir: Path, authority: Authority, tmp_path: Path
) -> None:
    from londonrooms.regions import MIDLANDS

    registry = _with_birmingham(verified_dir, authority)
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir, extra_regions=(MIDLANDS,))
    assert (out_dir / "midlands").is_dir()

    build_site(verified_dir, registry, out_dir)
    assert not (out_dir / "midlands").exists()
    assert not (out_dir / "authorities" / "birmingham").exists()


def test_the_room_page_shows_its_approved_note_above_the_fees(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    out_dir = tmp_path / "site"
    from londonrooms.fee_notes import FeeNote

    note = FeeNote(
        room_id="example-borough-oak-room",
        note="We assume this fee applies every day.",
        approved_by="Project owner",
        approved_at=datetime(2026, 12, 23).date(),
    )
    build_site(verified_dir, registry, out_dir, fee_notes=[note])

    page = (out_dir / "rooms" / "example-borough-oak-room" / "index.html").read_text("utf-8")
    assert "How we read these fees.</strong> We assume this fee applies every day." in page
    assert page.index("fee-reading") < page.index('class="data fees"')


def test_the_region_map_shows_once_the_site_has_two_regions(
    verified_dir: Path, authority: Authority, tmp_path: Path
) -> None:
    from londonrooms.regions import MIDLANDS

    registry = _with_birmingham(verified_dir, authority)
    alone = tmp_path / "alone"
    build_site(verified_dir, registry, alone)
    assert "region-picker" not in (alone / "index.html").read_text("utf-8")
    assert "Region map" not in (alone / "about" / "index.html").read_text("utf-8")

    both = tmp_path / "both"
    build_site(verified_dir, registry, both, extra_regions=(MIDLANDS,))
    london = (both / "index.html").read_text("utf-8")
    west = (both / "midlands" / "index.html").read_text("utf-8")
    # Each home page highlights itself and links to the other.
    assert 'aria-label="Midlands" ' not in london
    assert '<a href="./midlands/" aria-label="The Midlands">' in london
    assert '<a href="../" aria-label="London">' in west
    assert west.count('aria-current="page"><title>') == 1
    assert "You're looking at <strong>Midlands</strong>" in west
    # "Go to:" stays hidden until the pointer is on another region of the map.
    assert '<span class="region-go-line" aria-live="polite" hidden>Go to: ' in west
    assert "coming soon." not in west.lower().replace("(coming soon)", "")
    assert 'data-name="Scotland (coming soon)"' in west
    assert "static/region-map.js" in west
    # The map pages carry the same picker, switching to the other region's map.
    london_map = (both / "map" / "index.html").read_text("utf-8")
    west_map = (both / "midlands" / "map" / "index.html").read_text("utf-8")
    assert '<a href="../midlands/map/" aria-label="The Midlands">' in london_map
    assert '<a href="../../map/" aria-label="London">' in west_map
    assert "static/region-map.js" in west_map
    assert "region-picker" not in (alone / "map" / "index.html").read_text("utf-8")
    # A small region (London) gets a ring so it stands out; the Midlands is big enough.
    assert 'class="uk-ring"' in london
    assert 'class="uk-ring"' not in west
    # Regions not built yet are on the map, marked as coming soon.
    assert "Scotland: coming soon" in west
    assert "Northern Ireland: coming soon" in west
    assert "Contains OS data © Crown copyright" in (both / "about" / "index.html").read_text(
        "utf-8"
    )


def test_shared_pages_and_llms_txt_speak_for_every_region(
    verified_dir: Path, authority: Authority, tmp_path: Path
) -> None:
    from londonrooms.regions import MIDLANDS

    registry = _with_birmingham(verified_dir, authority)
    alone, both = tmp_path / "alone", tmp_path / "both"
    build_site(verified_dir, registry, alone, site_url="https://example.org/")
    build_site(
        verified_dir, registry, both, site_url="https://example.org/", extra_regions=(MIDLANDS,)
    )

    def read(folder: Path, page: str) -> str:
        return (folder / page).read_text("utf-8")

    # A page every region shares speaks of the UK; a region's own page of itself.
    assert "published by London councils" in read(alone, "about/index.html")
    assert "published by UK councils" in read(both, "about/index.html")
    assert "comparing UK register office" in read(both, "about/index.html")
    assert "published by London councils" in read(both, "index.html")
    assert "published by Midlands councils" in read(both, "midlands/index.html")

    assert "## Regions" not in read(alone, "llms.txt")
    summary = read(both, "llms.txt")
    assert "the ceremony rooms of the UK's register offices" in summary
    assert "- [Midlands](https://example.org/midlands/): " in summary
    assert "(https://example.org/authorities/birmingham/)" in summary


def test_guides_leave_out_charges_on_top_of_the_ceremony_fee() -> None:
    from datetime import date
    from decimal import Decimal

    from londonrooms.fee_view import is_surcharge
    from londonrooms.guides import qualifying_fees
    from londonrooms.models import FeeEntry

    def fee(**kw: object) -> FeeEntry:
        base = dict(id="f", room_id="r", amount_gbp=Decimal("256.50"), valid_from=None)
        return FeeEntry.model_construct(**{**base, **kw})

    ceremony = fee(day_type="Monday to Thursday", includes="one certificate")
    # Barking and Dagenham's Woodlands House, word for word.
    extra = fee(
        amount_gbp=Decimal("96"),
        day_type="St Valentine's Day, Christmas Eve, New Year's Eve, public holidays",
        includes="additional charge on top of the standard ceremony fee for this suite",
    )
    assert is_surcharge(extra)
    assert not is_surcharge(ceremony)
    assert is_surcharge(fee(includes="Bank holiday surcharge"))
    assert qualifying_fees([ceremony, extra], date(2026, 12, 20)) == [ceremony]


def test_a_room_offered_at_several_offices_is_pinned_at_each(
    tmp_path: Path,
    registry: Registry,
    room: Room,
    fee: FeeEntry,
    booking_terms: BookingTerms,
    notice_guidance: NoticeGuidance,
) -> None:
    from londonrooms.locations import GeocodeCache, GeoPoint, LocationEntry

    # No postcode on the record: the room's offices come from the location file.
    bare = room.model_copy(update={"postcode": None, "address": None})
    verified = tmp_path / "verified"
    extracted = tmp_path / "extracted"
    extracted.mkdir()
    payload = {
        "authority_id": AUTHORITY_ID,
        "extracted_at": datetime(2026, 11, 1, tzinfo=UTC).isoformat(),
        "model": "claude-test",
        "usage": {"input_tokens": 1, "output_tokens": 1},
        "pages_extracted": 1,
        "snapshots": [],
        "failed_pages": [],
        "rooms": [bare.model_dump(mode="json")],
        "fees": [fee.model_dump(mode="json")],
        "booking_terms": [booking_terms.model_dump(mode="json")],
        "notice_guidance": [notice_guidance.model_dump(mode="json")],
        "warnings": [],
    }
    (extracted / f"{AUTHORITY_ID}.json").write_text(json.dumps(payload), encoding="utf-8")
    approve_all_pending(
        extracted,
        verified,
        AUTHORITY_ID,
        reviewer="Jane Doe",
        now=datetime(2026, 11, 7, tzinfo=UTC),
    )

    def office(name: str, postcode: str) -> LocationEntry:
        return LocationEntry.model_validate(
            {
                "id": f"{AUTHORITY_ID}-{name.lower()}",
                "authority_id": AUTHORITY_ID,
                "building": f"{name} Register Office",
                "rooms": [bare.id],
                "postcode": postcode,
                "source_url": f"https://example.gov.uk/{name.lower()}",
                "approved_by": "Jane Doe",
                "approved_at": "2026-12-24",
            }
        )

    locations = [office("Northtown", "EX1 1AA"), office("Southtown", "EX9 9ZZ")]
    cache = GeocodeCache(points={"EX1 1AA": GeoPoint(51.5, -0.1), "EX9 9ZZ": GeoPoint(50.5, -3.5)})
    out_dir = tmp_path / "site"
    result = build_site(verified, registry, out_dir, locations=locations, geocode=cache)

    assert (result.pinned_rooms, result.map_sites) == (1, 2)
    page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    payload_text = page.split('<script id="map-data" type="application/json">')[1]
    sites = json.loads(payload_text.split("</script>")[0])
    assert [site["rooms"][0]["room_id"] for site in sites] == [bare.id, bare.id]
    assert sites[0]["rooms"][0]["other_postcodes"] == ["EX9 9ZZ"]

    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert 'data-other-points="50.5,-3.5"' in index
    room_page = (out_dir / "rooms" / bare.id / "index.html").read_text(encoding="utf-8")
    assert "Northtown Register Office, EX1 1AA" in room_page
    assert "Southtown Register Office, EX9 9ZZ" in room_page
    assert "https://example.gov.uk/southtown" in room_page


def test_scotland_gets_its_own_guide_holidays_and_venue_wording(
    verified_dir: Path, authority: Authority, tmp_path: Path
) -> None:
    from londonrooms.regions import SCOTLAND

    glasgow = Authority.model_validate(
        {"id": "glasgow", "name": "Glasgow City Council", "region": "scotland"}
    )
    source = verified_dir / f"{AUTHORITY_ID}.json"
    (verified_dir / "glasgow.json").write_text(
        source.read_text(encoding="utf-8").replace(AUTHORITY_ID, "glasgow"), encoding="utf-8"
    )
    out_dir = tmp_path / "site"
    build_site(verified_dir, Registry([authority, glasgow]), out_dir, extra_regions=(SCOTLAND,))

    guide = (out_dir / "scotland" / "guide" / "index.html").read_text(encoding="utf-8")
    assert 'data-holidays="scotland"' in guide
    assert "How civil weddings work in Scotland" in guide
    assert "at least 29 days" in guide and "nrscotland.gov.uk" in guide
    assert "The fees on this site leave out that £100" in guide
    assert "GOV.UK: giving notice" not in guide  # England and Wales guidance only
    # London keeps its own guide and calendar.
    london_guide = (out_dir / "guide" / "index.html").read_text(encoding="utf-8")
    assert 'data-holidays="england-wales"' in london_guide
    assert "GOV.UK: giving notice" in london_guide


def test_northern_ireland_gets_its_own_guide_holidays_and_notice_wording(
    verified_dir: Path, authority: Authority, tmp_path: Path
) -> None:
    from londonrooms.regions import NORTHERN_IRELAND

    belfast = Authority.model_validate(
        {"id": "belfast", "name": "Belfast City Council", "region": "northern-ireland"}
    )
    source = verified_dir / f"{AUTHORITY_ID}.json"
    (verified_dir / "belfast.json").write_text(
        source.read_text(encoding="utf-8").replace(AUTHORITY_ID, "belfast"), encoding="utf-8"
    )
    out_dir = tmp_path / "site"
    build_site(
        verified_dir, Registry([authority, belfast]), out_dir, extra_regions=(NORTHERN_IRELAND,)
    )

    guide = (out_dir / "northern-ireland" / "guide" / "index.html").read_text(encoding="utf-8")
    assert 'data-holidays="northern-ireland"' in guide
    assert "How civil weddings work in Northern Ireland" in guide
    assert "at least 28 days" in guide and "nidirect.gov.uk" in guide
    assert "The fees on this site leave out the £44 for your notices" in guide
    assert "GOV.UK: giving notice" not in guide and "NRS" not in guide
    council = (out_dir / "authorities" / "belfast" / "index.html").read_text(encoding="utf-8")
    assert "nidirect: giving notice" in council


def test_room_details_show_the_cheapest_price_below_the_capacity(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    details = page.split('<h2 class="card-title">Room details</h2>', 1)[1].split("</table>", 1)[0]
    price = '<tr><th scope="row">Price</th><td>'
    assert price in details
    assert details.index('<th scope="row">Capacity</th>') < details.index(price)
    assert "£180" in details.split(price, 1)[1].split("</td>", 1)[0]
    assert '<a class="source-mini" href="#fees">all fees</a>' in details
    assert '<section class="section" id="fees">' in page


def test_a_fee_that_names_no_day_still_gives_the_room_a_price(fee: FeeEntry) -> None:
    from datetime import date
    from decimal import Decimal

    from londonrooms.fee_view import dayless_price

    any_day = fee.model_copy(
        update={"day_type": "Statutory ceremony", "day_type_normalised": None, "valid_to": None}
    )
    on = date(2027, 1, 1)
    price = dayless_price([any_day], on)
    assert price is not None and price.amount == Decimal("180") and not price.several
    # A dearer second fee makes it "from"; a surcharge and a fee with days don't count.
    dearer = any_day.model_copy(update={"amount_gbp": Decimal("250")})
    surcharge = any_day.model_copy(
        update={"amount_gbp": Decimal("20"), "includes": "an additional charge on top of"}
    )
    price = dayless_price([any_day, dearer, surcharge, fee], on)
    assert price is not None and price.amount == Decimal("180") and price.several
    assert dayless_price([fee], on) is None


def test_room_details_price_falls_back_to_a_fee_with_no_day(
    verified_dir: Path, registry: Registry, tmp_path: Path, room: Room
) -> None:
    (path,) = verified_dir.glob("*.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    for item in data["fees"]:
        item["day_type"], item["day_type_normalised"] = "Any day", None
    path.write_text(json.dumps(data), encoding="utf-8")
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)
    page = (out_dir / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert '<tr><th scope="row">Price</th><td>' in page


def test_a_room_without_a_photo_shows_the_illustrated_placeholder(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from londonrooms.review import load_verified

    records = load_verified(verified_dir, AUTHORITY_ID)
    bare = records.rooms[0].model_copy(update={"image_url": None})
    records.rooms = [bare]
    write_verified(verified_dir, records)
    out_dir = tmp_path / "site"
    build_site(verified_dir, registry, out_dir)

    page = (out_dir / "rooms" / bare.id / "index.html").read_text(encoding="utf-8")
    frame = page.split('<figure class="room-photo-frame is-placeholder">', 1)[1].split(
        "</figure>", 1
    )[0]
    assert 'src="../../static/placeholder-room.jpg"' in frame
    assert 'alt="Illustration of a ceremony room"' in frame
    assert "Illustration: no photo of this room yet" in frame
    assert "no-photo" not in page

    index = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "static/placeholder-room-thumb.jpg" in index
    council = next((out_dir / "authorities").glob("*/index.html")).read_text(encoding="utf-8")
    assert "static/placeholder-room-thumb.jpg" in council
    assert 'class="room-card-placeholder"' not in council
    for name in ("placeholder-room.jpg", "placeholder-room-thumb.jpg"):
        assert (out_dir / "static" / name).stat().st_size > 0


def test_room_data_for_scripts_falls_back_to_the_placeholder(
    verified_dir: Path, registry: Registry, tmp_path: Path
) -> None:
    from londonrooms.locations import GeocodeCache, GeoPoint
    from londonrooms.review import load_verified

    records = load_verified(verified_dir, AUTHORITY_ID)
    records.rooms = [records.rooms[0].model_copy(update={"image_url": None})]
    write_verified(verified_dir, records)
    out_dir = tmp_path / "site"
    cache = GeocodeCache(points={"EX1 1AA": GeoPoint(51.5, -0.1)})
    build_site(verified_dir, registry, out_dir, geocode=cache)

    page = (out_dir / "map" / "index.html").read_text(encoding="utf-8")
    payload = page.split('<script id="map-data" type="application/json">')[1].split("</script>")[0]
    card = json.loads(payload)[0]["rooms"][0]
    assert card["image_url"] == "../static/placeholder-room-thumb.jpg"
    assert card["placeholder_url"] == "../static/placeholder-room-thumb.jpg"
