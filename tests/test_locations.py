"""Tests for map locations: postcodes, the reviewed location file, geocoding."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from londonrooms.config import Settings
from londonrooms.fetching import PoliteClient
from londonrooms.locations import (
    GeocodeCache,
    GeoPoint,
    LocationEntry,
    LocationError,
    approve_location,
    approve_locations,
    approved_entries_by_room,
    approved_sites_by_room,
    geocode_postcodes,
    load_locations,
    normalise_postcode,
    pending_location_ids,
    room_postcode,
    sync_locations,
    write_locations,
)
from londonrooms.models import Room


@pytest.fixture
def settings() -> Settings:
    return Settings(
        user_agent="LondonCeremonyRoomCompare/0.1 (+https://example.org/contact)",
        request_delay_seconds=2.0,
        request_timeout_seconds=5.0,
    )


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("londonrooms.fetching.time.sleep", lambda _: None)


def _entry(**overrides: object) -> LocationEntry:
    data: dict[str, object] = {
        "id": "example-borough-town-hall",
        "authority_id": "example-borough",
        "building": "Example Town Hall",
        "rooms": ["example-borough-no-postcode"],
        "postcode": "EX2 2BB",
    }
    data.update(overrides)
    return LocationEntry.model_validate(data)


def _approved(**overrides: object) -> LocationEntry:
    return _entry(
        source_url="https://example.gov.uk/register-office",
        approved_by="Jane Doe",
        approved_at="2026-12-01",
        **overrides,
    )


def _room_without_postcode(room: Room) -> Room:
    return room.model_copy(
        update={"id": "example-borough-no-postcode", "postcode": None, "address": None}
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Rainham Road North, Dagenham, RM10 7ER", "RM10 7ER"),
        ("se13 6lq", "SE13 6LQ"),
        ("W1K2PB", "W1K 2PB"),
        ("38A Meadvale Road, London W5", None),  # partial postcode: no pin
        ("", None),
    ],
)
def test_normalise_postcode(text: str, expected: str | None) -> None:
    assert normalise_postcode(text) == expected


def test_an_entry_is_only_approved_with_reviewer_date_source_and_postcode() -> None:
    assert _approved().approved
    assert not _entry().approved  # a candidate only
    assert not _approved(postcode=None).approved
    assert not _approved(postcode="London W5").approved
    assert not _entry(approved_by="Jane Doe", approved_at="2026-12-01").approved  # no source


def test_room_record_postcode_wins_over_the_location_file(room: Room) -> None:
    located = room_postcode(room, {room.id: _approved(rooms=[room.id])})
    assert located is not None
    assert located.postcode == "EX1 1AA"
    assert located.basis == "room_record"


def test_unapproved_location_entries_are_never_used(room: Room) -> None:
    bare = _room_without_postcode(room)
    assert room_postcode(bare, approved_entries_by_room([_entry()])) is None

    located = room_postcode(bare, approved_entries_by_room([_approved()]))
    assert located is not None
    assert located.postcode == "EX2 2BB"
    assert located.basis == "location_file"
    assert located.source_url == "https://example.gov.uk/register-office"


def test_sync_adds_one_unapproved_entry_per_building_and_keeps_existing(room: Room) -> None:
    first = _room_without_postcode(room)
    second = first.model_copy(update={"id": "example-borough-second", "room_name": "Second"})
    elsewhere = first.model_copy(
        update={"id": "example-borough-third", "building_name": "Other House"}
    )
    reviewed = _approved(id="example-borough-other-house", rooms=["something-else"])

    entries = sync_locations([reviewed], [room, first, second, elsewhere])

    assert entries[0] == reviewed  # untouched
    assert len(entries) == 2
    added = entries[1]
    assert added.id == "example-borough-example-town-hall"
    assert added.rooms == [first.id, second.id]
    assert added.postcode is None and not added.approved


def test_location_file_round_trip_and_approval(tmp_path: Path) -> None:
    path = tmp_path / "locations.yaml"
    write_locations(path, [_entry()])
    assert load_locations(path) == [_entry()]

    with pytest.raises(LocationError, match="source_url"):
        approve_location(path, "example-borough-town-hall", by="Jane Doe", source_url=None)

    approved = approve_location(
        path,
        "example-borough-town-hall",
        by="Jane Doe",
        source_url="https://example.gov.uk/register-office",
        today=date(2026, 12, 18),
    )
    assert approved.approved
    assert load_locations(path)[0].approved_at == date(2026, 12, 18)

    with pytest.raises(LocationError, match="no location"):
        approve_location(path, "missing", by="Jane Doe", source_url=None)


def test_several_locations_are_approved_in_one_write(tmp_path: Path) -> None:
    path = tmp_path / "locations.yaml"
    source = "https://example.gov.uk/register-office"
    write_locations(
        path,
        [
            _entry(source_url=source),
            _entry(id="example-borough-annexe", source_url=source),
            _entry(id="example-borough-no-source"),
            _entry(id="example-borough-no-postcode", postcode=None, source_url=source),
        ],
    )
    ready = pending_location_ids(load_locations(path))
    assert ready == ["example-borough-town-hall", "example-borough-annexe"]

    approved = approve_locations(path, ready, by="Jane Doe", today=date(2026, 12, 24))
    assert [entry.id for entry in approved] == ready
    assert [entry.approved for entry in load_locations(path)] == [True, True, False, False]
    assert pending_location_ids(load_locations(path)) == []


def test_approving_several_locations_is_all_or_nothing(tmp_path: Path) -> None:
    path = tmp_path / "locations.yaml"
    write_locations(
        path,
        [_entry(source_url="https://example.gov.uk/a"), _entry(id="example-borough-no-source")],
    )
    with pytest.raises(LocationError, match="source_url"):
        approve_locations(
            path, ["example-borough-town-hall", "example-borough-no-source"], by="Jane Doe"
        )
    assert not any(entry.approved for entry in load_locations(path))

    with pytest.raises(LocationError, match="single entry"):
        approve_locations(
            path,
            ["example-borough-town-hall", "example-borough-no-source"],
            by="Jane Doe",
            source_url="https://example.gov.uk/b",
        )


def test_missing_location_file_means_no_entries(tmp_path: Path) -> None:
    assert load_locations(tmp_path / "absent.yaml") == []


def test_duplicate_location_ids_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "locations.yaml"
    write_locations(path, [_entry(), _entry()])
    with pytest.raises(LocationError, match="duplicate"):
        load_locations(path)


def _postcodes_io(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/robots.txt":
        return httpx.Response(404, request=request)
    if request.url.path == "/postcodes/EX11AA":
        body = {"status": 200, "result": {"latitude": 51.5, "longitude": -0.1}}
        return httpx.Response(200, json=body, request=request)
    if request.url.path == "/terminated_postcodes/DN358LN":
        body = {"status": 200, "result": {"latitude": 53.558, "longitude": -0.027}}
        return httpx.Response(200, json=body, request=request)
    return httpx.Response(404, json={"status": 404, "error": "Invalid postcode"}, request=request)


def test_geocode_fills_and_reuses_the_cache(settings: Settings, tmp_path: Path) -> None:
    cache = GeocodeCache()
    now = datetime(2026, 12, 18, tzinfo=UTC)
    with PoliteClient(settings, transport=httpx.MockTransport(_postcodes_io)) as client:
        report = geocode_postcodes({"EX1 1AA", "ZZ9 9ZZ"}, cache, client, now=now)
    assert report.looked_up == ["EX1 1AA"]
    assert report.not_found == ["ZZ9 9ZZ"]
    assert cache.get("EX1 1AA") == GeoPoint(51.5, -0.1)
    assert cache.get("ZZ9 9ZZ") is None

    path = tmp_path / "geocode.json"
    cache.save(path)
    reloaded = GeocodeCache.load(path)
    assert reloaded.points == cache.points
    assert json.loads(path.read_text())["postcodes"]["ZZ9 9ZZ"]["not_found"] is True

    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"cached postcode fetched again: {request.url}")

    with PoliteClient(settings, transport=httpx.MockTransport(fail)) as client:
        again = geocode_postcodes({"EX1 1AA", "ZZ9 9ZZ"}, reloaded, client)
    assert again.cached == 2 and not again.looked_up


def test_geocode_places_a_retired_postcode_at_its_last_known_spot(settings: Settings) -> None:
    cache = GeocodeCache()
    with PoliteClient(settings, transport=httpx.MockTransport(_postcodes_io)) as client:
        report = geocode_postcodes({"DN35 8LN", "ZZ9 9ZZ"}, cache, client)
    assert report.retired == ["DN35 8LN"]
    assert report.not_found == ["ZZ9 9ZZ"]
    assert cache.get("DN35 8LN") == GeoPoint(53.558, -0.027)


def test_a_room_can_be_listed_by_several_approved_offices() -> None:
    first = _approved()
    second = _approved(id="example-borough-annexe", postcode="EX3 3CC")
    unapproved = _entry(id="example-borough-pending")
    sites = approved_sites_by_room([first, unapproved, second])
    assert [entry.id for entry in sites["example-borough-no-postcode"]] == [first.id, second.id]
    # The main site is the first approved entry in the file.
    assert approved_entries_by_room([first, second])["example-borough-no-postcode"] == first
