"""Tests for the authority registry loader and coverage checks."""

from __future__ import annotations

from pathlib import Path

import pytest

from londonrooms.regions import (
    MIDLANDS,
    NORTH,
    NORTHERN_IRELAND,
    SCOTLAND,
    SOUTH_EAST,
    SOUTH_WEST,
)
from londonrooms.registry import (
    EXPECTED_AUTHORITY_IDS,
    Registry,
    RegistryError,
    UrlKind,
    load_authorities,
    load_registry,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = REPO_ROOT / "data" / "authorities.yaml"


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "authorities.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_expected_ids_are_the_33_london_authorities() -> None:
    assert len(EXPECTED_AUTHORITY_IDS) == 33
    assert "city-of-london" in EXPECTED_AUTHORITY_IDS
    assert "westminster" in EXPECTED_AUTHORITY_IDS


# --------------------------------------------------------------------------- #
# The real registry
# --------------------------------------------------------------------------- #


def test_committed_registry_loads_and_is_valid() -> None:
    registry = load_registry(REGISTRY_PATH)
    assert (
        len(registry.authorities) == 218
    )  # London 33, Mids 24, North 51, SE 30, SW 37, Scot 32, NI 11


def test_committed_registry_covers_all_33_with_no_structural_problems() -> None:
    registry = load_registry(REGISTRY_PATH)
    assert registry.coverage_problems() == []
    assert registry.ids == (
        EXPECTED_AUTHORITY_IDS
        | MIDLANDS.authority_ids
        | NORTH.authority_ids
        | SOUTH_EAST.authority_ids
        | SOUTH_WEST.authority_ids
        | SCOTLAND.authority_ids
        | NORTHERN_IRELAND.authority_ids
    )
    assert {a.id for a in registry.authorities if a.region == "london"} == EXPECTED_AUTHORITY_IDS


def test_committed_registry_ids_are_unique() -> None:
    registry = load_registry(REGISTRY_PATH)
    assert len(registry.ids) == len(registry.authorities)


def test_every_registered_url_is_https() -> None:
    registry = load_registry(REGISTRY_PATH)
    for _authority_id, _kind, url in registry.urls():
        assert url.startswith("https://"), url


def test_registry_has_at_least_one_booking_route_per_authority() -> None:
    """Every authority should point at something a user can act on."""
    registry = load_registry(REGISTRY_PATH)
    for authority in registry.authorities:
        assert authority.registration_service_url or authority.booking_page_urls, authority.id


def test_authorities_without_fees_pages_are_explicitly_noted() -> None:
    """An empty fees list must be accompanied by a 'NOT FOUND' note."""
    registry = load_registry(REGISTRY_PATH)
    for authority in registry.missing_fees_pages():
        assert authority.notes, f"{authority.id} has no fees page and no note explaining why"
        assert "not found" in authority.notes.lower(), authority.id


def test_notes_never_record_fee_amounts() -> None:
    """Registry notes are prose about where data lives, never extracted data."""
    registry = load_registry(REGISTRY_PATH)
    for authority in registry.authorities:
        if authority.notes:
            assert "£" not in authority.notes, f"{authority.id}: notes contain a fee amount"


# --------------------------------------------------------------------------- #
# Loading and reporting
# --------------------------------------------------------------------------- #


def test_missing_file_is_a_registry_error(tmp_path: Path) -> None:
    with pytest.raises(RegistryError, match="not found"):
        load_authorities(tmp_path / "nope.yaml")


def test_non_list_registry_is_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, "id: not-a-list\n")
    with pytest.raises(RegistryError, match="must be a YAML list"):
        load_authorities(path)


def test_invalid_entry_reports_its_id(tmp_path: Path) -> None:
    path = _write(tmp_path, "- id: Ok-Not-A-Slug\n  name: Test Council\n")
    with pytest.raises(RegistryError, match="invalid registry entries"):
        load_authorities(path)


def test_unknown_field_in_registry_is_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, "- id: test-council\n  name: Test Council\n  made_up_field: 3\n")
    with pytest.raises(RegistryError, match="invalid registry entries"):
        load_authorities(path)


def test_duplicate_ids_are_a_coverage_problem() -> None:
    from londonrooms.models import Authority

    registry = Registry(
        [Authority(id="test-council", name="A"), Authority(id="test-council", name="B")]
    )
    problems = registry.coverage_problems()
    assert any("duplicate authority ids" in problem for problem in problems)
    assert any("missing authorities" in problem for problem in problems)


def test_non_https_url_is_a_coverage_problem() -> None:
    from londonrooms.models import Authority

    authority = Authority(
        id="test-council",
        name="Test Council",
        fees_page_urls=["http://example.org/fees"],
    )
    problems = Registry([authority]).coverage_problems()
    assert any("non-https URL" in problem for problem in problems)


def test_urls_can_be_filtered_by_kind() -> None:
    from londonrooms.models import Authority

    authority = Authority(
        id="test-council",
        name="Test Council",
        registration_service_url="https://example.org/registrars",
        fees_page_urls=["https://example.org/fees"],
        booking_page_urls=["https://example.org/book"],
    )
    registry = Registry([authority])
    assert len(registry.urls([UrlKind.FEES_PAGE])) == 1
    assert len(registry.urls([UrlKind.REGISTRATION_SERVICE, UrlKind.BOOKING_PAGE])) == 2
    assert len(registry.urls()) == 3


def test_missing_fees_pages_and_registration_urls_are_reported() -> None:
    from londonrooms.models import Authority

    registry = Registry([Authority(id="test-council", name="Test Council")])
    assert [authority.id for authority in registry.missing_fees_pages()] == ["test-council"]
    assert [authority.id for authority in registry.missing_registration_service_url()] == [
        "test-council"
    ]
