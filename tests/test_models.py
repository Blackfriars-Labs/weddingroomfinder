"""Tests for the data models: the project rules must be enforced by the types."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from londonrooms.models import (
    Authority,
    BookingTerms,
    ExtractionConfidence,
    FeeEntry,
    NormalisedDay,
    NoticeGuidance,
    RecordMeta,
    RecordStatus,
    Room,
    ValidityBasis,
)

# --------------------------------------------------------------------------- #
# Null discipline: absent data is stored as null, never defaulted
# --------------------------------------------------------------------------- #


def test_room_unknown_policy_fields_stay_none(room: Room) -> None:
    assert room.music_allowed is None
    assert room.readings_allowed is None
    assert room.personal_vows_allowed is None
    assert room.photography_rules is None
    assert room.nearest_station is None
    assert room.booking_method is None
    # None means "not stated" and must never be coerced to False.
    assert room.music_allowed is not False


def test_new_records_default_to_unverified(
    room: Room, fee: FeeEntry, booking_terms: BookingTerms
) -> None:
    for record in (room, fee, booking_terms):
        assert record.meta.status is RecordStatus.UNVERIFIED
        assert record.meta.verified_by is None
        assert record.meta.verified_at is None
        assert record.meta.extraction_confidence is None


def test_authority_with_no_fees_page_found_is_allowed() -> None:
    """Phase 1 must be able to register an authority whose fees page is unknown."""
    authority = Authority(
        id="example-borough", name="London Borough of Example", notes="No fees page found."
    )
    assert authority.fees_page_urls == []
    assert authority.registration_service_url is None


def test_unknown_fields_are_rejected(authority: Authority) -> None:
    payload = authority.model_dump()
    payload["estimated_capacity"] = 40
    with pytest.raises(ValidationError):
        Authority.model_validate(payload)


# --------------------------------------------------------------------------- #
# Rule 2: traceability
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("missing", ["source_url", "source_snippet", "fetched_at"])
def test_extracted_records_require_provenance(room: Room, missing: str) -> None:
    payload = room.model_dump()
    del payload[missing]
    with pytest.raises(ValidationError):
        Room.model_validate(payload)


def test_fetched_at_must_be_timezone_aware() -> None:
    with pytest.raises(ValidationError):
        NoticeGuidance(
            id="example-notice",
            room_id="example-room",
            source_url="https://www.example.gov.uk/fees",
            source_snippet="some snippet",
            fetched_at=datetime(2026, 4, 2, 9, 30),  # naive
        )


def test_snippet_hash_is_stable(room: Room) -> None:
    clone = room.model_copy(deep=True)
    assert room.snippet_hash == clone.snippet_hash
    clone.source_snippet = room.source_snippet + " and a mezzanine"
    assert clone.snippet_hash != room.snippet_hash


def test_source_url_must_be_a_url(room: Room) -> None:
    payload = room.model_dump()
    payload["source_url"] = "not a url"
    with pytest.raises(ValidationError):
        Room.model_validate(payload)


# --------------------------------------------------------------------------- #
# Rule 3: fees never exist without a validity period
# --------------------------------------------------------------------------- #


def test_fee_amount_requires_valid_from(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["valid_from"] = None
    with pytest.raises(ValidationError, match="valid_from"):
        FeeEntry.model_validate(payload)


def test_fee_without_an_amount_may_have_no_period() -> None:
    """A row may record that a fee exists but is not stated, without inventing it."""
    entry = FeeEntry(
        id="example-borough-oak-room-sat",
        room_id="example-borough-oak-room",
        day_type="Saturday",
        amount_gbp=None,
        source_url="https://www.example.gov.uk/fees",
        source_snippet="Saturday ceremonies are available.",
        fetched_at=datetime(2026, 4, 2, tzinfo=UTC),
    )
    assert entry.amount_gbp is None
    assert entry.valid_from is None
    assert entry.validity_period == "not stated"


def test_valid_to_must_not_precede_valid_from(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["valid_to"] = date(2024, 1, 1)
    with pytest.raises(ValidationError, match="valid_to"):
        FeeEntry.model_validate(payload)


def test_open_ended_period_is_reported_as_ongoing(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["valid_to"] = None
    entry = FeeEntry.model_validate(payload)
    assert entry.validity_period == "2025-04-01 to ongoing"


def test_validity_period_is_the_only_rendering_path(fee: FeeEntry) -> None:
    assert fee.validity_period == "2025-04-01 to 2026-03-31"


# --------------------------------------------------------------------------- #
# ValidityBasis: audit trail for a derived vs. stated period
# --------------------------------------------------------------------------- #


def test_stated_date_basis_requires_valid_from(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["amount_gbp"] = None
    payload["certificate_fee_gbp"] = None
    payload["valid_from"] = None
    payload["validity_basis"] = ValidityBasis.STATED_DATE
    with pytest.raises(ValidationError, match="validity_basis=stated_date"):
        FeeEntry.model_validate(payload)


@pytest.mark.parametrize("missing", ["valid_from", "valid_to", "validity_text"])
def test_fee_year_basis_requires_period_and_text(fee: FeeEntry, missing: str) -> None:
    payload = fee.model_dump()
    payload["amount_gbp"] = None
    payload["certificate_fee_gbp"] = None
    payload["validity_basis"] = ValidityBasis.FEE_YEAR
    payload["validity_text"] = "2025-26"
    payload[missing] = None
    with pytest.raises(ValidationError, match="validity_basis=fee_year"):
        FeeEntry.model_validate(payload)


def test_fully_populated_fee_year_basis_is_accepted_and_labelled(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["validity_basis"] = ValidityBasis.FEE_YEAR
    payload["validity_text"] = "2025-26"
    entry = FeeEntry.model_validate(payload)
    assert entry.validity_basis_label == "derived from the stated fee year 2025-26"


def test_booking_terms_fee_year_basis_requires_period_and_text(
    booking_terms: BookingTerms,
) -> None:
    payload = booking_terms.model_dump()
    payload["validity_basis"] = ValidityBasis.FEE_YEAR
    with pytest.raises(ValidationError, match="validity_basis=fee_year"):
        BookingTerms.model_validate(payload)


def test_booking_terms_fully_populated_fee_year_basis_is_labelled(
    booking_terms: BookingTerms,
) -> None:
    payload = booking_terms.model_dump()
    payload["valid_from"] = date(2025, 4, 1)
    payload["valid_to"] = date(2026, 3, 31)
    payload["validity_basis"] = ValidityBasis.FEE_YEAR
    payload["validity_text"] = "2025-26"
    terms = BookingTerms.model_validate(payload)
    assert terms.validity_basis_label == "derived from the stated fee year 2025-26"


def test_as_verified_basis_requires_valid_from(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["amount_gbp"] = None
    payload["certificate_fee_gbp"] = None
    payload["valid_from"] = None
    payload["validity_basis"] = ValidityBasis.AS_VERIFIED
    with pytest.raises(ValidationError, match="validity_basis=as_verified"):
        FeeEntry.model_validate(payload)


def test_as_verified_basis_with_only_valid_from_is_accepted_and_labelled(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["valid_to"] = None
    payload["validity_text"] = None
    payload["validity_basis"] = ValidityBasis.AS_VERIFIED
    entry = FeeEntry.model_validate(payload)
    assert entry.validity_basis_label == (
        f"no start date published; recorded from the day it was read ({entry.valid_from})"
    )


def test_booking_terms_as_verified_basis_requires_valid_from(booking_terms: BookingTerms) -> None:
    payload = booking_terms.model_dump()
    payload["valid_from"] = None
    payload["validity_basis"] = ValidityBasis.AS_VERIFIED
    with pytest.raises(ValidationError, match="validity_basis=as_verified"):
        BookingTerms.model_validate(payload)


def test_negative_fee_is_rejected(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["amount_gbp"] = "-1"
    with pytest.raises(ValidationError):
        FeeEntry.model_validate(payload)


# --------------------------------------------------------------------------- #
# Day types: council wording kept verbatim, normalisation only when unambiguous
# --------------------------------------------------------------------------- #


def test_day_type_normalised_is_sorted_and_deduplicated(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["day_type_normalised"] = ["friday", "monday", "friday"]
    entry = FeeEntry.model_validate(payload)
    assert entry.day_type_normalised == [
        NormalisedDay.MONDAY,
        NormalisedDay.FRIDAY,
    ]


def test_day_type_normalised_may_be_null(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["day_type"] = "Peak dates"
    payload["day_type_normalised"] = None
    entry = FeeEntry.model_validate(payload)
    assert entry.day_type_normalised is None


def test_day_type_normalised_requires_council_wording(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["day_type"] = None
    with pytest.raises(ValidationError, match="day_type_normalised"):
        FeeEntry.model_validate(payload)


def test_day_type_normalised_rejects_empty_list(fee: FeeEntry) -> None:
    payload = fee.model_dump()
    payload["day_type_normalised"] = []
    with pytest.raises(ValidationError):
        FeeEntry.model_validate(payload)


def test_day_type_is_not_rewritten_by_normalisation(fee: FeeEntry) -> None:
    assert fee.day_type == "Monday to Thursday"


def test_bookable_days_reject_empty_list(room: Room) -> None:
    payload = room.model_dump()
    payload["bookable_days"] = []
    with pytest.raises(ValidationError):
        Room.model_validate(payload)


def test_bookable_days_are_deduplicated(room: Room) -> None:
    payload = room.model_dump()
    payload["bookable_days"] = ["Saturday", "Saturday", "Sunday"]
    entry = Room.model_validate(payload)
    assert entry.bookable_days == ["Saturday", "Sunday"]


# --------------------------------------------------------------------------- #
# Rule 4: only verified rows are published, and verification is auditable
# --------------------------------------------------------------------------- #


def test_verified_status_requires_an_audit_trail(room: Room) -> None:
    with pytest.raises(ValidationError, match="verified_by"):
        RecordMeta(status=RecordStatus.VERIFIED)


def test_verified_status_accepts_an_audit_trail() -> None:
    meta = RecordMeta(
        status=RecordStatus.VERIFIED,
        verified_by="reviewer",
        verified_at=datetime(2026, 4, 3, 12, 0, tzinfo=UTC),
        extraction_model="claude-sonnet-5-5",
        extraction_confidence=ExtractionConfidence.HIGH,
    )
    assert meta.status is RecordStatus.VERIFIED


def test_needs_recheck_is_a_valid_state(room: Room) -> None:
    room.meta.status = RecordStatus.NEEDS_RECHECK
    assert room.meta.status is RecordStatus.NEEDS_RECHECK


def test_assignment_is_validated(room: Room) -> None:
    with pytest.raises(ValidationError):
        room.capacity_total = -1


# --------------------------------------------------------------------------- #
# Serialisation
# --------------------------------------------------------------------------- #


def test_money_serialises_as_an_exact_string(fee: FeeEntry) -> None:
    payload = json.loads(fee.model_dump_json())
    assert payload["amount_gbp"] == "180"
    assert payload["certificate_fee_gbp"] == "12.50"


def test_round_trip_is_lossless(
    room: Room, fee: FeeEntry, booking_terms: BookingTerms, notice_guidance: NoticeGuidance
) -> None:
    for record in (room, fee, booking_terms, notice_guidance):
        payload = json.loads(record.model_dump_json())
        assert type(record).model_validate(payload) == record


def test_ids_must_be_slugs(room: Room) -> None:
    payload = room.model_dump()
    payload["id"] = "Example Borough Oak Room"
    with pytest.raises(ValidationError):
        Room.model_validate(payload)


def test_strings_are_stripped(room: Room) -> None:
    payload = room.model_dump()
    payload["room_name"] = "  The Oak Room  "
    assert Room.model_validate(payload).room_name == "The Oak Room"


def test_blank_strings_are_rejected(room: Room) -> None:
    payload = room.model_dump()
    payload["room_name"] = "   "
    with pytest.raises(ValidationError):
        Room.model_validate(payload)


def test_approved_venue_fee_shares_the_fee_validity_rules() -> None:
    from londonrooms.models import ApprovedVenueFee

    base = {
        "id": "example-borough-approved-venue-saturday",
        "authority_id": "example-borough",
        "day_type": "Saturday",
        "amount_gbp": "690.50",
        "source_url": "https://example.gov.uk/approved-venues",
        "source_snippet": "Saturday £690.50",
        "fetched_at": "2026-11-07T12:00:00+00:00",
    }
    with pytest.raises(ValidationError, match="requires valid_from"):
        ApprovedVenueFee.model_validate(base)
    fee = ApprovedVenueFee.model_validate({**base, "valid_from": "2026-04-01"})
    assert fee.validity_period == "2026-04-01 to ongoing"
    with pytest.raises(ValidationError):
        ApprovedVenueFee.model_validate({**base, "valid_from": "2026-04-01", "room_id": "x"})
