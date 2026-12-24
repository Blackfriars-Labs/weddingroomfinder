"""Tests for Phase 3: HTML/PDF preparation, model contract, validation, output."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from londonrooms.cli import app
from londonrooms.config import Settings
from londonrooms.extraction import (
    TOOL_NAME,
    AnthropicPageExtractor,
    AuthorityExtraction,
    ExtractedApprovedVenueFee,
    ExtractedBookingTerms,
    ExtractedFee,
    ExtractedNotice,
    ExtractedRoom,
    ExtractionError,
    ExtractionResult,
    ExtractionUsage,
    ImageCandidate,
    PageDocument,
    PageExtraction,
    decode_body,
    document_from_snapshot,
    extract_image_candidates,
    extract_registry,
    extraction_payload,
    html_to_text,
    is_pdf_snapshot,
    merge_page,
    slugify,
    user_prompt,
)
from londonrooms.models import Authority, ExtractionConfidence, RecordStatus, ValidityBasis
from londonrooms.registry import Registry, UrlKind
from londonrooms.snapshots import SnapshotMeta, SnapshotStore, snapshot_filename

FIXED = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
PAGE_TEXT = (
    "The Rose Room seats 60 guests.\n"
    "The Orchid Room seats 20 guests.\n"
    "Ceremony fees from 1 April 2026 to 31 March 2027.\n"
    "Monday to Thursday £180. Friday £220.\n"
    "A £50 deposit is required to secure your booking.\n"
    "Your notice must say The Rose Room, Test Town Hall.\n"
)


def _document(
    text: str = PAGE_TEXT,
    url: str = "https://example.org/fees",
    images: list[ImageCandidate] | None = None,
) -> PageDocument:
    return PageDocument(
        authority_id="test-council",
        authority_name="Test Council",
        kind=UrlKind.FEES_PAGE,
        url=url,
        fetched_at=FIXED,
        text=text,
        images=images or [],
    )


def _page() -> PageExtraction:
    return PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Rose Room",
                capacity_total=60,
                capacity_source_snippet="The Rose Room seats 60 guests.",
                step_free_access=True,
                source_snippet="The Rose Room seats 60 guests.",
            ),
            ExtractedRoom(
                room_name="The Orchid Room",
                capacity_total=20,
                source_snippet="The Orchid Room seats 20 guests.",
            ),
        ],
        fees=[
            ExtractedFee(
                room_name="The Rose Room",
                day_type="Monday to Thursday",
                day_type_normalised=["monday", "tuesday", "wednesday", "thursday"],
                amount_gbp="180.00",
                valid_from="2026-04-01",
                valid_to="2027-03-31",
                source_snippet="Monday to Thursday £180.",
            ),
            ExtractedFee(
                room_name="The Orchid Room",
                day_type="Friday",
                amount_gbp="220.00",
                valid_from="2026-04-01",
                source_snippet="Friday £220.",
            ),
        ],
        booking_terms=ExtractedBookingTerms(
            deposit_gbp_or_pct="£50",
            source_snippet="A £50 deposit is required to secure your booking.",
        ),
        notice_guidance=[
            ExtractedNotice(
                room_name="The Rose Room",
                exact_venue_wording_required="The Rose Room, Test Town Hall",
                source_snippet="Your notice must say The Rose Room, Test Town Hall.",
            )
        ],
    )


def _result() -> AuthorityExtraction:
    return AuthorityExtraction(authority_id="test-council", extracted_at=FIXED, model="test-model")


# --------------------------------------------------------------------------- #
# Text preparation
# --------------------------------------------------------------------------- #


def test_html_to_text_drops_scripts_navigation_and_buttons() -> None:
    html = """
    <html><head><script>bad()</script><style>.x{display:none}</style></head>
    <body>
      <nav>Menu</nav>
      <h1>Ceremony fees</h1>
      <table><tr><td>Monday</td><td>£180</td></tr></table>
      <button>Book now</button>
    </body></html>
    """
    text = html_to_text(html)
    assert "bad()" not in text
    assert "display:none" not in text
    assert "Menu" not in text
    assert "Book now" not in text
    assert "Ceremony fees" in text
    assert "Monday\t£180" in text


def test_decode_body_falls_back_to_windows_1252() -> None:
    assert decode_body("£180".encode("windows-1252")) == "£180"
    assert decode_body("£180".encode()) == "£180"


def test_extract_image_candidates_resolves_relative_urls_and_dedupes() -> None:
    html = """
    <html><body>
      <img src="/images/rose-room.jpg" alt="The Rose Room">
      <img src="https://cdn.example.org/orchid.jpg">
      <img src="/images/rose-room.jpg" alt="duplicate">
    </body></html>
    """
    candidates = extract_image_candidates(html, "https://example.org/rooms/page")
    assert candidates == [
        ImageCandidate(url="https://example.org/images/rose-room.jpg", alt="The Rose Room"),
        ImageCandidate(url="https://cdn.example.org/orchid.jpg", alt=None),
    ]


def test_extract_image_candidates_skips_data_uris_and_missing_src() -> None:
    html = """
    <html><body>
      <img src="data:image/png;base64,aGVsbG8=">
      <img>
      <img src="/real.jpg">
    </body></html>
    """
    candidates = extract_image_candidates(html, "https://example.org")
    assert [c.url for c in candidates] == ["https://example.org/real.jpg"]


def test_extract_image_candidates_respects_limit() -> None:
    html = "<html><body>" + "".join(f'<img src="/img{i}.jpg">' for i in range(5)) + "</body></html>"
    candidates = extract_image_candidates(html, "https://example.org", limit=3)
    assert len(candidates) == 3


def _meta(
    *,
    url: str = "https://example.org/fees",
    kind: UrlKind = UrlKind.FEES_PAGE,
    content_type: str = "text/html",
    relative_path: str | None = "test-council/2026-11-07/fees.html",
    needs_manual_handling: bool = False,
    manual_reason: str | None = None,
) -> SnapshotMeta:
    return SnapshotMeta(
        authority_id="test-council",
        kind=kind,
        url=url,
        final_url=url,
        fetched_at=FIXED.isoformat(),
        status_code=200,
        content_type=content_type,
        sha256="abc",
        size_bytes=10,
        relative_path=relative_path,
        ok=True,
        error=None,
        blocked_by_robots=False,
        blocked_by_bot_protection=False,
        needs_manual_handling=needs_manual_handling,
        manual_reason=manual_reason,
    )


def test_document_from_snapshot_reads_html(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    body = raw / "test-council" / "2026-11-07" / "fees.html"
    body.parent.mkdir(parents=True)
    body.write_text(PAGE_TEXT, encoding="utf-8")

    document = document_from_snapshot(SnapshotStore(raw), _meta(), authority_name="Test Council")
    assert document.authority_id == "test-council"
    assert document.authority_name == "Test Council"
    assert document.kind is UrlKind.FEES_PAGE
    assert document.url == "https://example.org/fees"
    assert "The Rose Room" in document.text
    assert document.snapshot_path == "test-council/2026-11-07/fees.html"
    assert document.images == []


def test_document_from_snapshot_collects_images_for_html(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    body = raw / "test-council" / "2026-11-07" / "fees.html"
    body.parent.mkdir(parents=True)
    body.write_text(
        "<html><body><p>The Rose Room seats 60 guests.</p>"
        '<img src="/rose-room.jpg" alt="The Rose Room"></body></html>',
        encoding="utf-8",
    )

    document = document_from_snapshot(SnapshotStore(raw), _meta(), authority_name="Test Council")
    assert document.images == [
        ImageCandidate(url="https://example.org/rose-room.jpg", alt="The Rose Room")
    ]


def test_document_from_snapshot_rejects_missing_and_unsupported_bodies(
    tmp_path: Path,
) -> None:
    store = SnapshotStore(tmp_path / "raw")
    with pytest.raises(ExtractionError, match="no snapshot body"):
        document_from_snapshot(store, _meta(relative_path=None), authority_name="Test Council")

    unsupported = _meta(content_type="application/zip")
    body = tmp_path / "raw" / "test-council" / "2026-11-07" / "fees.html"
    body.parent.mkdir(parents=True)
    body.write_bytes(b"PK")
    with pytest.raises(ExtractionError, match="unsupported snapshot content type"):
        document_from_snapshot(store, unsupported, authority_name="Test Council")


def test_document_from_snapshot_reads_pdf_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = tmp_path / "raw"
    body = raw / "test-council" / "2026-11-07" / "fees.pdf"
    body.parent.mkdir(parents=True)
    body.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr("londonrooms.extraction.pdf_to_text", lambda _body: "PDF fee text")

    document = document_from_snapshot(
        SnapshotStore(raw),
        _meta(content_type="application/pdf", relative_path="test-council/2026-11-07/fees.pdf"),
        authority_name="Test Council",
    )
    assert document.text == "PDF fee text"
    assert is_pdf_snapshot(_meta(content_type="application/pdf"))


# --------------------------------------------------------------------------- #
# Anthropic call contract
# --------------------------------------------------------------------------- #


class _FakeMessages:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.response


class _FakeClient:
    def __init__(self, response: Any) -> None:
        self.messages = _FakeMessages(response)


def _fake_message(payload: dict[str, Any] | None, *, input_tokens: int = 12) -> Any:
    content = []
    if payload is not None:
        content.append(SimpleNamespace(type="tool_use", name=TOOL_NAME, input=payload))
    return SimpleNamespace(
        content=content,
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=34),
    )


def test_anthropic_extractor_forces_the_tool_and_reads_usage() -> None:
    payload = _page().model_dump(mode="json")
    fake = _FakeClient(_fake_message(payload))
    settings = Settings(
        _env_file=None,
        anthropic_api_key=None,
        extraction_model="test-model",
        extraction_max_tokens=1234,
    )
    extractor = AnthropicPageExtractor(settings, client=fake)  # type: ignore[arg-type]

    result = extractor.extract(_document())

    assert result.page.rooms[0].room_name == "The Rose Room"
    assert result.usage == ExtractionUsage(input_tokens=12, output_tokens=34)
    assert fake.messages.kwargs["model"] == "test-model"
    assert fake.messages.kwargs["max_tokens"] == 1234
    assert fake.messages.kwargs["tool_choice"] == {"type": "tool", "name": TOOL_NAME}
    assert fake.messages.kwargs["tools"][0]["name"] == TOOL_NAME
    assert "Only extract facts explicitly stated" in fake.messages.kwargs["system"]


def test_money_fields_tolerate_currency_symbols_and_commas() -> None:
    fee = ExtractedFee(
        amount_gbp="£1,234.50",
        certificate_fee_gbp="£12.50",
        source_snippet="£1,234.50",
    )
    terms = ExtractedBookingTerms(
        amendment_fee_gbp="£30.00",
        source_snippet="£30.00",
    )
    assert fee.amount_gbp == Decimal("1234.50")
    assert fee.certificate_fee_gbp == Decimal("12.50")
    assert terms.amendment_fee_gbp == Decimal("30.00")


def test_anthropic_extractor_requires_a_key_without_a_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    settings = Settings(_env_file=None, anthropic_api_key=None)
    with pytest.raises(ExtractionError, match="ANTHROPIC_API_KEY is not configured"):
        AnthropicPageExtractor(settings)


def test_anthropic_extractor_rejects_a_missing_or_invalid_tool_call() -> None:
    settings = Settings(_env_file=None, anthropic_api_key=None)
    missing = AnthropicPageExtractor(
        settings,
        client=_FakeClient(_fake_message(None)),  # type: ignore[arg-type]
    )
    with pytest.raises(ExtractionError, match="did not return"):
        missing.extract(_document())

    invalid = AnthropicPageExtractor(
        settings,
        client=_FakeClient(_fake_message({"rooms": "not-a-list"})),  # type: ignore[arg-type]
    )
    with pytest.raises(ExtractionError, match="invalid payload"):
        invalid.extract(_document())


def test_anthropic_extractor_truncates_the_page() -> None:
    payload = _page().model_dump(mode="json")
    fake = _FakeClient(_fake_message(payload))
    settings = Settings(
        _env_file=None,
        anthropic_api_key=None,
        extraction_max_page_chars=1_000,
    )
    extractor = AnthropicPageExtractor(settings, client=fake)  # type: ignore[arg-type]
    document = _document("x" * 2_000)
    result = extractor.extract(document)
    prompt = fake.messages.kwargs["messages"][0]["content"]
    assert result.truncated
    assert "x" * 1_000 in prompt
    assert "x" * 1_001 not in prompt


# --------------------------------------------------------------------------- #
# Validation and record building
# --------------------------------------------------------------------------- #


def test_merge_page_builds_linked_records_with_provenance() -> None:
    result = _result()
    merge_page(result, _document(), _page())

    assert len(result.rooms) == 2
    assert len(result.fees) == 2
    assert len(result.booking_terms) == 1
    assert len(result.notice_guidance) == 1
    assert result.pages_extracted == 1

    rose = next(room for room in result.rooms if room.room_name == "The Rose Room")
    assert rose.id == "test-council-room-the-rose-room"
    assert rose.meta.status is RecordStatus.UNVERIFIED
    assert rose.meta.extraction_model == "test-model"
    assert rose.meta.extraction_confidence is ExtractionConfidence.MEDIUM
    assert str(rose.source_url) == "https://example.org/fees"
    assert rose.fetched_at == FIXED

    monday = next(fee for fee in result.fees if fee.day_type == "Monday to Thursday")
    assert monday.room_id == rose.id
    assert str(monday.amount_gbp) == "180.00"
    assert monday.valid_from.isoformat() == "2026-04-01"
    assert monday.day_type_normalised == [
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
    ]

    assert result.booking_terms[0].authority_id == "test-council"
    assert result.notice_guidance[0].room_id == rose.id

    payload = extraction_payload(result)
    assert json.loads(json.dumps(payload))["fees"][0]["amount_gbp"] == "180.00"
    assert payload["failed_pages"] == []


def test_room_image_url_is_kept_when_it_matches_a_page_image() -> None:
    page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Rose Room",
                image_url="https://example.org/images/rose-room.jpg",
                source_snippet="The Rose Room seats 60 guests.",
            )
        ],
    )
    document = _document(
        images=[ImageCandidate(url="https://example.org/images/rose-room.jpg", alt="Rose Room")]
    )
    result = _result()

    merge_page(result, document, page)

    assert len(result.rooms) == 1
    assert str(result.rooms[0].image_url) == "https://example.org/images/rose-room.jpg"
    assert not any("image_url" in warning for warning in result.warnings)


def test_room_image_url_with_a_space_and_curly_apostrophe_is_kept() -> None:
    # The stored URL is percent-encoded ("%20", "%E2%80%99"); the page's <img> URL is not.
    raw = "https://cdn.example.org/media/The Queen’s Room.jpg"
    page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Queen's Room",
                image_url=raw,
                source_snippet="The Queen's Room seats 34 guests.",
            )
        ],
    )
    document = _document(images=[ImageCandidate(url=raw, alt="Image: Queen's Room")])
    result = _result()

    merge_page(result, document, page)

    assert result.rooms[0].image_url is not None
    assert not any("image_url" in warning for warning in result.warnings)


def test_room_image_url_is_dropped_when_not_among_page_images() -> None:
    page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Rose Room",
                image_url="https://example.org/images/wrong-room.jpg",
                source_snippet="The Rose Room seats 60 guests.",
            )
        ],
    )
    document = _document(
        images=[ImageCandidate(url="https://example.org/images/rose-room.jpg", alt=None)]
    )
    result = _result()

    merge_page(result, document, page)

    assert len(result.rooms) == 1
    assert result.rooms[0].image_url is None
    assert any("image_url" in warning and "dropped" in warning for warning in result.warnings)


def test_room_without_image_url_is_unaffected_by_page_images() -> None:
    page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Rose Room", source_snippet="The Rose Room seats 60 guests."
            )
        ],
    )
    document = _document(images=[ImageCandidate(url="https://example.org/logo.png", alt=None)])
    result = _result()

    merge_page(result, document, page)

    assert result.rooms[0].image_url is None
    assert result.warnings == []


def test_user_prompt_includes_images_block_only_when_present() -> None:
    with_images = _document(images=[ImageCandidate(url="https://example.org/a.jpg", alt="A room")])
    prompt = user_prompt(with_images, with_images.text)
    assert "Images on this page:" in prompt
    assert "https://example.org/a.jpg" in prompt
    assert 'alt text: "A room"' in prompt

    without_images = _document()
    prompt_without = user_prompt(without_images, without_images.text)
    assert "Images on this page:" not in prompt_without


def test_fee_with_an_unambiguous_fee_year_is_kept_and_derived() -> None:
    page = PageExtraction(
        rooms=[ExtractedRoom(room_name="The Rose Room", source_snippet="The Rose Room")],
        fees=[
            ExtractedFee(
                room_name="The Rose Room",
                day_type="Monday",
                amount_gbp="180.00",
                validity_text="2026-27",
                source_snippet="Monday £180 (2026-27)",
            )
        ],
    )
    document = _document("The Rose Room\nMonday £180 (2026-27)")
    result = _result()

    merge_page(result, document, page)

    assert len(result.fees) == 1
    fee = result.fees[0]
    assert fee.valid_from.isoformat() == "2026-04-01"
    assert fee.valid_to.isoformat() == "2027-03-31"
    assert fee.validity_basis == ValidityBasis.FEE_YEAR
    assert fee.validity_text == "2026-27"
    assert any("derived from fee year wording" in warning for warning in result.warnings)


def test_two_fee_years_with_the_same_amount_are_not_treated_as_duplicates() -> None:
    """Regression: the fee id must depend on the derived valid_from, not the
    (always-null) draft.valid_from, or two fee-year rows with an identical
    amount collide and the second is silently dropped as a duplicate."""
    page = PageExtraction(
        rooms=[ExtractedRoom(room_name="The Rose Room", source_snippet="The Rose Room")],
        fees=[
            ExtractedFee(
                room_name="The Rose Room",
                day_type="Saturday",
                amount_gbp="180.00",
                validity_text="2026-27",
                source_snippet="Saturday £180 (2026-27)",
            ),
            ExtractedFee(
                room_name="The Rose Room",
                day_type="Saturday",
                amount_gbp="180.00",
                validity_text="2027-28",
                source_snippet="Saturday £180 (2027-28)",
            ),
        ],
    )
    document = _document("The Rose Room\nSaturday £180 (2026-27)\nSaturday £180 (2027-28)")
    result = _result()

    merge_page(result, document, page)

    assert len(result.fees) == 2
    assert {fee.valid_from.isoformat() for fee in result.fees} == {"2026-04-01", "2027-04-01"}
    assert not any("duplicate" in warning for warning in result.warnings)


def test_fee_with_ambiguous_wording_is_kept_as_verified_with_a_warning() -> None:
    page = PageExtraction(
        rooms=[ExtractedRoom(room_name="The Rose Room", source_snippet="The Rose Room")],
        fees=[
            ExtractedFee(
                room_name="The Rose Room",
                day_type="Monday",
                amount_gbp="180.00",
                validity_text="2026-27 and 2027-28",
                source_snippet="Monday £180 (2026-27 and 2027-28)",
            )
        ],
    )
    document = _document("The Rose Room\nMonday £180 (2026-27 and 2027-28)")
    result = _result()

    merge_page(result, document, page, now=FIXED.date())

    assert len(result.fees) == 1
    assert result.fees[0].validity_basis is ValidityBasis.AS_VERIFIED
    assert result.fees[0].valid_from == FIXED.date()
    assert result.fees[0].valid_to is None
    assert any("no validity date" in warning for warning in result.warnings)


def test_certificate_fee_without_dates_is_kept_as_verified() -> None:
    page = PageExtraction(
        rooms=[ExtractedRoom(room_name="The Rose Room", source_snippet="The Rose Room")],
        fees=[
            ExtractedFee(
                room_name="The Rose Room",
                certificate_fee_gbp="12.50",
                source_snippet="Certificate £12.50",
            )
        ],
    )
    result = _result()
    merge_page(result, _document("The Rose Room\nCertificate £12.50"), page, now=FIXED.date())
    assert len(result.fees) == 1
    assert result.fees[0].validity_basis is ValidityBasis.AS_VERIFIED
    assert result.fees[0].valid_from == FIXED.date()
    assert any("no validity date" in warning for warning in result.warnings)


def test_amendment_fee_without_dates_is_kept_as_verified() -> None:
    page = PageExtraction(
        booking_terms=ExtractedBookingTerms(
            amendment_fee_gbp="30.00",
            deposit_gbp_or_pct="£50",
            source_snippet="A £50 deposit and a £30 amendment fee apply.",
        )
    )
    result = _result()
    merge_page(
        result,
        _document("A £50 deposit and a £30 amendment fee apply."),
        page,
        now=FIXED.date(),
    )

    assert len(result.booking_terms) == 1
    assert result.booking_terms[0].amendment_fee_gbp == Decimal("30.00")
    assert result.booking_terms[0].validity_basis is ValidityBasis.AS_VERIFIED
    assert result.booking_terms[0].valid_from == FIXED.date()
    assert result.booking_terms[0].deposit_gbp_or_pct == "£50"
    assert any("no validity date" in warning for warning in result.warnings)


def test_amendment_fee_with_an_unambiguous_fee_year_is_kept_and_derived() -> None:
    page = PageExtraction(
        booking_terms=ExtractedBookingTerms(
            amendment_fee_gbp="30.00",
            deposit_gbp_or_pct="£50",
            validity_text="2026-27",
            source_snippet="A £50 deposit and a £30 amendment fee apply (2026-27).",
        )
    )
    result = _result()
    merge_page(
        result,
        _document("A £50 deposit and a £30 amendment fee apply (2026-27)."),
        page,
    )

    assert len(result.booking_terms) == 1
    terms = result.booking_terms[0]
    assert str(terms.amendment_fee_gbp) == "30.00"
    assert terms.valid_from.isoformat() == "2026-04-01"
    assert terms.valid_to.isoformat() == "2027-03-31"
    assert terms.validity_basis == ValidityBasis.FEE_YEAR
    assert terms.validity_text == "2026-27"
    assert any("derived from fee year wording" in warning for warning in result.warnings)


def test_a_fee_reference_can_create_a_minimal_room() -> None:
    page = PageExtraction(
        fees=[
            ExtractedFee(
                room_name="The Cedar Room",
                day_type="Saturday",
                amount_gbp="300.00",
                valid_from="2026-04-01",
                source_snippet="The Cedar Room on Saturday is £300 from 1 April 2026.",
            )
        ]
    )
    result = _result()
    merge_page(
        result,
        _document("The Cedar Room on Saturday is £300 from 1 April 2026."),
        page,
    )

    assert len(result.rooms) == 1
    assert result.rooms[0].room_name == "The Cedar Room"
    assert result.rooms[0].capacity_total is None
    assert result.fees[0].room_id == result.rooms[0].id
    assert any("minimal room record" in warning for warning in result.warnings)


def test_a_more_complete_room_record_replaces_a_stub() -> None:
    result = _result()
    stub_page = PageExtraction(
        fees=[
            ExtractedFee(
                room_name="The Cedar Room",
                day_type="Saturday",
                amount_gbp="300.00",
                valid_from="2026-04-01",
                source_snippet="The Cedar Room on Saturday is £300 from 1 April 2026.",
            )
        ]
    )
    merge_page(
        result,
        _document("The Cedar Room on Saturday is £300 from 1 April 2026."),
        stub_page,
    )
    assert len(result.rooms) == 1
    assert result.rooms[0].capacity_total is None

    detailed_page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Cedar Room",
                capacity_total=80,
                step_free_access=True,
                source_snippet="The Cedar Room seats 80 guests and has step-free access.",
            )
        ]
    )
    merge_page(
        result,
        _document("The Cedar Room seats 80 guests and has step-free access."),
        detailed_page,
    )

    assert len(result.rooms) == 1
    assert result.rooms[0].capacity_total == 80
    assert result.rooms[0].step_free_access is True
    assert any("enriched with fields" in warning for warning in result.warnings)


def test_a_second_page_fills_fields_the_first_page_left_null_without_losing_either() -> None:
    result = _result()
    fees_page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Cedar Room",
                capacity_total=80,
                source_snippet="The Cedar Room seats 80 guests.",
            )
        ]
    )
    merge_page(result, _document("The Cedar Room seats 80 guests."), fees_page)

    address_page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Cedar Room",
                address="1 Example Street",
                postcode="EX1 2AB",
                source_snippet="Find us at 1 Example Street, EX1 2AB.",
            )
        ]
    )
    merge_page(
        result,
        _document("Find us at 1 Example Street, EX1 2AB.", url="https://example.org/contact"),
        address_page,
    )

    assert len(result.rooms) == 1
    room = result.rooms[0]
    assert room.capacity_total == 80
    assert room.address == "1 Example Street"
    assert room.postcode == "EX1 2AB"
    assert any("enriched with fields" in warning for warning in result.warnings)


def test_a_conflicting_field_from_a_second_page_is_kept_as_the_first_value_with_a_warning() -> None:
    result = _result()
    first_page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Cedar Room",
                capacity_total=80,
                source_snippet="The Cedar Room seats 80 guests.",
            )
        ]
    )
    merge_page(result, _document("The Cedar Room seats 80 guests."), first_page)

    conflicting_page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Cedar Room",
                capacity_total=90,
                source_snippet="The Cedar Room seats 90 guests.",
            )
        ]
    )
    merge_page(
        result,
        _document("The Cedar Room seats 90 guests.", url="https://example.org/other"),
        conflicting_page,
    )

    assert len(result.rooms) == 1
    assert result.rooms[0].capacity_total == 80
    assert any(
        "capacity_total" in warning and "differs between" in warning for warning in result.warnings
    )


def test_snippet_mismatch_downgrades_confidence() -> None:
    page = PageExtraction(
        rooms=[
            ExtractedRoom(
                room_name="The Rose Room",
                capacity_total=60,
                source_snippet="The Rose Room has space for sixty people.",
            )
        ]
    )
    result = _result()
    merge_page(result, _document("The Rose Room seats 60 guests."), page)

    assert len(result.rooms) == 1
    assert result.rooms[0].meta.extraction_confidence is ExtractionConfidence.LOW
    assert any("confidence downgraded" in warning for warning in result.warnings)


def test_invalid_record_is_dropped_without_stopping_the_page() -> None:
    page = PageExtraction(
        rooms=[ExtractedRoom(room_name="The Rose Room", source_snippet="The Rose Room")],
        fees=[
            ExtractedFee(
                room_name="The Rose Room",
                day_type="Monday",
                amount_gbp="-1.00",
                valid_from="2026-04-01",
                source_snippet="Monday -£1",
            )
        ],
    )
    result = _result()
    merge_page(result, _document("The Rose Room\nMonday -£1"), page)
    assert len(result.rooms) == 1
    assert result.fees == []
    assert any("rejected" in warning for warning in result.warnings)


def test_slugify_is_stable_valid_and_bounded() -> None:
    assert slugify("The Rose Room") == "the-rose-room"
    assert slugify("a") == "a-x"
    long = slugify("x" * 500, max_length=120)
    assert len(long) <= 120
    assert long == slugify("x" * 500, max_length=120)


# --------------------------------------------------------------------------- #
# Orchestration and output
# --------------------------------------------------------------------------- #


class _FakeExtractor:
    def __init__(self, pages: dict[str, PageExtraction]) -> None:
        self.pages = pages
        self.calls: list[PageDocument] = []

    def extract(self, document: PageDocument) -> ExtractionResult:
        self.calls.append(document)
        return ExtractionResult(
            page=self.pages[document.url],
            usage=ExtractionUsage(input_tokens=10, output_tokens=5),
        )


def _registry() -> Registry:
    return Registry(
        [
            Authority(
                id="test-council",
                name="Test Council",
                fees_page_urls=["https://example.org/fees"],
                booking_page_urls=["https://example.org/book"],
            )
        ]
    )


def _write_snapshot(
    raw: Path,
    *,
    url: str,
    kind: UrlKind,
    body: str = PAGE_TEXT,
    content_type: str = "text/html",
    needs_manual_handling: bool = False,
    manual_reason: str | None = None,
) -> SnapshotMeta:
    day = FIXED.date().isoformat()
    directory = raw / "test-council" / day
    directory.mkdir(parents=True, exist_ok=True)
    name = snapshot_filename(kind, url, content_type)
    encoded = body.encode("utf-8")
    (directory / name).write_bytes(encoded)
    meta = SnapshotMeta(
        authority_id="test-council",
        kind=kind,
        url=url,
        final_url=url,
        fetched_at=FIXED.isoformat(),
        status_code=200,
        content_type=content_type,
        sha256=hashlib.sha256(encoded).hexdigest(),
        size_bytes=len(encoded),
        relative_path=f"test-council/{day}/{name}",
        ok=True,
        error=None,
        blocked_by_robots=False,
        blocked_by_bot_protection=False,
        needs_manual_handling=needs_manual_handling,
        manual_reason=manual_reason,
    )
    payload = asdict(meta) | {"kind": kind.value}
    (directory / f"{name}.meta.json").write_text(json.dumps(payload), encoding="utf-8")
    return meta


def test_extract_registry_writes_one_json_per_authority(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _write_snapshot(raw, url="https://example.org/fees", kind=UrlKind.FEES_PAGE)
    _write_snapshot(raw, url="https://example.org/book", kind=UrlKind.BOOKING_PAGE, body=PAGE_TEXT)
    pages = {
        "https://example.org/fees": _page(),
        "https://example.org/book": PageExtraction(),
    }
    extractor = _FakeExtractor(pages)
    out_dir = tmp_path / "extracted"

    results = extract_registry(
        _registry(),
        settings=Settings(_env_file=None),
        extractor=extractor,
        store=SnapshotStore(raw),
        out_dir=out_dir,
        now=FIXED,
    )

    assert len(results) == 1
    assert len(extractor.calls) == 2
    assert results[0].usage == ExtractionUsage(input_tokens=20, output_tokens=10)
    payload = json.loads((out_dir / "test-council.json").read_text(encoding="utf-8"))
    assert payload["authority_id"] == "test-council"
    assert payload["pages_extracted"] == 2
    assert len(payload["rooms"]) == 2
    assert len(payload["fees"]) == 2
    assert payload["snapshots"][0]["kind"] == "fees_page"


def test_extract_registry_skips_existing_output_unless_forced(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _write_snapshot(raw, url="https://example.org/fees", kind=UrlKind.FEES_PAGE)
    _write_snapshot(raw, url="https://example.org/book", kind=UrlKind.BOOKING_PAGE)
    pages = {
        "https://example.org/fees": _page(),
        "https://example.org/book": PageExtraction(),
    }
    extractor = _FakeExtractor(pages)
    out_dir = tmp_path / "extracted"
    settings = Settings(_env_file=None)

    first = extract_registry(
        _registry(),
        settings=settings,
        extractor=extractor,
        store=SnapshotStore(raw),
        out_dir=out_dir,
        now=FIXED,
    )
    assert not first[0].skipped
    assert len(extractor.calls) == 2

    second = extract_registry(
        _registry(),
        settings=settings,
        extractor=extractor,
        store=SnapshotStore(raw),
        out_dir=out_dir,
        now=FIXED,
    )
    assert second[0].skipped
    assert len(extractor.calls) == 2

    extract_registry(
        _registry(),
        settings=settings,
        extractor=extractor,
        store=SnapshotStore(raw),
        out_dir=out_dir,
        force=True,
        now=FIXED,
    )
    assert len(extractor.calls) == 4


def test_extract_registry_deduplicates_a_url_listed_under_two_kinds(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _write_snapshot(raw, url="https://example.org/fees", kind=UrlKind.FEES_PAGE)
    registry = Registry(
        [
            Authority(
                id="test-council",
                name="Test Council",
                registration_service_url="https://example.org/fees",
                fees_page_urls=["https://example.org/fees"],
            )
        ]
    )
    extractor = _FakeExtractor({"https://example.org/fees": _page()})

    result = extract_registry(
        registry,
        settings=Settings(_env_file=None),
        extractor=extractor,
        store=SnapshotStore(raw),
        out_dir=tmp_path / "extracted",
        now=FIXED,
    )[0]

    assert len(extractor.calls) == 1
    assert result.pages_extracted == 1
    assert result.snapshots[0]["kind"] == "fees_page"


def test_extract_registry_skips_manual_pages_and_records_failures(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _write_snapshot(
        raw,
        url="https://example.org/fees",
        kind=UrlKind.FEES_PAGE,
        needs_manual_handling=True,
        manual_reason="JavaScript-rendered page",
    )
    _write_snapshot(raw, url="https://example.org/book", kind=UrlKind.BOOKING_PAGE)
    extractor = _FakeExtractor({"https://example.org/book": PageExtraction()})

    result = extract_registry(
        _registry(),
        settings=Settings(_env_file=None),
        extractor=extractor,
        store=SnapshotStore(raw),
        out_dir=tmp_path / "extracted",
        now=FIXED,
    )[0]

    assert len(extractor.calls) == 1
    assert any("JavaScript-rendered page" in warning for warning in result.warnings)
    assert result.pages_extracted == 1


def test_extract_registry_respects_the_page_limit(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _write_snapshot(raw, url="https://example.org/fees", kind=UrlKind.FEES_PAGE)
    _write_snapshot(raw, url="https://example.org/book", kind=UrlKind.BOOKING_PAGE)
    extractor = _FakeExtractor(
        {
            "https://example.org/fees": _page(),
            "https://example.org/book": PageExtraction(),
        }
    )

    result = extract_registry(
        _registry(),
        settings=Settings(_env_file=None),
        extractor=extractor,
        store=SnapshotStore(raw),
        out_dir=tmp_path / "extracted",
        limit=1,
        now=FIXED,
    )[0]

    assert len(extractor.calls) == 1
    assert result.pages_extracted == 1
    assert any("page limit reached" in warning for warning in result.warnings)


def test_extract_registry_records_an_api_failure_and_continues(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _write_snapshot(raw, url="https://example.org/fees", kind=UrlKind.FEES_PAGE)
    _write_snapshot(raw, url="https://example.org/book", kind=UrlKind.BOOKING_PAGE)

    class FailingExtractor:
        def extract(self, document: PageDocument) -> ExtractionResult:
            if document.url.endswith("/fees"):
                raise ExtractionError("boom")
            return ExtractionResult(page=PageExtraction())

    result = extract_registry(
        _registry(),
        settings=Settings(_env_file=None),
        extractor=FailingExtractor(),
        store=SnapshotStore(raw),
        out_dir=tmp_path / "extracted",
        now=FIXED,
    )[0]

    assert result.failed_pages == ["https://example.org/fees"]
    assert result.pages_extracted == 1
    assert any("boom" in warning for warning in result.warnings)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _write_one_authority_registry(tmp_path: Path) -> Path:
    path = tmp_path / "authorities.yaml"
    path.write_text(
        "- id: test-council\n"
        "  name: Test Council\n"
        "  fees_page_urls:\n"
        "    - https://example.org/fees\n",
        encoding="utf-8",
    )
    return path


def test_cli_extract_dry_run_does_not_need_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    raw = tmp_path / "raw"
    _write_snapshot(raw, url="https://example.org/fees", kind=UrlKind.FEES_PAGE)
    settings = Settings(_env_file=None, raw_dir=raw, extracted_dir=tmp_path / "extracted")
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    result = CliRunner().invoke(
        app,
        ["extract", "--path", str(registry_path), "--dry-run"],
    )
    assert result.exit_code == 0
    assert "would inspect" in result.output
    assert "extract" in result.output
    assert "ANTHROPIC_API_KEY" not in result.output


def test_cli_extract_falls_back_to_the_inbox_without_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no API key, extract reads Claude-Code-answered files instead (see test_inbox.py)."""
    registry_path = _write_one_authority_registry(tmp_path)
    settings = Settings(
        _env_file=None,
        anthropic_api_key=None,
        raw_dir=tmp_path / "raw",
        extracted_dir=tmp_path / "extracted",
        extract_inbox_dir=tmp_path / "inbox",
    )
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    result = CliRunner().invoke(app, ["extract", "--path", str(registry_path)])
    assert result.exit_code == 0
    assert "reading answers from" in result.output
    assert "inbox" in result.output


def test_cli_extract_summarises_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    settings = Settings(
        _env_file=None,
        anthropic_api_key="test-key",
        extracted_dir=tmp_path / "extracted",
    )
    result = _result()
    result.rooms = [ExtractedRoom(room_name="The Rose Room", source_snippet="The Rose Room")]
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)
    monkeypatch.setattr("londonrooms.cli.extract_registry", lambda *args, **kwargs: [result])

    outcome = CliRunner().invoke(
        app,
        ["extract", "--path", str(registry_path), "--out", str(tmp_path / "extracted")],
    )
    assert outcome.exit_code == 0
    assert "1 rooms" in outcome.output
    assert "tokens: 0 in, 0 out" in outcome.output


def test_cli_extract_rejects_an_unknown_authority(tmp_path: Path) -> None:
    registry_path = _write_one_authority_registry(tmp_path)
    result = CliRunner().invoke(
        app,
        ["extract", "--path", str(registry_path), "--authority", "nope", "--dry-run"],
    )
    assert result.exit_code == 1
    assert "unknown authority ids" in result.output


def test_approved_venue_fees_are_kept_off_the_rooms() -> None:
    text = (
        "We have many approved premises for civil ceremonies.\n"
        "Registrar attendance at an approved venue from 1 April 2026: "
        "Monday to Thursday £577.50. Sundays £765.50.\n"
        "Venue hire is arranged directly with the venue.\n"
    )
    page = PageExtraction(
        approved_venue_fees=[
            ExtractedApprovedVenueFee(
                day_type="Monday to Thursday",
                amount_gbp=Decimal("577.50"),
                valid_from="2026-04-01",
                source_snippet="Monday to Thursday £577.50",
            ),
            ExtractedApprovedVenueFee(
                day_type="Sundays",
                amount_gbp=Decimal("765.50"),
                source_snippet="Sundays £765.50",
            ),
        ]
    )
    result = _result()
    merge_page(result, _document(text=text), page, now=FIXED.date())

    assert result.rooms == [] and result.fees == []
    assert len(result.approved_venue_fees) == 2
    stated, undated = result.approved_venue_fees
    assert stated.authority_id == "test-council"
    assert stated.id.startswith("test-council-approved-venue-monday-to-thursday-")
    assert stated.validity_basis is ValidityBasis.STATED_DATE
    # No date on the page: same AS_VERIFIED rule as room fees, never left undated.
    assert undated.validity_basis is ValidityBasis.AS_VERIFIED
    assert undated.valid_from == FIXED.date()
    assert extraction_payload(result)["approved_venue_fees"][0]["amount_gbp"] == "577.50"


def test_prompt_tells_the_model_approved_premises_are_not_rooms() -> None:
    from londonrooms.extraction import SYSTEM_PROMPT, TOOL_DEFINITION

    assert "Never return them as a room" in SYSTEM_PROMPT
    assert "approved_venue_fees" in TOOL_DEFINITION["input_schema"]["properties"]


def test_html_to_text_keeps_a_page_wrapped_in_one_form() -> None:
    html = (
        "<html><body><form id='aspnetForm'><h1>Register office fees</h1>"
        "<p>Notice per person £46.50</p></form>"
        "<form><label>Search</label><input name='q'></form></body></html>"
    )
    text = html_to_text(html)
    assert "Notice per person £46.50" in text
    assert "Search" not in text
