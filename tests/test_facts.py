"""Council facts (phone, email, notice fee) and room facts (step-free, music, vows)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from londonrooms.facts import FactsError, record_facts_file, write_into_extracted
from londonrooms.models import CouncilFact, Room, RoomFact
from londonrooms.registry import Registry, UrlKind
from londonrooms.review import AuthorityRecords, approve_all_pending, load_verified, write_verified
from londonrooms.site import build_site, load_site_data
from londonrooms.snapshots import SnapshotMeta, SnapshotStore, snapshot_filename

PAGE = "https://www.example.gov.uk/register-office/contact"
FETCHED = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
TEXT = (
    "<html><body><h1>Contact the register office</h1>"
    "<p>Telephone: 020 7946 0000 Email: registrars@example.gov.uk</p>"
    "<p>A notice costs £46.50 per person. If you are subject to immigration control, "
    "the cost is £63 per person.</p>"
    "<p>The Oak Room is on the ground floor with step-free access.</p>"
    "<p>You will not be allowed music in the Register Office.</p>"
    "</body></html>"
)


def _write_snapshot(raw: Path, authority_id: str = "example-borough") -> None:
    day = FETCHED.date().isoformat()
    directory = raw / authority_id / day
    directory.mkdir(parents=True, exist_ok=True)
    name = snapshot_filename(UrlKind.INFO_PAGE, PAGE, "text/html")
    encoded = TEXT.encode("utf-8")
    (directory / name).write_bytes(encoded)
    meta = SnapshotMeta(
        authority_id=authority_id,
        kind=UrlKind.INFO_PAGE,
        url=PAGE,
        final_url=PAGE,
        fetched_at=FETCHED.isoformat(),
        status_code=200,
        content_type="text/html",
        sha256=hashlib.sha256(encoded).hexdigest(),
        size_bytes=len(encoded),
        relative_path=f"{authority_id}/{day}/{name}",
        ok=True,
        error=None,
        blocked_by_robots=False,
        blocked_by_bot_protection=False,
        needs_manual_handling=False,
        manual_reason=None,
    )
    payload = asdict(meta) | {"kind": UrlKind.INFO_PAGE.value}
    (directory / f"{name}.meta.json").write_text(json.dumps(payload), encoding="utf-8")


def _facts_file(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "facts" / "example-borough.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


GOOD = f"""
facts:
- fact: phone
  value: 020 7946 0000
  label: Register office
  url: {PAGE}
  snippet: "Telephone: 020 7946 0000 Email: registrars@example.gov.uk"
- fact: email
  value: registrars@example.gov.uk
  url: {PAGE}
  snippet: "Telephone: 020 7946 0000 Email: registrars@example.gov.uk"
- fact: notice_fee
  amount_gbp: "46.50"
  label: per person
  url: {PAGE}
  snippet: "A notice costs £46.50 per person."
  validity_basis: as_verified
- fact: step_free_access
  value: true
  rooms: [example-borough-oak-room]
  url: {PAGE}
  snippet: "The Oak Room is on the ground floor with step-free access."
- fact: music
  value: false
  rooms: [example-borough-oak-room]
  url: {PAGE}
  snippet: "You will not be allowed music in the Register Office."
"""


def _record(tmp_path: Path, body: str = GOOD):  # type: ignore[no-untyped-def]
    raw = tmp_path / "raw"
    _write_snapshot(raw)
    return record_facts_file(
        _facts_file(tmp_path, body),
        SnapshotStore(raw),
        authority_name="London Borough of Example",
        known_room_ids={"example-borough-oak-room"},
    )


def test_facts_are_recorded_with_their_page_and_snippet(tmp_path: Path) -> None:
    recorded = _record(tmp_path)
    phone, email, notice = recorded.council_facts
    assert (phone.fact, phone.value, str(phone.source_url)) == ("phone", "020 7946 0000", PAGE)
    assert email.value == "registrars@example.gov.uk"
    assert notice.amount_gbp == Decimal("46.50")
    # No date on the page: valid from the day the page was read.
    assert notice.valid_from == date(2026, 12, 18)
    assert phone.meta.status.value == "unverified"
    assert [f.fact for f in recorded.room_facts] == ["step_free_access", "music"]


def test_a_snippet_that_is_not_on_the_page_is_refused(tmp_path: Path) -> None:
    body = GOOD.replace("A notice costs £46.50 per person.", "A notice costs £42 per person.")
    with pytest.raises(FactsError, match="not on the page"):
        _record(tmp_path, body.replace('amount_gbp: "46.50"', 'amount_gbp: "42"'))


def test_the_snippet_must_contain_the_value_it_supports(tmp_path: Path) -> None:
    with pytest.raises(FactsError, match="does not state £63"):
        _record(tmp_path, GOOD.replace('amount_gbp: "46.50"', 'amount_gbp: "63"'))
    with pytest.raises(FactsError, match="does not contain the number"):
        _record(tmp_path, GOOD.replace("value: 020 7946 0000", "value: 020 7946 9999"))


def test_unknown_keys_and_rooms_are_refused(tmp_path: Path) -> None:
    with pytest.raises(FactsError, match="unknown key"):
        _record(
            tmp_path, GOOD.replace("  label: per person\n", "  label: per person\n  colour: red\n")
        )
    with pytest.raises(FactsError, match="unknown room"):
        _record(tmp_path, GOOD.replace("rooms: [example-borough-oak-room]", "rooms: [nowhere]", 1))


def test_council_fact_shapes_are_enforced() -> None:
    common = {
        "id": "x-1",
        "authority_id": "xx",
        "source_url": PAGE,
        "source_snippet": "s",
        "fetched_at": FETCHED,
    }
    with pytest.raises(ValidationError, match="not an email"):
        CouncilFact(fact="email", value="not-an-email", **common)
    with pytest.raises(ValidationError, match="requires valid_from"):
        CouncilFact(fact="notice_fee", amount_gbp=Decimal("46.50"), **common)
    with pytest.raises(ValidationError):
        RoomFact(room_ids=[], fact="music", value=True, **common)


def test_recorded_facts_are_reviewed_then_published(
    tmp_path: Path, room: Room, authority: object
) -> None:
    recorded = _record(tmp_path)
    extracted_dir = tmp_path / "extracted"
    verified_dir = tmp_path / "verified"
    extracted_dir.mkdir()
    # An extracted file with the room, as `extract` writes it.
    (extracted_dir / "example-borough.json").write_text(
        json.dumps({"authority_id": "example-borough", "rooms": [room.model_dump(mode="json")]}),
        encoding="utf-8",
    )
    write_into_extracted(extracted_dir, recorded, now=FETCHED)
    approve_all_pending(
        extracted_dir, verified_dir, "example-borough", reviewer="Tester", now=FETCHED
    )
    verified = load_verified(verified_dir, "example-borough")
    assert len(verified.council_facts) == 3 and len(verified.room_facts) == 2

    registry = Registry([authority])  # type: ignore[list-item]
    data = load_site_data(verified_dir, registry)
    page = data.authorities[0]
    room_page = page.rooms[0]
    # The room record says step-free itself: its own value wins.
    assert room_page.facts["step_free_access"].source_url == str(room.source_url)
    # Music is only in a room fact: it fills the gap.
    assert room_page.facts["music"].value is False
    assert "personal_vows" not in room_page.facts

    out = tmp_path / "site"
    build_site(verified_dir, registry, out)
    council = (out / "authorities" / "example-borough" / "index.html").read_text(encoding="utf-8")
    assert 'href="tel:02079460000"' in council
    assert 'href="mailto:registrars@example.gov.uk"' in council
    assert "Giving notice" in council and "£46.50" in council
    room_html = (out / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert "Music allowed" in room_html
    assert "giving notice costs £46.50 per person" in room_html


def test_disagreeing_room_facts_are_not_shown(room: Room) -> None:
    from londonrooms.site import _room_facts

    common = {
        "authority_id": "xx",
        "source_url": PAGE,
        "source_snippet": "s",
        "fetched_at": FETCHED,
    }
    yes = RoomFact(id="a-1", room_ids=[room.id], fact="music", value=True, **common)
    no = RoomFact(id="a-2", room_ids=[room.id], fact="music", value=False, **common)
    assert "music" not in _room_facts(room, [yes, no])
    assert _room_facts(room, [yes])["music"].value is True


def test_reextracting_keeps_recorded_facts(tmp_path: Path) -> None:
    from londonrooms.extraction import AuthorityExtraction, write_extraction

    path = tmp_path / "example-borough.json"
    path.write_text(
        json.dumps({"council_facts": [{"id": "keep-me"}], "rooms": []}), encoding="utf-8"
    )
    result = AuthorityExtraction(authority_id="example-borough", extracted_at=FETCHED, model="m")
    write_extraction(path, result)
    assert json.loads(path.read_text(encoding="utf-8"))["council_facts"] == [{"id": "keep-me"}]


def test_verified_files_carry_the_new_record_lists(tmp_path: Path) -> None:
    write_verified(tmp_path, AuthorityRecords(authority_id="example-borough"))
    payload = json.loads((tmp_path / "example-borough.json").read_text(encoding="utf-8"))
    assert payload["council_facts"] == [] and payload["room_facts"] == []
