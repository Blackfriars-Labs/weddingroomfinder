"""Tests for Phase 5: static site generation from verified records only."""

from __future__ import annotations

import json
from datetime import UTC, datetime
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
from londonrooms.site import SiteError, build_site, load_site_data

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
