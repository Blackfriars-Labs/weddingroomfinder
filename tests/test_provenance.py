"""Tests for verbatim snippet checking (project rule 2)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from londonrooms.models import ExtractionConfidence, FeeEntry, RecordStatus, Room
from londonrooms.provenance import (
    MatchMethod,
    apply_snippet_check,
    check_snippet,
    normalise_text,
    split_snippet_parts,
)

PAGE = (
    "Ceremony fees 2025/26\n"
    "The Oak Room seats 60 guests.\n"
    "Monday to Thursday \u00a3180 \u2014 Friday \u00a3220\n"
)


def test_exact_match() -> None:
    result = check_snippet("The Oak Room seats 60 guests.", PAGE)
    assert result.found
    assert result.method is MatchMethod.EXACT


def test_whitespace_and_case_only_differences_are_tolerated() -> None:
    result = check_snippet("the   oak room\nSEATS 60 GUESTS.", PAGE)
    assert result.found
    assert result.method is MatchMethod.NORMALISED


def test_curly_quotes_and_dashes_are_tolerated() -> None:
    result = check_snippet(
        "Monday to Thursday £180 — Friday £220", "Monday to Thursday £180 - Friday £220"
    )
    assert result.found


def test_non_breaking_space_is_tolerated() -> None:
    result = check_snippet("£180\u00a0Friday", "Monday to Thursday £180 Friday £220")
    assert result.found


def test_wording_changes_are_not_tolerated() -> None:
    result = check_snippet("The Oak Room seats 70 guests.", PAGE)
    assert not result.found
    assert result.method is MatchMethod.NOT_FOUND
    assert result.is_low_confidence


def test_fabricated_fee_is_caught() -> None:
    result = check_snippet("Saturday £300", PAGE)
    assert not result.found


def test_ellipsis_joins_two_passages() -> None:
    snippet = "The Oak Room seats 60 guests. ... Friday £220"
    result = check_snippet(snippet, PAGE)
    assert result.found
    assert result.method is MatchMethod.MULTIPLE_PARTS


def test_ellipsis_with_one_missing_passage_fails() -> None:
    result = check_snippet("The Oak Room seats 60 guests. ... Saturday £300", PAGE)
    assert not result.found
    assert result.missing_parts == ["Saturday £300"]


def test_split_snippet_parts_uses_both_ellipsis_styles() -> None:
    assert split_snippet_parts("a ... b \u2026 c") == ["a", "b", "c"]
    assert split_snippet_parts("no ellipsis here") == ["no ellipsis here"]


def test_normalise_text_collapses_whitespace_and_case() -> None:
    assert normalise_text("  A\u00a0 B \n C ") == "a b c"


def test_apply_snippet_check_downgrades_unknown_snippet() -> None:
    room = Room(
        id="example-room",
        authority_id="example-borough",
        room_name="The Oak Room",
        capacity_total=90,
        capacity_source_snippet="The Oak Room seats 90 guests.",  # not on the page
        source_url="https://www.example.gov.uk/rooms",
        source_snippet="The Oak Room seats 60 guests.",
        fetched_at=datetime(2026, 4, 2, tzinfo=UTC),
        meta={"extraction_confidence": ExtractionConfidence.HIGH, "extraction_model": "test-model"},
    )
    results = apply_snippet_check(room, PAGE)
    assert len(results) == 2
    assert room.meta.extraction_confidence is ExtractionConfidence.LOW


def test_apply_snippet_check_keeps_confidence_when_snippets_match() -> None:
    fee = FeeEntry(
        id="example-room-mon-thu",
        room_id="example-room",
        day_type="Monday to Thursday",
        amount_gbp="180",
        valid_from=date(2025, 4, 1),
        source_url="https://www.example.gov.uk/fees",
        source_snippet="Monday to Thursday £180",
        fetched_at=datetime(2026, 4, 2, tzinfo=UTC),
        meta={"extraction_confidence": ExtractionConfidence.HIGH},
    )
    apply_snippet_check(fee, PAGE)
    assert fee.meta.extraction_confidence is ExtractionConfidence.HIGH


def test_apply_snippet_check_never_touches_verified_records() -> None:
    room = Room(
        id="example-room",
        authority_id="example-borough",
        room_name="The Oak Room",
        source_url="https://www.example.gov.uk/rooms",
        source_snippet="not on the page at all",
        fetched_at=datetime(2026, 4, 2, tzinfo=UTC),
        meta={
            "status": RecordStatus.VERIFIED,
            "verified_by": "reviewer",
            "verified_at": datetime(2026, 4, 3, tzinfo=UTC),
            "extraction_confidence": ExtractionConfidence.HIGH,
        },
    )
    apply_snippet_check(room, PAGE)
    assert room.meta.extraction_confidence is ExtractionConfidence.HIGH
    assert room.meta.status is RecordStatus.VERIFIED


def test_apply_snippet_check_rejects_non_extracted_records() -> None:
    with pytest.raises(TypeError):
        apply_snippet_check(object(), PAGE)


def test_a_faithful_summary_with_the_pages_figures_is_accepted() -> None:
    page = "Monday to Thursday | £1,040.00 | Friday | £1,130.00 | Langtons Hall holds 90"
    result = check_snippet("Langtons Hall: Mon-Thu £1040; Friday £1,130", page)
    assert result.found
    assert result.method is MatchMethod.SUMMARY
    assert not result.is_low_confidence


def test_a_summary_with_a_figure_not_on_the_page_is_rejected() -> None:
    page = "Monday to Thursday | £1,040.00 | Friday | £1,130.00"
    assert not check_snippet("Mon-Thu £1040; Friday £1,150", page).found


def test_a_summary_mostly_in_other_words_is_rejected() -> None:
    page = "The Oak Room seats 60 guests."
    assert not check_snippet("Garden marquee for 60 people outdoors", page).found
