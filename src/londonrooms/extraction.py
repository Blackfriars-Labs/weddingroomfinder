"""Phase 3: Anthropic extraction from stored snapshots.

The model returns a small, strict JSON payload per page. Nothing it returns is
trusted directly: drafts are converted to the domain models, record ids are
generated locally, every snippet is checked against the page text, and invalid
records are dropped with a warning. Output is always ``unverified``.

A fee amount is only kept when the page states an exact ``valid_from`` date, or
states an unambiguous two-year fee label (for example "2026-27") from which the
UK financial year can be derived without inventing anything (project rule 3).
Pages whose wording is ambiguous produce a warning and the fee is dropped.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Protocol
from urllib.parse import urljoin

import anthropic
from anthropic.types import ToolChoiceToolParam, ToolParam
from bs4 import BeautifulSoup
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

from londonrooms.config import Settings, get_settings
from londonrooms.fee_years import parse_fee_year
from londonrooms.models import (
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
from londonrooms.provenance import apply_snippet_check
from londonrooms.registry import Registry, UrlKind
from londonrooms.snapshots import SnapshotMeta, SnapshotStore, select_urls

TOOL_NAME = "emit_records"


# --------------------------------------------------------------------------- #
# Model contract
# --------------------------------------------------------------------------- #


def _clean_money(value: object) -> object:
    """Tolerate the model copying a currency symbol into a money field."""
    if isinstance(value, str):
        return value.replace("£", "").replace(",", "").strip()
    return value


CleanMoney = Annotated[Decimal, BeforeValidator(_clean_money)]


class _Draft(BaseModel):
    """Base for the drafts the model is allowed to return."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ExtractedRoom(_Draft):
    room_name: str
    building_name: str | None = None
    address: str | None = None
    postcode: str | None = None
    nearest_station: str | None = None
    capacity_total: int | None = Field(default=None, ge=0, le=10_000)
    capacity_source_snippet: str | None = None
    capacity_includes: str | None = None
    image_url: str | None = None
    is_simple_ceremony_room: bool | None = None
    step_free_access: bool | None = None
    music_allowed: bool | None = None
    readings_allowed: bool | None = None
    personal_vows_allowed: bool | None = None
    photography_rules: str | None = None
    ceremony_length_minutes: int | None = Field(default=None, ge=1, le=1_440)
    bookable_days: list[str] | None = None
    booking_method: str | None = None
    notes: str | None = None
    source_snippet: str


class ExtractedFee(_Draft):
    room_name: str | None = None
    day_type: str | None = None
    day_type_normalised: list[NormalisedDay] | None = None
    amount_gbp: CleanMoney | None = None
    time_band: str | None = None
    includes: str | None = None
    certificate_fee_gbp: CleanMoney | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    #: Verbatim period wording when the page gives a fee year or similar
    #: rather than exact dates. Stored on the record when it unambiguously
    #: resolves to a fee year; otherwise used only for the drop warning.
    validity_text: str | None = None
    source_snippet: str


class ExtractedBookingTerms(_Draft):
    deposit_gbp_or_pct: str | None = None
    balance_due_rule: str | None = None
    amendment_fee_gbp: CleanMoney | None = None
    cancellation_rules: str | None = None
    discount_schemes: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    validity_text: str | None = None
    source_snippet: str


class ExtractedNotice(_Draft):
    room_name: str | None = None
    exact_venue_wording_required: str | None = None
    source_snippet: str


class PageExtraction(_Draft):
    rooms: list[ExtractedRoom] = Field(default_factory=list)
    fees: list[ExtractedFee] = Field(default_factory=list)
    booking_terms: ExtractedBookingTerms | None = None
    notice_guidance: list[ExtractedNotice] = Field(default_factory=list)


TOOL_DEFINITION: ToolParam = {
    "name": TOOL_NAME,
    "description": (
        "Record every ceremony room, fee, booking term and notice wording "
        "explicitly stated on the page."
    ),
    "input_schema": PageExtraction.model_json_schema(),
}

TOOL_CHOICE: ToolChoiceToolParam = {"type": "tool", "name": TOOL_NAME}


SYSTEM_PROMPT = """You extract ceremony-room facts from one UK council web page \
for a comparison dataset.

Rules, in order of importance:
1. Only extract facts explicitly stated in the page text. Never infer, estimate, \
or fill a gap from general knowledge or from another council's practice.
2. Every record must carry a short verbatim source_snippet copied exactly from \
the page text. Do not paraphrase inside source_snippet. The snippet must support \
the record it is attached to. If capacity_total is stated, also copy the \
capacity sentence into capacity_source_snippet.
3. If a field is not stated, use null. Never turn "not stated" into false, 0, or \
an empty list.
4. A fee amount may only be returned when the page states exact dates for it. \
Put those dates in valid_from and valid_to (YYYY-MM-DD). If the page states only \
a fee year or wording such as "2026-27", put that wording in validity_text and \
leave valid_from/valid_to null; do not invent 1 April.
5. day_type is the council's own wording, verbatim. day_type_normalised may only \
be filled when the mapping is unambiguous (for example "Monday to Thursday"); \
otherwise leave it null.
6. room_name on a fee or notice must match exactly the room_name of a room you \
returned for this page, so the records can be linked.
7. Record notice wording verbatim only. Do not give legal advice or explain what \
the law requires.
8. Ignore navigation, cookie banners, search results, adverts, and services that \
are not marriage, civil partnership, or ceremony related.
9. A room's image_url may only be one of the URLs listed under "Images on this \
page" in the user message, copied exactly. Only set it when you are confident \
that image depicts that specific room (for example its alt text names the room, \
or it is the one photo clearly associated with that room's section of the page). \
Never set it from a logo, icon, unrelated photo, or a guess. Leave it null if \
no image is given or you are not sure.
10. Return the emit_records tool call and nothing else."""


# --------------------------------------------------------------------------- #
# Documents and extractor protocol
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ImageCandidate:
    """One <img> found on a page: an absolute URL and its alt text, if any."""

    url: str
    alt: str | None = None


@dataclass(frozen=True)
class PageDocument:
    """Clean text from one stored snapshot, ready for the model."""

    authority_id: str
    authority_name: str
    kind: UrlKind
    url: str
    fetched_at: datetime
    text: str
    snapshot_path: str | None = None
    images: list[ImageCandidate] = field(default_factory=list)


@dataclass(frozen=True)
class ExtractionUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class ExtractionResult:
    page: PageExtraction
    usage: ExtractionUsage = field(default_factory=ExtractionUsage)
    truncated: bool = False


class PageExtractor(Protocol):
    def extract(self, document: PageDocument) -> ExtractionResult: ...


class ExtractionError(RuntimeError):
    """Raised when a page cannot be turned into a validated extraction."""


class AnthropicPageExtractor:
    """Anthropic implementation of :class:`PageExtractor`."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        if client is None and not settings.anthropic_api_key:
            raise ExtractionError(
                "ANTHROPIC_API_KEY is not configured; add it to .env or the environment"
            )
        self._settings = settings
        self._client = client or anthropic.Anthropic(api_key=settings.anthropic_api_key)

    def extract(self, document: PageDocument) -> ExtractionResult:
        text = document.text[: self._settings.extraction_max_page_chars]
        try:
            message = self._client.messages.create(
                model=self._settings.extraction_model,
                max_tokens=self._settings.extraction_max_tokens,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_prompt(document, text)}],
                tools=[TOOL_DEFINITION],
                tool_choice=TOOL_CHOICE,
            )
        except anthropic.APIError as exc:  # pragma: no cover - network path
            raise ExtractionError(f"Anthropic API error: {exc}") from exc

        payload: Any = None
        for block in message.content:
            if (
                getattr(block, "type", None) == "tool_use"
                and getattr(block, "name", None) == TOOL_NAME
            ):
                payload = getattr(block, "input", None)
                break
        if payload is None:
            raise ExtractionError("the model did not return an emit_records tool call")

        try:
            page = PageExtraction.model_validate(payload)
        except ValidationError as exc:
            raise ExtractionError(f"the model returned an invalid payload: {exc}") from exc

        return ExtractionResult(
            page=page,
            usage=ExtractionUsage(
                input_tokens=message.usage.input_tokens,
                output_tokens=message.usage.output_tokens,
            ),
            truncated=len(document.text) > self._settings.extraction_max_page_chars,
        )


# --------------------------------------------------------------------------- #
# Text preparation
# --------------------------------------------------------------------------- #


def html_to_text(html: str) -> str:
    """Turn a council HTML page into readable text without scripts or navigation."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "form", "button"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    # Keep table rows intelligible: fee tables often put the day and the amount
    # in separate cells, and flattening them to unrelated lines loses the link.
    for row in reversed(soup.find_all("tr")):
        cells = [_table_cell_text(cell) for cell in row.find_all(["th", "td"], recursive=False)]
        cells = [cell for cell in cells if cell]
        if cells:
            # Tabs preserve the cell boundary for the model, and the snippet
            # checker treats them as whitespace, so a copied "Monday £180"
            # still matches the source text.
            row.replace_with("\n" + "\t".join(cells) + "\n")
    raw = soup.get_text("\n")
    lines: list[str] = []
    for line in raw.splitlines():
        cleaned = re.sub(r"[ \r\f\v]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def extract_image_candidates(html: str, base_url: str, *, limit: int = 40) -> list[ImageCandidate]:
    """Every distinct <img> on the page, resolved to an absolute URL, with its alt text.

    No filtering by size, class or position: a logo and a room photo look the
    same to this function. The model (or the person answering an extract-inbox
    request) decides which, if any, belongs to a given room — the same
    judgment call already made for text. ``_verify_image_url`` then checks
    that whatever is chosen actually came from this list.
    """
    soup = BeautifulSoup(html, "html.parser")
    candidates: list[ImageCandidate] = []
    seen: set[str] = set()
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src")
        if not src or not isinstance(src, str) or src.strip().lower().startswith("data:"):
            continue
        url = urljoin(base_url, src.strip())
        if url in seen:
            continue
        seen.add(url)
        alt_attr = img.get("alt")
        alt = alt_attr.strip() if isinstance(alt_attr, str) and alt_attr.strip() else None
        candidates.append(ImageCandidate(url=url, alt=alt))
        if len(candidates) >= limit:
            break
    return candidates


def _table_cell_text(cell: Any) -> str:
    lines = [
        re.sub(r"\s+", " ", line).strip() for line in cell.get_text("\n", strip=True).splitlines()
    ]
    return " / ".join(line for line in lines if line)


def pdf_to_text(body: bytes) -> str:
    """Extract text from a PDF snapshot; empty when the PDF has no text layer."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(body))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def decode_body(body: bytes) -> str:
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("windows-1252", errors="replace")


def document_from_snapshot(
    store: SnapshotStore,
    meta: SnapshotMeta,
    *,
    authority_name: str,
) -> PageDocument:
    """Read a stored snapshot and return its clean text."""
    if meta.relative_path is None:
        raise ExtractionError(f"no snapshot body for {meta.url}")
    body_path = store.raw_dir / meta.relative_path
    if not body_path.is_file():
        raise ExtractionError(f"snapshot body is missing: {body_path}")

    body = body_path.read_bytes()
    media_type = (meta.content_type or "").split(";")[0].strip().lower()
    page_url = meta.final_url or meta.url
    images: list[ImageCandidate] = []
    try:
        if media_type == "application/pdf":
            text = pdf_to_text(body)
        elif media_type in {"text/html", "application/xhtml+xml"}:
            decoded = decode_body(body)
            text = html_to_text(decoded)
            images = extract_image_candidates(decoded, page_url)
        elif media_type == "text/plain":
            text = decode_body(body)
        else:
            raise ExtractionError(
                f"unsupported snapshot content type: {meta.content_type or 'unknown'}"
            )
    except ExtractionError:
        raise
    except Exception as exc:  # corrupt PDFs, bad encodings, parser failures
        raise ExtractionError(f"could not read {meta.url}: {exc}") from exc

    if not text.strip():
        raise ExtractionError(f"no extractable text in {meta.url}")

    return PageDocument(
        authority_id=meta.authority_id,
        authority_name=authority_name,
        kind=meta.kind,
        url=page_url,
        fetched_at=datetime.fromisoformat(meta.fetched_at),
        text=text,
        snapshot_path=meta.relative_path,
        images=images,
    )


# --------------------------------------------------------------------------- #
# Conversion to domain records
# --------------------------------------------------------------------------- #


@dataclass
class AuthorityExtraction:
    """Everything extracted for one authority, ready to write as JSON."""

    authority_id: str
    extracted_at: datetime
    model: str
    rooms: list[Room] = field(default_factory=list)
    fees: list[FeeEntry] = field(default_factory=list)
    booking_terms: list[BookingTerms] = field(default_factory=list)
    notice_guidance: list[NoticeGuidance] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    snapshots: list[dict[str, Any]] = field(default_factory=list)
    failed_pages: list[str] = field(default_factory=list)
    usage: ExtractionUsage = field(default_factory=ExtractionUsage)
    pages_extracted: int = 0
    skipped: bool = False


def merge_page(
    result: AuthorityExtraction,
    document: PageDocument,
    page: PageExtraction,
) -> None:
    """Validate one page's drafts and merge them into ``result``."""
    warnings = result.warnings
    rooms_by_key = {_room_key(room.room_name): room for room in result.rooms}
    page_rooms: list[Room] = []

    for room_draft in page.rooms:
        room = _build_room(document, room_draft, result.model, warnings)
        if room is None:
            continue
        key = _room_key(room.room_name)
        existing = rooms_by_key.get(key)
        if existing is not None:
            merged = _merge_room(existing, room, warnings)
            if merged is not existing:
                result.rooms[result.rooms.index(existing)] = merged
                rooms_by_key[key] = merged
                page_rooms.append(merged)
                warnings.append(
                    f"room '{room.room_name}' enriched with fields from {room.source_url}"
                )
            continue
        result.rooms.append(room)
        rooms_by_key[key] = room
        page_rooms.append(room)

    for name, snippet in _room_references(page):
        key = _room_key(name)
        if key in rooms_by_key:
            continue
        stub = _build_room_stub(document, name, snippet, result.model, warnings)
        if stub is None:
            continue
        result.rooms.append(stub)
        rooms_by_key[key] = stub
        page_rooms.append(stub)
        warnings.append(
            f"room '{name}' was only referenced by a fee/notice; created a minimal room record"
        )

    for fee_draft in page.fees:
        room = _resolve_room(fee_draft.room_name, rooms_by_key, page_rooms)
        if room is None:
            warnings.append(
                f"fee '{fee_draft.day_type or 'unknown'}' skipped: no room to link it to"
            )
            continue
        has_money = fee_draft.amount_gbp is not None or fee_draft.certificate_fee_gbp is not None
        valid_from = fee_draft.valid_from
        valid_to = fee_draft.valid_to
        validity_basis: ValidityBasis | None = None
        if has_money and valid_from is None:
            fee_year = parse_fee_year(fee_draft.validity_text) if fee_draft.validity_text else None
            if fee_year is not None:
                valid_from, valid_to = fee_year.valid_from, fee_year.valid_to
                validity_basis = ValidityBasis.FEE_YEAR
                warnings.append(
                    f"fee '{fee_draft.day_type or 'unknown'}' for '{room.room_name}': validity "
                    f"derived from fee year wording '{fee_draft.validity_text}' "
                    f"({valid_from.isoformat()} to {valid_to.isoformat()})"
                )
            else:
                valid_from = document.fetched_at.date()
                validity_basis = ValidityBasis.AS_VERIFIED
                warnings.append(
                    f"fee '{fee_draft.day_type or 'unknown'}' for '{room.room_name}': page states "
                    f"no validity date; recorded as valid from the date checked "
                    f"({valid_from.isoformat()})"
                )
        elif valid_from is not None:
            validity_basis = ValidityBasis.STATED_DATE
        fee = _build_fee(
            document,
            room,
            fee_draft,
            result.model,
            warnings,
            valid_from=valid_from,
            valid_to=valid_to,
            validity_basis=validity_basis,
        )
        if fee is not None:
            _merge_fee(result, fee, warnings)

    if page.booking_terms is not None:
        terms_draft = page.booking_terms
        terms_valid_from = terms_draft.valid_from
        terms_valid_to = terms_draft.valid_to
        terms_validity_basis: ValidityBasis | None = None
        if terms_draft.amendment_fee_gbp is not None and terms_valid_from is None:
            fee_year = (
                parse_fee_year(terms_draft.validity_text) if terms_draft.validity_text else None
            )
            if fee_year is not None:
                terms_valid_from, terms_valid_to = fee_year.valid_from, fee_year.valid_to
                terms_validity_basis = ValidityBasis.FEE_YEAR
                warnings.append(
                    "booking terms amendment fee: validity derived from fee year wording "
                    f"'{terms_draft.validity_text}' "
                    f"({terms_valid_from.isoformat()} to {terms_valid_to.isoformat()})"
                )
            else:
                terms_valid_from = document.fetched_at.date()
                terms_validity_basis = ValidityBasis.AS_VERIFIED
                warnings.append(
                    "booking terms amendment fee: page states no validity date; recorded as "
                    f"valid from the date checked ({terms_valid_from.isoformat()})"
                )
        elif terms_valid_from is not None:
            terms_validity_basis = ValidityBasis.STATED_DATE
        terms = _build_booking_terms(
            document,
            terms_draft,
            result.model,
            warnings,
            valid_from=terms_valid_from,
            valid_to=terms_valid_to,
            validity_basis=terms_validity_basis,
        )
        if terms is not None:
            _merge_booking_terms(result, terms, warnings)

    for notice_draft in page.notice_guidance:
        room = _resolve_room(notice_draft.room_name, rooms_by_key, page_rooms)
        if room is None:
            warnings.append("notice wording skipped: no room to link it to")
            continue
        if not notice_draft.exact_venue_wording_required:
            continue
        notice = _build_notice(document, room, notice_draft, result.model, warnings)
        if notice is not None:
            _merge_notice(result, notice, warnings)

    result.pages_extracted += 1


def slugify(value: str, *, max_length: int = 100) -> str:
    """A valid record id slug, truncated with a short hash when necessary."""
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-") or "record"
    if len(slug) < 2:
        slug = f"{slug}-x"
    if len(slug) > max_length:
        digest = hashlib.sha256(slug.encode("utf-8")).hexdigest()[:8]
        slug = f"{slug[: max_length - 9].rstrip('-')}-{digest}"
    return slug


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #


def extract_registry(
    registry: Registry,
    *,
    settings: Settings | None = None,
    extractor: PageExtractor | None = None,
    store: SnapshotStore | None = None,
    kinds: Iterable[UrlKind] | None = None,
    authority_ids: Iterable[str] | None = None,
    out_dir: Path | None = None,
    force: bool = False,
    limit: int | None = None,
    now: datetime | None = None,
) -> list[AuthorityExtraction]:
    """Extract every selected authority and write one JSON file per authority."""
    resolved = settings or get_settings()
    page_extractor = extractor or AnthropicPageExtractor(resolved)
    snapshot_store = store or SnapshotStore(resolved.raw_dir)
    output_dir = out_dir or resolved.extracted_dir
    moment = now or datetime.now(UTC)
    wanted = set(authority_ids) if authority_ids is not None else None

    results: list[AuthorityExtraction] = []
    pages_done = 0

    for authority in registry.authorities:
        if wanted is not None and authority.id not in wanted:
            continue
        if limit is not None and pages_done >= limit:
            break

        output_path = output_dir / f"{authority.id}.json"
        if not force and output_path.exists():
            results.append(
                AuthorityExtraction(
                    authority_id=authority.id,
                    extracted_at=moment,
                    model=resolved.extraction_model,
                    skipped=True,
                )
            )
            continue

        result = AuthorityExtraction(
            authority_id=authority.id,
            extracted_at=moment,
            model=resolved.extraction_model,
        )
        # A URL can be registered under more than one kind (for example a page
        # that is both the registration service and the fees page). Fetch it
        # once, using the first kind that has a usable snapshot.
        kinds_by_url: dict[str, list[UrlKind]] = {}
        for _authority_id, kind, url in select_urls(registry, kinds, [authority.id]):
            known = kinds_by_url.setdefault(url, [])
            if kind not in known:
                known.append(kind)

        for url, candidates in kinds_by_url.items():
            if limit is not None and pages_done >= limit:
                result.warnings.append("page limit reached; remaining pages not extracted")
                break
            meta = None
            for candidate in candidates:
                meta = snapshot_store.latest(authority.id, url, candidate)
                if meta is not None:
                    break
            if meta is None:
                result.warnings.append(f"no snapshot for {url}")
                continue
            if meta.needs_manual_handling and not is_pdf_snapshot(meta):
                result.warnings.append(f"skipped {url}: {meta.manual_reason}")
                continue
            try:
                document = document_from_snapshot(
                    snapshot_store, meta, authority_name=authority.name
                )
                extraction = page_extractor.extract(document)
            except ExtractionError as exc:
                result.warnings.append(f"failed {url}: {exc}")
                result.failed_pages.append(url)
                continue

            merge_page(result, document, extraction.page)
            if extraction.truncated:
                result.warnings.append(
                    f"{url}: page text truncated to "
                    f"{resolved.extraction_max_page_chars:,} characters"
                )
            result.usage = ExtractionUsage(
                input_tokens=result.usage.input_tokens + extraction.usage.input_tokens,
                output_tokens=result.usage.output_tokens + extraction.usage.output_tokens,
            )
            result.snapshots.append(snapshot_payload(meta))
            pages_done += 1

        write_extraction(output_path, result)
        results.append(result)

    return results


def is_pdf_snapshot(meta: SnapshotMeta) -> bool:
    return (meta.content_type or "").split(";")[0].strip().lower() == "application/pdf"


def snapshot_payload(meta: SnapshotMeta) -> dict[str, Any]:
    return {
        "kind": meta.kind.value,
        "url": meta.url,
        "final_url": meta.final_url,
        "fetched_at": meta.fetched_at,
        "relative_path": meta.relative_path,
        "status_code": meta.status_code,
        "content_type": meta.content_type,
        "sha256": meta.sha256,
    }


def extraction_payload(result: AuthorityExtraction) -> dict[str, Any]:
    return {
        "authority_id": result.authority_id,
        "extracted_at": result.extracted_at.isoformat(),
        "model": result.model,
        "usage": asdict(result.usage),
        "pages_extracted": result.pages_extracted,
        "snapshots": result.snapshots,
        "failed_pages": result.failed_pages,
        "rooms": [room.model_dump(mode="json") for room in result.rooms],
        "fees": [fee.model_dump(mode="json") for fee in result.fees],
        "booking_terms": [terms.model_dump(mode="json") for terms in result.booking_terms],
        "notice_guidance": [notice.model_dump(mode="json") for notice in result.notice_guidance],
        "warnings": result.warnings,
    }


def write_extraction(path: Path, result: AuthorityExtraction) -> Path:
    payload = json.dumps(extraction_payload(result), indent=2, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    temporary.replace(path)
    return path


# --------------------------------------------------------------------------- #
# Record builders
# --------------------------------------------------------------------------- #


def user_prompt(document: PageDocument, text: str) -> str:
    images_block = ""
    if document.images:
        lines = "\n".join(
            f"- {candidate.url}" + (f' (alt text: "{candidate.alt}")' if candidate.alt else "")
            for candidate in document.images
        )
        images_block = f"\nImages on this page:\n{lines}\n"
    return (
        f"Authority: {document.authority_name} ({document.authority_id})\n"
        f"Page kind: {document.kind.value}\n"
        f"Page URL: {document.url}\n"
        f"Fetched at: {document.fetched_at.isoformat()}\n"
        f"{images_block}\n"
        "Page text:\n<page>\n"
        f"{text}\n"
        "</page>\n"
    )


def _record_meta(model: str) -> RecordMeta:
    return RecordMeta(
        status=RecordStatus.UNVERIFIED,
        extraction_model=model,
        extraction_confidence=ExtractionConfidence.MEDIUM,
    )


def _validated[RecordT: (Room, FeeEntry, BookingTerms, NoticeGuidance)](
    model_cls: type[RecordT],
    warnings: list[str],
    label: str,
    **kwargs: Any,
) -> RecordT | None:
    try:
        return model_cls(**kwargs)
    except ValidationError as exc:
        warnings.append(f"{label}: rejected ({exc.error_count()} validation error(s))")
        return None


def _verify(
    record: Room | FeeEntry | BookingTerms | NoticeGuidance,
    text: str,
    warnings: list[str],
) -> None:
    matches = apply_snippet_check(record, text)
    if any(not match.found for match in matches):
        warnings.append(
            f"{record.id}: source snippet not found on the page; confidence downgraded to low"
        )


def _normalise_image_url(value: str) -> str:
    return value.rstrip("/")


def _verify_image_url(room: Room, document: PageDocument, warnings: list[str]) -> Room:
    """Drop image_url if it isn't literally one of the page's own <img> URLs."""
    if room.image_url is None:
        return room
    known = {_normalise_image_url(candidate.url) for candidate in document.images}
    if _normalise_image_url(str(room.image_url)) not in known:
        warnings.append(f"{room.id}: image_url was not found among this page's <img> URLs; dropped")
        return room.model_copy(update={"image_url": None})
    return room


def _build_room(
    document: PageDocument,
    draft: ExtractedRoom,
    model: str,
    warnings: list[str],
) -> Room | None:
    fields = draft.model_dump(exclude={"source_snippet"})
    room = _validated(
        Room,
        warnings,
        f"room '{draft.room_name}'",
        id=slugify(f"{document.authority_id}-room-{draft.room_name}", max_length=120),
        authority_id=document.authority_id,
        **fields,
        source_url=document.url,
        source_snippet=draft.source_snippet,
        fetched_at=document.fetched_at,
        meta=_record_meta(model),
    )
    if room is not None:
        _verify(room, document.text, warnings)
        room = _verify_image_url(room, document, warnings)
    return room


def _build_room_stub(
    document: PageDocument,
    room_name: str,
    source_snippet: str,
    model: str,
    warnings: list[str],
) -> Room | None:
    room = _validated(
        Room,
        warnings,
        f"room '{room_name}'",
        id=slugify(f"{document.authority_id}-room-{room_name}", max_length=120),
        authority_id=document.authority_id,
        room_name=room_name,
        source_url=document.url,
        source_snippet=source_snippet,
        fetched_at=document.fetched_at,
        meta=_record_meta(model),
    )
    if room is not None:
        _verify(room, document.text, warnings)
    return room


def _build_fee(
    document: PageDocument,
    room: Room,
    draft: ExtractedFee,
    model: str,
    warnings: list[str],
    *,
    valid_from: date | None,
    valid_to: date | None,
    validity_basis: ValidityBasis | None,
) -> FeeEntry | None:
    fields = draft.model_dump(
        exclude={"room_name", "validity_text", "source_snippet", "valid_from", "valid_to"}
    )
    fee = _validated(
        FeeEntry,
        warnings,
        f"fee '{draft.day_type or 'unknown'}' for '{room.room_name}'",
        id=_fee_id(room.id, draft, valid_from),
        room_id=room.id,
        **fields,
        valid_from=valid_from,
        valid_to=valid_to,
        validity_text=draft.validity_text if validity_basis is not None else None,
        validity_basis=validity_basis,
        source_url=document.url,
        source_snippet=draft.source_snippet,
        fetched_at=document.fetched_at,
        meta=_record_meta(model),
    )
    if fee is not None:
        _verify(fee, document.text, warnings)
    return fee


def _build_booking_terms(
    document: PageDocument,
    draft: ExtractedBookingTerms,
    model: str,
    warnings: list[str],
    *,
    valid_from: date | None,
    valid_to: date | None,
    validity_basis: ValidityBasis | None,
) -> BookingTerms | None:
    fields = draft.model_dump(exclude={"validity_text", "source_snippet", "valid_from", "valid_to"})
    terms = _validated(
        BookingTerms,
        warnings,
        "booking terms",
        id=slugify(f"{document.authority_id}-booking-terms", max_length=120),
        authority_id=document.authority_id,
        **fields,
        valid_from=valid_from,
        valid_to=valid_to,
        validity_text=draft.validity_text if validity_basis is not None else None,
        validity_basis=validity_basis,
        source_url=document.url,
        source_snippet=draft.source_snippet,
        fetched_at=document.fetched_at,
        meta=_record_meta(model),
    )
    if terms is not None:
        _verify(terms, document.text, warnings)
    return terms


def _build_notice(
    document: PageDocument,
    room: Room,
    draft: ExtractedNotice,
    model: str,
    warnings: list[str],
) -> NoticeGuidance | None:
    wording = draft.exact_venue_wording_required or ""
    digest = hashlib.sha256(f"{room.id}|{wording}".encode()).hexdigest()[:8]
    notice = _validated(
        NoticeGuidance,
        warnings,
        "notice wording",
        id=f"{slugify(room.id + '-notice', max_length=100)}-{digest}",
        room_id=room.id,
        exact_venue_wording_required=draft.exact_venue_wording_required,
        source_url=document.url,
        source_snippet=draft.source_snippet,
        fetched_at=document.fetched_at,
        meta=_record_meta(model),
    )
    if notice is not None:
        _verify(notice, document.text, warnings)
    return notice


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def _room_key(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip().casefold()


def _room_references(page: PageExtraction) -> list[tuple[str, str]]:
    references: list[tuple[str, str]] = []
    for draft in page.fees:
        if draft.room_name:
            references.append((draft.room_name, draft.source_snippet))
    for notice in page.notice_guidance:
        if notice.room_name:
            references.append((notice.room_name, notice.source_snippet))
    return references


def _resolve_room(
    room_name: str | None,
    rooms_by_key: dict[str, Room],
    page_rooms: list[Room],
) -> Room | None:
    if room_name:
        return rooms_by_key.get(_room_key(room_name))
    if len(page_rooms) == 1:
        return page_rooms[0]
    return None


def _fee_id(room_id: str, draft: ExtractedFee, valid_from: date | None) -> str:
    key = "|".join(
        [
            room_id,
            draft.day_type or "",
            draft.time_band or "",
            str(draft.amount_gbp or ""),
            valid_from.isoformat() if valid_from else "",
            draft.includes or "",
        ]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    stem = slugify(f"{room_id}-{draft.day_type or 'fee'}", max_length=100)
    return f"{stem}-{digest}"


def _merge_fee(result: AuthorityExtraction, fee: FeeEntry, warnings: list[str]) -> None:
    if any(existing.id == fee.id for existing in result.fees):
        warnings.append(f"duplicate fee {fee.id} skipped")
        return
    result.fees.append(fee)


#: Room fields a later page's record may fill in on an already-known room.
#: Identity/provenance fields (room_name, source_url, source_snippet,
#: fetched_at, meta, id, authority_id) always stay the first page's.
_ROOM_ENRICHABLE_FIELDS: tuple[str, ...] = (
    "building_name",
    "address",
    "postcode",
    "nearest_station",
    "capacity_total",
    "capacity_source_snippet",
    "capacity_includes",
    "image_url",
    "is_simple_ceremony_room",
    "step_free_access",
    "music_allowed",
    "readings_allowed",
    "personal_vows_allowed",
    "photography_rules",
    "ceremony_length_minutes",
    "bookable_days",
    "booking_method",
    "notes",
)


def _merge_room(existing: Room, new: Room, warnings: list[str]) -> Room:
    """Fill the fields a page left null for a room already seen on another page.

    Two pages about the same room (e.g. a fees page and a separate address
    page) each verbatim-check their own facts against their own text, so
    there is no single page a combined record could cite — the only honest
    way to combine them is to keep each page's own already-verified record
    and fill gaps, never overwrite a value one page already stated with a
    different one from another.
    """
    updates: dict[str, object] = {}
    for field_name in _ROOM_ENRICHABLE_FIELDS:
        existing_value = getattr(existing, field_name)
        new_value = getattr(new, field_name)
        if new_value is None or existing_value == new_value:
            continue
        if existing_value is None:
            updates[field_name] = new_value
        else:
            warnings.append(
                f"room '{existing.room_name}': '{field_name}' differs between "
                f"{existing.source_url} ({existing_value!r}) and {new.source_url} "
                f"({new_value!r}); kept the first value"
            )
    if not updates:
        return existing
    return existing.model_copy(update=updates)


def _terms_score(terms: BookingTerms) -> int:
    fields = (
        terms.deposit_gbp_or_pct,
        terms.balance_due_rule,
        terms.amendment_fee_gbp,
        terms.cancellation_rules,
        terms.discount_schemes,
        terms.valid_from,
        terms.valid_to,
    )
    return sum(1 for value in fields if value is not None)


def _merge_booking_terms(
    result: AuthorityExtraction, terms: BookingTerms, warnings: list[str]
) -> None:
    existing = next((item for item in result.booking_terms if item.id == terms.id), None)
    if existing is None:
        result.booking_terms.append(terms)
        return
    if _terms_score(terms) > _terms_score(existing):
        result.booking_terms[result.booking_terms.index(existing)] = terms
        warnings.append(
            f"replaced booking terms with a more complete record from {terms.source_url}"
        )
        return
    warnings.append(f"duplicate booking terms from {terms.source_url}; kept the existing record")


def _merge_notice(result: AuthorityExtraction, notice: NoticeGuidance, warnings: list[str]) -> None:
    if any(existing.id == notice.id for existing in result.notice_guidance):
        warnings.append(f"duplicate notice wording from {notice.source_url}; skipped")
        return
    result.notice_guidance.append(notice)
