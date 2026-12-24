"""Room locations for the map: postcodes, a reviewed location file, and geocoding.

A pin is only ever placed from a **postcode**, and a postcode only ever comes
from one of two places:

1. the verified room record itself (``Room.postcode``, or a full postcode
   inside ``Room.address``) — already traceable to a council page; or
2. ``data/locations.yaml``: one entry per building, naming its rooms, a
   postcode and the ``source_url`` where a human confirmed it. An entry is used
   only once it is approved (``approved_by`` + ``approved_at``), exactly like
   the review step for extracted records (project rules 1, 2 and 4).

Postcodes are turned into coordinates by postcodes.io (open ONS data; its
robots.txt permits the API). Free-text geocoders built on OpenStreetMap
(Nominatim, Photon, maps.co) all disallow ``/search`` in robots.txt, so they
are deliberately not used (project rule 5). Results are cached in
``data/geocode.json`` so ``site build`` never touches the network.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, HttpUrl, ValidationError

from londonrooms.fetching import PoliteClient
from londonrooms.models import Room

POSTCODES_IO_URL = "https://api.postcodes.io/postcodes/{postcode}"
# Royal Mail retires postcodes, but council pages keep printing them;
# postcodes.io still knows where a retired postcode was.
POSTCODES_IO_TERMINATED_URL = "https://api.postcodes.io/terminated_postcodes/{postcode}"

# A full UK postcode (outward + inward code). Partial ones such as "London W5"
# are not enough to place a pin and are ignored.
_POSTCODE_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b")


class LocationError(ValueError):
    """Raised for an unreadable or invalid location file."""


def normalise_postcode(text: str) -> str | None:
    """Return ``text``'s first full postcode as ``"OUT IN"``, or ``None``."""
    match = _POSTCODE_RE.search(text.upper())
    return f"{match.group(1)} {match.group(2)}" if match else None


# --------------------------------------------------------------------------- #
# The reviewed location file
# --------------------------------------------------------------------------- #


class LocationEntry(BaseModel):
    """One building in ``data/locations.yaml``."""

    model_config = ConfigDict(extra="forbid")

    id: str
    authority_id: str
    building: str
    rooms: list[str]
    postcode: str | None = None
    source_url: HttpUrl | None = None
    approved_by: str | None = None
    approved_at: date | None = None
    note: str | None = None

    @property
    def approved(self) -> bool:
        return bool(
            self.approved_by
            and self.approved_at
            and self.source_url
            and self.postcode
            and normalise_postcode(self.postcode)
        )


def load_locations(path: Path) -> list[LocationEntry]:
    """Read the location file; a missing file means no entries."""
    if not path.exists():
        return []
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        entries = [LocationEntry.model_validate(item) for item in raw.get("locations") or []]
    except (yaml.YAMLError, ValidationError, AttributeError) as exc:
        raise LocationError(f"{path}: {exc}") from exc
    ids = [entry.id for entry in entries]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise LocationError(f"{path}: duplicate location ids: {', '.join(duplicates)}")
    return entries


def approve_location(
    path: Path, location_id: str, *, by: str, source_url: str | None, today: date | None = None
) -> LocationEntry:
    """Mark one entry approved and rewrite the file.

    The file is regenerated from its entries, so hand-written comments outside
    the standard header are not kept; put notes in an entry's ``note`` field.
    """
    return approve_locations(path, [location_id], by=by, source_url=source_url, today=today)[0]


def approve_locations(
    path: Path,
    location_ids: list[str],
    *,
    by: str,
    source_url: str | None = None,
    today: date | None = None,
) -> list[LocationEntry]:
    """Mark several entries approved, writing the file once.

    Every id is checked before anything is written: if one is unknown or not
    ready (no valid postcode, no source_url), nothing is approved.
    """
    if source_url is not None and len(location_ids) != 1:
        raise LocationError("--source-url can only be given when approving a single entry")
    entries = load_locations(path)
    index_by_id = {entry.id: index for index, entry in enumerate(entries)}
    stamp = today or datetime.now(UTC).date()
    approved: list[LocationEntry] = []
    for location_id in location_ids:
        if location_id not in index_by_id:
            raise LocationError(f"no location with id '{location_id}' in {path}")
        index = index_by_id[location_id]
        update: dict[str, object] = {"approved_by": by, "approved_at": stamp}
        if source_url is not None:
            update["source_url"] = source_url
        candidate = LocationEntry.model_validate(
            {**entries[index].model_dump(mode="json"), **update}
        )
        if not candidate.postcode or not normalise_postcode(candidate.postcode):
            raise LocationError(f"'{location_id}' has no valid postcode to approve")
        if candidate.source_url is None:
            raise LocationError(
                f"'{location_id}' needs a source_url (pass --source-url) before approval"
            )
        entries[index] = candidate
        approved.append(candidate)
    write_locations(path, entries)
    return approved


def pending_location_ids(entries: list[LocationEntry]) -> list[str]:
    """Ids of unapproved entries that have a postcode and a source, ready to approve."""
    return [
        entry.id
        for entry in entries
        if not entry.approved
        and entry.postcode
        and normalise_postcode(entry.postcode)
        and entry.source_url is not None
    ]


LOCATIONS_HEADER = """\
# Building locations for the map (see londonrooms.locations).
#
# One entry per building. `postcode` is a CANDIDATE until a human has checked
# it on `source_url` and approved it:
#
#   londonrooms locations approve --id <id> --by "Your Name" --source-url <url>
#
# Unapproved entries are never used. Rooms whose verified record already
# states a postcode do not need an entry.
"""


def write_locations(path: Path, entries: list[LocationEntry]) -> None:
    body = yaml.safe_dump(
        {"locations": [entry.model_dump(mode="json") for entry in entries]},
        sort_keys=False,
        allow_unicode=True,
        width=100,
    )
    path.write_text(LOCATIONS_HEADER + "\n" + body, encoding="utf-8")


# --------------------------------------------------------------------------- #
# Which postcode each room gets
# --------------------------------------------------------------------------- #

LocationBasis = Literal["room_record", "location_file"]


@dataclass(frozen=True)
class RoomPostcode:
    postcode: str
    basis: LocationBasis
    source_url: str


def room_postcode(room: Room, approved_by_room: dict[str, LocationEntry]) -> RoomPostcode | None:
    """The postcode a room is pinned at, or ``None`` when none is known."""
    for text in (room.postcode, room.address):
        postcode = normalise_postcode(text) if text else None
        if postcode:
            return RoomPostcode(postcode, "room_record", str(room.source_url))
    entry = approved_by_room.get(room.id)
    if entry is not None and entry.postcode:
        postcode = normalise_postcode(entry.postcode)
        if postcode:
            return RoomPostcode(postcode, "location_file", str(entry.source_url))
    return None


def approved_entries_by_room(entries: list[LocationEntry]) -> dict[str, LocationEntry]:
    """Each room's main approved entry: the first one in the file that lists it."""
    return {room_id: found[0] for room_id, found in approved_sites_by_room(entries).items()}


def approved_sites_by_room(entries: list[LocationEntry]) -> dict[str, list[LocationEntry]]:
    """Every approved entry listing each room, in file order.

    A room offered at several offices (one price, any of a council's register
    offices) is listed by one entry per office; the first is its main site.
    """
    result: dict[str, list[LocationEntry]] = {}
    for entry in entries:
        if entry.approved:
            for room_id in entry.rooms:
                result.setdefault(room_id, []).append(entry)
    return result


# --------------------------------------------------------------------------- #
# Geocoding cache (postcode -> coordinates)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class GeoPoint:
    lat: float
    lng: float


@dataclass
class GeocodeCache:
    """``data/geocode.json``: postcode -> point, or ``None`` for "not found"."""

    points: dict[str, GeoPoint | None] = field(default_factory=dict)
    fetched_at: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> GeocodeCache:
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        cache = cls()
        for postcode, item in (raw.get("postcodes") or {}).items():
            cache.fetched_at[postcode] = item.get("fetched_at", "")
            if item.get("not_found"):
                cache.points[postcode] = None
            else:
                cache.points[postcode] = GeoPoint(float(item["lat"]), float(item["lng"]))
        return cache

    def save(self, path: Path) -> None:
        payload: dict[str, dict[str, object]] = {}
        for postcode in sorted(self.points):
            point = self.points[postcode]
            item: dict[str, object] = {"fetched_at": self.fetched_at.get(postcode, "")}
            if point is None:
                item["not_found"] = True
            else:
                item.update(lat=point.lat, lng=point.lng)
            payload[postcode] = item
        document = {"source": "https://postcodes.io (ONS Postcode Directory)", "postcodes": payload}
        path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")

    def get(self, postcode: str) -> GeoPoint | None:
        return self.points.get(postcode)


@dataclass
class GeocodeReport:
    looked_up: list[str] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)
    retired: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cached: int = 0


def geocode_postcodes(
    postcodes: set[str],
    cache: GeocodeCache,
    client: PoliteClient,
    *,
    force: bool = False,
    now: datetime | None = None,
) -> GeocodeReport:
    """Fill ``cache`` for every postcode not already in it (all, with ``force``)."""
    report = GeocodeReport()
    stamp = (now or datetime.now(UTC)).isoformat()
    for postcode in sorted(postcodes):
        if postcode in cache.points and not force:
            report.cached += 1
            continue
        compact = postcode.replace(" ", "")
        result = client.get(POSTCODES_IO_URL.format(postcode=compact))
        retired = False
        if result.status_code == 404:
            result = client.get(POSTCODES_IO_TERMINATED_URL.format(postcode=compact))
            retired = True
        if result.status_code == 404:
            cache.points[postcode] = None
            cache.fetched_at[postcode] = stamp
            report.not_found.append(postcode)
            continue
        if result.status_code != 200 or not result.content:
            report.errors.append(f"{postcode}: {result.error or f'HTTP {result.status_code}'}")
            continue
        try:
            data = json.loads(result.content)["result"]
            point = GeoPoint(float(data["latitude"]), float(data["longitude"]))
        except (ValueError, KeyError, TypeError) as exc:
            report.errors.append(f"{postcode}: unexpected response ({exc})")
            continue
        cache.points[postcode] = point
        cache.fetched_at[postcode] = stamp
        (report.retired if retired else report.looked_up).append(postcode)
    return report


# --------------------------------------------------------------------------- #
# Keeping the file in step with the verified rooms
# --------------------------------------------------------------------------- #


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")


def building_key(room: Room) -> str:
    """How rooms are grouped into buildings: building, else address, else room."""
    if room.building_name:
        return room.building_name
    if room.address:
        return room.address.split(",")[0].strip()
    return room.room_name


def sync_locations(entries: list[LocationEntry], rooms: list[Room]) -> list[LocationEntry]:
    """Add an (unapproved, postcode-less) entry for every room still without a postcode.

    Rooms whose record states a postcode, or that an entry already lists, are
    left alone; existing entries are never changed.
    """
    covered = {room_id for entry in entries for room_id in entry.rooms}
    by_id = {entry.id: entry for entry in entries}
    added: dict[str, LocationEntry] = {}
    for room in rooms:
        if room.id in covered or room_postcode(room, {}) is not None:
            continue
        key = building_key(room)
        entry_id = f"{room.authority_id}-{_slug(key)}"
        if entry_id in by_id:  # a reviewer's entry for this building: never touched
            continue
        if entry_id not in added:
            added[entry_id] = LocationEntry(
                id=entry_id, authority_id=room.authority_id, building=key, rooms=[]
            )
        added[entry_id].rooms.append(room.id)
    return entries + list(added.values())
