"""Shared test fixtures: minimal-but-valid records built by the documented rules."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from londonrooms.models import Authority, BookingTerms, FeeEntry, NoticeGuidance, Room

FETCHED_AT = datetime(2026, 4, 2, 9, 30, tzinfo=UTC)
PAGE_URL = "https://www.example.gov.uk/ceremonies/fees"
PAGE_TEXT = (
    "Ceremony fees from 1 April 2025 to 31 March 2026\n"
    "The Oak Room seats 60 guests.\n"
    "Monday to Thursday £180, Friday £220, Saturday and Bank Holidays £300.\n"
    "A £50 deposit is required to secure your booking.\n"
)


@pytest.fixture
def authority() -> Authority:
    return Authority(
        id="example-borough",
        name="London Borough of Example",
        registration_service_url="https://www.example.gov.uk/ceremonies",
        fees_page_urls=[PAGE_URL],
        booking_page_urls=["https://www.example.gov.uk/ceremonies/book"],
    )


@pytest.fixture
def room() -> Room:
    return Room(
        id="example-borough-oak-room",
        authority_id="example-borough",
        room_name="The Oak Room",
        building_name="Example Town Hall",
        address="1 Example Square, London",
        postcode="EX1 1AA",
        capacity_total=60,
        capacity_source_snippet="The Oak Room seats 60 guests.",
        capacity_includes="60 guests",
        step_free_access=True,
        is_simple_ceremony_room=False,
        ceremony_length_minutes=30,
        bookable_days=["Monday to Friday", "Saturday"],
        source_url="https://www.example.gov.uk/ceremonies/rooms",
        source_snippet="The Oak Room seats 60 guests.",
        fetched_at=FETCHED_AT,
    )


@pytest.fixture
def fee() -> FeeEntry:
    return FeeEntry(
        id="example-borough-oak-room-mon-thu",
        room_id="example-borough-oak-room",
        day_type="Monday to Thursday",
        day_type_normalised=["monday", "tuesday", "wednesday", "thursday"],
        amount_gbp="180",
        certificate_fee_gbp="12.50",
        includes="Ceremony and room hire",
        valid_from=date(2025, 4, 1),
        valid_to=date(2026, 3, 31),
        source_url=PAGE_URL,
        source_snippet="Monday to Thursday £180",
        fetched_at=FETCHED_AT,
    )


@pytest.fixture
def booking_terms() -> BookingTerms:
    return BookingTerms(
        id="example-borough-terms",
        authority_id="example-borough",
        deposit_gbp_or_pct="£50",
        balance_due_rule="Balance due 28 days before the ceremony.",
        cancellation_rules="Cancellations more than 28 days before are refunded.",
        source_url=PAGE_URL,
        source_snippet="A £50 deposit is required to secure your booking.",
        fetched_at=FETCHED_AT,
    )


@pytest.fixture
def notice_guidance() -> NoticeGuidance:
    return NoticeGuidance(
        id="example-borough-oak-room-notice",
        room_id="example-borough-oak-room",
        exact_venue_wording_required="The Oak Room, Example Town Hall",
        source_url=PAGE_URL,
        source_snippet="Monday to Thursday £180",
        fetched_at=FETCHED_AT,
    )
