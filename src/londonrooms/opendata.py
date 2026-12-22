"""The site's data as downloads: ``/data/rooms.csv``, ``/data/fees.csv`` and
``/data/weddingroomfinder.json``, built from the same verified records as the
pages. All rights reserved: the files are there to read and to cite.

Nothing is filled in: a fact the council does not state is an empty cell
(``null`` in JSON). Every row names the council page it comes from and the
day it was approved, and every fee keeps its validity period.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from londonrooms.regions import LONDON

if TYPE_CHECKING:
    from londonrooms.site import SiteData

#: Where the downloads are served, under the site root.
FOLDER = "data"
ROOMS_CSV = "rooms.csv"
FEES_CSV = "fees.csv"
ALL_JSON = "weddingroomfinder.json"

RIGHTS = (
    "© WeddingRoomFinder. All rights reserved. You may read these files and link to "
    "them, and cite a fact with a link to the page it is on. Any other use, such as "
    "copying the files or republishing the data, needs written permission. Every fact "
    "comes from a council's own published page, linked in each row; always confirm "
    "fees, rooms and dates with the council before booking."
)

ROOM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("council_id", "The council's id on this site"),
    ("council", "The council's name"),
    ("room_id", "The room's id on this site"),
    ("room", "The room's name, as the council writes it"),
    ("building", "The building it is in"),
    ("address", "Its address"),
    ("postcode", "Its postcode"),
    ("capacity", "Most people allowed in the room, as the council states it"),
    ("capacity_note", "What the capacity includes, in the council's words"),
    ("step_free_access", "yes or no, where the council says"),
    ("step_free_access_condition", "The council's condition, if any"),
    ("music", "Music allowed: yes or no, where the council says"),
    ("music_condition", "The council's condition, if any"),
    ("personal_vows", "Personal vows allowed: yes or no, where the council says"),
    ("personal_vows_condition", "The council's condition, if any"),
    ("page_url", "The room's page on this site"),
    ("source_url", "The council page the room's details come from"),
    ("approved_on", "The day the room's details were checked and approved"),
)

FEE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("fee_id", "The fee's id on this site"),
    ("council_id", "The council's id on this site"),
    ("council", "The council's name"),
    ("room_id", "The room's id on this site"),
    ("room", "The room's name"),
    ("days", "The days, in the council's words"),
    (
        "days_normalised",
        "The same days as monday … sunday and bank_holiday, where the wording is unambiguous",
    ),
    ("time_band", "The times, in the council's words"),
    ("amount_gbp", "The ceremony fee in pounds"),
    ("includes", "What the fee includes, in the council's words"),
    ("valid_from", "First day the fee applies"),
    ("valid_to", "Last day the fee applies; empty when the council gives no end"),
    ("validity_text", "The council's own words for the period"),
    (
        "validity_basis",
        "Where the dates come from. stated_date: the council's page gives them. fee_year: "
        "the page gives a fee year such as 2026-27, read as 1 April to 31 March. "
        "as_verified: the page gives no date; valid_from is the day the fee was first "
        "recorded from it",
    ),
    ("page_url", "The room's page on this site"),
    ("source_url", "The council page the fee comes from"),
    ("approved_on", "The day the fee was checked and approved"),
    ("last_checked", "The last monthly check that found the fee unchanged"),
)

_FACTS = ("step_free_access", "music", "personal_vows")


@dataclass(frozen=True)
class Downloads:
    rooms: list[dict[str, Any]]
    fees: list[dict[str, Any]]
    #: Councils whose fees are left out, and why (see londonrooms.guides).
    fees_left_out: dict[str, str]
    #: The latest approval of anything in the files: when the data last changed.
    modified: date | None


def _yes_no(value: bool | None) -> str | None:
    return None if value is None else ("yes" if value else "no")


def _day(value: Any) -> str | None:
    return value.meta.verified_at.date().isoformat() if value.meta.verified_at else None


def _amount(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def collect(data: SiteData, site_url: str, confirmed: dict[str, date]) -> Downloads:
    """The rows of the downloads, in the site's order (council, then room)."""
    from londonrooms.guides import FEES_LEFT_OUT

    rooms: list[dict[str, Any]] = []
    fees: list[dict[str, Any]] = []
    approved: list[date] = []
    for page in data.authorities:
        for room_page in page.rooms:
            room = room_page.room
            page_url = f"{site_url}/rooms/{room.id}/"
            row: dict[str, Any] = {
                "council_id": page.authority_id,
                "council": page.authority.name,
                "room_id": room.id,
                "room": room.room_name,
                "building": room.building_name,
                "address": room.address,
                "postcode": room.postcode,
                "capacity": room.capacity_total,
                "capacity_note": room.capacity_includes,
            }
            for key in _FACTS:
                fact = room_page.facts.get(key)
                row[key] = _yes_no(fact.value) if fact else None
                row[f"{key}_condition"] = fact.condition if fact else None
            row |= {"page_url": page_url, "source_url": str(room.source_url)}
            row["approved_on"] = _day(room)
            rooms.append(row)
            approved += [r.meta.verified_at.date() for r in room_page.records if r.meta.verified_at]
            if page.authority_id in FEES_LEFT_OUT:
                continue
            for fee in room_page.fees:
                checked = confirmed.get(fee.id)
                fees.append(
                    {
                        "fee_id": fee.id,
                        "council_id": page.authority_id,
                        "council": page.authority.name,
                        "room_id": room.id,
                        "room": room.room_name,
                        "days": fee.day_type,
                        "days_normalised": (
                            " ".join(str(d) for d in fee.day_type_normalised)
                            if fee.day_type_normalised
                            else None
                        ),
                        "time_band": fee.time_band,
                        "amount_gbp": _amount(fee.amount_gbp),
                        "includes": fee.includes,
                        "valid_from": fee.valid_from.isoformat() if fee.valid_from else None,
                        "valid_to": fee.valid_to.isoformat() if fee.valid_to else None,
                        "validity_text": fee.validity_text,
                        "validity_basis": str(fee.validity_basis) if fee.validity_basis else None,
                        "page_url": page_url,
                        "source_url": str(fee.source_url),
                        "approved_on": _day(fee),
                        "last_checked": checked.isoformat() if checked else None,
                    }
                )
    left_out = {
        page.authority.name: FEES_LEFT_OUT[page.authority_id]
        for page in data.authorities
        if page.authority_id in FEES_LEFT_OUT
    }
    return Downloads(rooms, fees, left_out, max(approved) if approved else None)


def _cell(value: Any) -> str:
    """A CSV cell. Text a spreadsheet would run as a formula gets a leading
    apostrophe, so opening the file never runs anything."""
    if value is None:
        return ""
    text = str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def to_csv(rows: list[dict[str, Any]], columns: tuple[tuple[str, str], ...]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([name for name, _ in columns])
    for row in rows:
        writer.writerow([_cell(row[name]) for name, _ in columns])
    return out.getvalue()


def to_json(downloads: Downloads, site_url: str) -> str:
    return (
        json.dumps(
            {
                "name": (
                    f"WeddingRoomFinder: {LONDON.adjective} register office ceremony rooms and fees"
                ),
                "url": f"{site_url}/{FOLDER}/",
                "rights": RIGHTS,
                "modified": downloads.modified.isoformat() if downloads.modified else None,
                "fees_left_out": downloads.fees_left_out,
                "columns": {
                    "rooms": dict(ROOM_COLUMNS),
                    "fees": dict(FEE_COLUMNS),
                },
                "rooms": downloads.rooms,
                "fees": downloads.fees,
            },
            ensure_ascii=False,
            indent=1,
        )
        + "\n"
    )


def write_downloads(out_dir: Path, downloads: Downloads, site_url: str) -> None:
    folder = out_dir / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    # A byte-order mark, so Excel reads £ and accents as UTF-8.
    (folder / ROOMS_CSV).write_text(
        "\ufeff" + to_csv(downloads.rooms, ROOM_COLUMNS), encoding="utf-8"
    )
    (folder / FEES_CSV).write_text("\ufeff" + to_csv(downloads.fees, FEE_COLUMNS), encoding="utf-8")
    (folder / ALL_JSON).write_text(to_json(downloads, site_url), encoding="utf-8")


def dataset_structured_data(downloads: Downloads, site_url: str) -> dict[str, Any]:
    """schema.org Dataset data for the downloads page (Google Dataset Search)."""
    found: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": f"{LONDON.adjective} register office ceremony rooms and fees",
        "description": (
            f"The ceremony rooms of {LONDON.possessive} register offices, "
            "with each room's capacity and access, and each ceremony fee with the dates it "
            "is valid for, taken from the "
            "councils' own published pages."
        ),
        "url": f"{site_url}/{FOLDER}/",
        "creator": {"@type": "Organization", "name": "WeddingRoomFinder", "url": site_url + "/"},
        "copyrightNotice": RIGHTS,
        "isAccessibleForFree": True,
        "inLanguage": "en-GB",
        "spatialCoverage": {"@type": "Place", "name": LONDON.spatial_name},
        "distribution": [
            {
                "@type": "DataDownload",
                "encodingFormat": fmt,
                "contentUrl": f"{site_url}/{FOLDER}/{name}",
            }
            for name, fmt in (
                (ROOMS_CSV, "text/csv"),
                (FEES_CSV, "text/csv"),
                (ALL_JSON, "application/json"),
            )
        ],
    }
    if downloads.modified:
        found["dateModified"] = downloads.modified.isoformat()
    return found


def remove_downloads(out_dir: Path) -> None:
    """Remove the files a previous build wrote, and their folder if it is then empty."""
    folder = out_dir / FOLDER
    for name in (ROOMS_CSV, FEES_CSV, ALL_JSON, "index.html"):
        (folder / name).unlink(missing_ok=True)
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
