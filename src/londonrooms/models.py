"""Pydantic models for the London register office ceremony-room dataset.

Design rules encoded here (see README for the full project rules):

* **Never invent data.** Every field that may be absent is ``None`` (or an empty
  list for the authority registry) rather than a default value. ``None`` means
  "the source did not state this"; it never means ``False`` or ``0``.
* **Traceability.** Anything extracted from a web page carries ``source_url``,
  ``source_snippet`` (verbatim) and ``fetched_at``.
* **Validity periods.** A fee amount may not exist without a ``valid_from``.
* **Only verified rows are published.** ``meta.status`` gates publication and a
  ``verified`` record must name a verifier and a timestamp.
* **Day types** are stored exactly as the council groups them (``day_type``) and
  additionally normalised (``day_type_normalised``) only where the mapping is
  unambiguous.

Money is stored as :class:`decimal.Decimal` and serialises to a JSON string so
that the stored value is exact and never round-trips through binary floats.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)

# --------------------------------------------------------------------------- #
# Reusable annotated types
# --------------------------------------------------------------------------- #

#: Lower-case slug used for stable record ids, e.g. ``city-of-london``.
Slug = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=2,
        max_length=120,
        pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$",
    ),
]

#: A required, non-blank string.
NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

#: A required, non-blank, multi-word string (snippets, policies, notes).
FreeText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]

#: A GBP amount. Two decimal places, non-negative.
Money = Annotated[
    Decimal, Field(ge=Decimal("0"), le=Decimal("1000000"), max_digits=12, decimal_places=2)
]


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #


class RecordStatus(StrEnum):
    """Publication gate. Only ``verified`` rows are published (project rule 4)."""

    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    NEEDS_RECHECK = "needs_recheck"


class ExtractionConfidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ValidityBasis(StrEnum):
    """How a fee's validity period was obtained.

    ``stated_date`` means the page gave exact dates. ``fee_year`` means the page
    gave a two-year label (for example ``2026-27``) and the pipeline applied the
    documented UK financial-year convention: 1 April to 31 March. ``as_verified``
    means the page gives an amount but no date or fee-year at all; ``valid_from``
    is then today's date - the date we're recording the fee as current (a fact
    we can verify, not a guess about the council's own effective date) - and
    ``valid_to`` stays null (ongoing) until the next re-check either confirms
    or changes the amount.
    """

    STATED_DATE = "stated_date"
    FEE_YEAR = "fee_year"
    AS_VERIFIED = "as_verified"


class NormalisedDay(StrEnum):
    """Canonical week days used for cross-council comparison tables."""

    MONDAY = "monday"
    TUESDAY = "tuesday"
    WEDNESDAY = "wednesday"
    THURSDAY = "thursday"
    FRIDAY = "friday"
    SATURDAY = "saturday"
    SUNDAY = "sunday"
    BANK_HOLIDAY = "bank_holiday"


#: Canonical ordering used when sorting/validating ``day_type_normalised``.
_DAY_ORDER: dict[NormalisedDay, int] = {day: i for i, day in enumerate(NormalisedDay)}


# --------------------------------------------------------------------------- #
# Base classes
# --------------------------------------------------------------------------- #


class StrictModel(BaseModel):
    """Base model: unknown fields rejected, assignment validated."""

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
        frozen=False,
    )


class RecordMeta(StrictModel):
    """Review/audit metadata attached to every record."""

    status: RecordStatus = RecordStatus.UNVERIFIED
    verified_by: NonEmpty | None = None
    verified_at: AwareDatetime | None = None
    extraction_model: NonEmpty | None = None
    extraction_confidence: ExtractionConfidence | None = None

    @model_validator(mode="after")
    def _verified_records_need_an_audit_trail(self) -> RecordMeta:
        if self.status is RecordStatus.VERIFIED and (
            self.verified_by is None or self.verified_at is None
        ):
            raise ValueError("status=verified requires both verified_by and verified_at")
        return self


class MetaMixin(StrictModel):
    """Adds :class:`RecordMeta` to a record."""

    meta: RecordMeta = Field(default_factory=RecordMeta)


class ProvenanceMixin(StrictModel):
    """Adds page-level provenance to a record.

    ``source_snippet`` must be a quote from the page or a faithful summary with
    the same meaning, whose figures all appear on the page (checked by
    :mod:`londonrooms.provenance`; the meaning is checked by the approver).
    """

    source_url: HttpUrl
    source_snippet: FreeText
    fetched_at: AwareDatetime


class ExtractedRecord(MetaMixin, ProvenanceMixin):
    """Anything extracted from a council page inherits provenance + meta."""

    @property
    def snippet_hash(self) -> str:
        """Short stable hash of the supporting snippet (used by ``refresh`` diffs)."""
        return hashlib.sha256(self.source_snippet.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# Authority
# --------------------------------------------------------------------------- #


class Authority(MetaMixin):
    """A local authority (council) in one of the regions the site covers.

    This is registry data authored by hand during Phase 1, so it does not carry
    page provenance; ``meta.status`` still applies.
    """

    id: Slug
    name: NonEmpty
    #: The region this council belongs to (see :mod:`londonrooms.regions`).
    region: Slug = "london"
    registration_service_url: HttpUrl | None = None
    fees_page_urls: list[HttpUrl] = Field(default_factory=list)
    booking_page_urls: list[HttpUrl] = Field(default_factory=list)
    #: Pages on giving notice, contacting the register office and access.
    info_page_urls: list[HttpUrl] = Field(default_factory=list)
    #: Another authority whose register office holds this council's ceremonies,
    #: when the council's own site says so (the City of London is served by
    #: Islington). The site then sends searches for it to that authority.
    served_by: Slug | None = None
    notes: FreeText | None = None


# --------------------------------------------------------------------------- #
# Room
# --------------------------------------------------------------------------- #


class Room(ExtractedRecord):
    """A ceremony room (or a named ceremony package/venue) in a register office."""

    id: Slug
    authority_id: Slug
    room_name: FreeText
    building_name: FreeText | None = None
    address: FreeText | None = None
    postcode: NonEmpty | None = None
    nearest_station: FreeText | None = None

    capacity_total: int | None = Field(default=None, ge=0, le=10_000)
    #: Snippet that specifically supports ``capacity_total``. Falls back to
    #: ``source_snippet`` when the page states capacity in the same passage.
    capacity_source_snippet: FreeText | None = None
    #: Free text, exactly as stated, e.g. "60 guests plus the couple".
    capacity_includes: FreeText | None = None
    #: An <img> URL taken verbatim from the room's own page. Never a URL that
    #: doesn't literally appear on the page (checked the same way a snippet is).
    image_url: HttpUrl | None = None

    is_simple_ceremony_room: bool | None = None
    step_free_access: bool | None = None
    music_allowed: bool | None = None
    readings_allowed: bool | None = None
    personal_vows_allowed: bool | None = None
    photography_rules: FreeText | None = None

    ceremony_length_minutes: int | None = Field(default=None, ge=1, le=1_440)
    bookable_days: list[NonEmpty] | None = None
    booking_method: FreeText | None = None
    notes: FreeText | None = None

    @field_validator("bookable_days")
    @classmethod
    def _dedupe_days(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        seen: dict[str, None] = {}
        for item in value:
            seen.setdefault(item, None)
        if not seen:
            raise ValueError("bookable_days must be null when nothing is stated, not an empty list")
        return list(seen)


# --------------------------------------------------------------------------- #
# FeeEntry
# --------------------------------------------------------------------------- #


class _FeeRules(BaseModel):
    """Validation and display rules shared by every fee-like record.

    Holds no fields itself, so subclasses keep their own field order; the
    validators read the fee fields the subclass declares.
    """

    if TYPE_CHECKING:  # declared by each subclass; listed here for type checkers only
        day_type: str | None
        day_type_normalised: list[NormalisedDay] | None
        amount_gbp: Decimal | None
        valid_from: date | None
        valid_to: date | None
        validity_text: str | None
        validity_basis: ValidityBasis | None

    @field_validator("day_type_normalised", check_fields=False)
    @classmethod
    def _normalise_days(cls, value: list[NormalisedDay] | None) -> list[NormalisedDay] | None:
        if value is None:
            return None
        if not value:
            raise ValueError(
                "day_type_normalised must be null when it cannot be mapped, not an empty list"
            )
        return sorted(set(value), key=_DAY_ORDER.__getitem__)

    @model_validator(mode="after")
    def _fees_need_a_period_and_evidence(self) -> Self:
        if self.amount_gbp is not None and self.valid_from is None:
            raise ValueError(
                "amount_gbp requires valid_from: fees must never be stored or shown "
                "without a validity period"
            )
        if (
            self.valid_to is not None
            and self.valid_from is not None
            and self.valid_to < self.valid_from
        ):
            raise ValueError("valid_to must not be earlier than valid_from")
        if self.day_type is None and self.day_type_normalised is not None:
            raise ValueError("day_type_normalised requires day_type (the council's own wording)")
        if self.validity_basis is ValidityBasis.STATED_DATE and self.valid_from is None:
            raise ValueError("validity_basis=stated_date requires valid_from")
        if self.validity_basis is ValidityBasis.FEE_YEAR and (
            self.valid_from is None or self.valid_to is None or self.validity_text is None
        ):
            raise ValueError(
                "validity_basis=fee_year requires valid_from, valid_to and validity_text"
            )
        if self.validity_basis is ValidityBasis.AS_VERIFIED and self.valid_from is None:
            raise ValueError("validity_basis=as_verified requires valid_from")
        return self

    @property
    def validity_period(self) -> str:
        """Human-readable period, e.g. ``2025-04-01 to 2026-03-31``."""
        if self.valid_from is None:
            return "not stated"
        start = self.valid_from.isoformat()
        end = self.valid_to.isoformat() if self.valid_to else "ongoing"
        return f"{start} to {end}"

    @property
    def validity_basis_label(self) -> str:
        """Human-readable explanation of where the period came from."""
        if self.validity_basis is ValidityBasis.FEE_YEAR:
            return f"derived from the stated fee year {self.validity_text}"
        if self.validity_basis is ValidityBasis.STATED_DATE:
            return "stated on the page"
        if self.validity_basis is ValidityBasis.AS_VERIFIED:
            return f"no start date published; recorded from the day it was read ({self.valid_from})"
        return "not stated"


class FeeEntry(ExtractedRecord, _FeeRules):
    """One fee as the council states it, for one room and one day grouping."""

    id: Slug
    room_id: Slug
    #: The council's own wording, e.g. "Monday to Thursday", "Saturday", "Bank Holidays".
    day_type: FreeText | None = None
    #: Canonical days, only filled in when the mapping is unambiguous. ``None``
    #: means "cannot be compared on the by-day axis".
    day_type_normalised: list[NormalisedDay] | None = None
    amount_gbp: Money | None = None
    time_band: FreeText | None = None
    includes: FreeText | None = None
    certificate_fee_gbp: Money | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    #: The page's own period wording, e.g. "2026-27" or "from 1 April 2026".
    #: Kept even when dates are derived, so the derivation stays auditable.
    validity_text: FreeText | None = None
    #: Whether the dates were stated on the page or derived from a fee year.
    validity_basis: ValidityBasis | None = None


class ApprovedVenueFee(ExtractedRecord, _FeeRules):
    """The council's charge for registrars to attend a ceremony at an approved venue.

    An "approved premises" (also called an approved or licensed venue) is a
    private venue, such as a hotel or livery hall, that the council has
    licensed for civil ceremonies. This fee pays for the registrars only;
    hiring the venue is a separate cost. It belongs to the authority, not to a
    room, so it is never shown as a ceremony room.
    """

    id: Slug
    authority_id: Slug
    #: The council's own wording, e.g. "Monday to Thursday", "Saturday", "Bank Holidays".
    day_type: FreeText | None = None
    #: Canonical days, only filled in when the mapping is unambiguous. ``None``
    #: means "cannot be compared on the by-day axis".
    day_type_normalised: list[NormalisedDay] | None = None
    amount_gbp: Money | None = None
    time_band: FreeText | None = None
    includes: FreeText | None = None
    certificate_fee_gbp: Money | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    #: The page's own period wording, e.g. "2026-27" or "from 1 April 2026".
    #: Kept even when dates are derived, so the derivation stays auditable.
    validity_text: FreeText | None = None
    #: Whether the dates were stated on the page or derived from a fee year.
    validity_basis: ValidityBasis | None = None


# --------------------------------------------------------------------------- #
# BookingTerms
# --------------------------------------------------------------------------- #


class BookingTerms(ExtractedRecord):
    """Booking, deposit, amendment and cancellation terms for an authority."""

    id: Slug
    authority_id: Slug
    deposit_gbp_or_pct: FreeText | None = None
    balance_due_rule: FreeText | None = None
    amendment_fee_gbp: Money | None = None
    cancellation_rules: FreeText | None = None
    discount_schemes: FreeText | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    validity_text: FreeText | None = None
    validity_basis: ValidityBasis | None = None

    @model_validator(mode="after")
    def _periods_must_be_ordered(self) -> BookingTerms:
        if (
            self.valid_to is not None
            and self.valid_from is not None
            and self.valid_to < self.valid_from
        ):
            raise ValueError("valid_to must not be earlier than valid_from")
        if self.amendment_fee_gbp is not None and self.valid_from is None:
            raise ValueError("amendment_fee_gbp requires valid_from")
        if self.validity_basis is ValidityBasis.STATED_DATE and self.valid_from is None:
            raise ValueError("validity_basis=stated_date requires valid_from")
        if self.validity_basis is ValidityBasis.FEE_YEAR and (
            self.valid_from is None or self.valid_to is None or self.validity_text is None
        ):
            raise ValueError(
                "validity_basis=fee_year requires valid_from, valid_to and validity_text"
            )
        if self.validity_basis is ValidityBasis.AS_VERIFIED and self.valid_from is None:
            raise ValueError("validity_basis=as_verified requires valid_from")
        return self

    @property
    def validity_period(self) -> str:
        """Human-readable period, e.g. ``2025-04-01 to 2026-03-31``."""
        if self.valid_from is None:
            return "not stated"
        start = self.valid_from.isoformat()
        end = self.valid_to.isoformat() if self.valid_to else "ongoing"
        return f"{start} to {end}"

    @property
    def validity_basis_label(self) -> str:
        if self.validity_basis is ValidityBasis.FEE_YEAR:
            return f"derived from the stated fee year {self.validity_text}"
        if self.validity_basis is ValidityBasis.STATED_DATE:
            return "stated on the page"
        if self.validity_basis is ValidityBasis.AS_VERIFIED:
            return f"no start date published; recorded from the day it was read ({self.valid_from})"
        return "not stated"


# --------------------------------------------------------------------------- #
# CouncilFact and RoomFact
# --------------------------------------------------------------------------- #

CouncilFactKind = Literal["phone", "email", "notice_fee"]
RoomFactKind = Literal["step_free_access", "music", "personal_vows"]

_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
_PHONE_RE = re.compile(r"^[0-9 +()]{10,20}$")


class CouncilFact(ExtractedRecord, _FeeRules):
    """One fact about a council's register office: a phone number, an email
    address, or a fee for giving notice.

    Each fact is its own record so it carries its own source page and
    verbatim snippet (project rule 2). A notice fee follows the same rules as
    a ceremony fee: no amount without a validity period (project rule 3).
    """

    id: Slug
    authority_id: Slug
    fact: CouncilFactKind
    #: The council's own words for what this is, e.g. "Register office" or
    #: "per person (subject to immigration control)".
    label: FreeText | None = None
    #: The phone number or email address, as the page writes it.
    value: NonEmpty | None = None
    day_type: FreeText | None = None
    day_type_normalised: list[NormalisedDay] | None = None
    amount_gbp: Money | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    validity_text: FreeText | None = None
    validity_basis: ValidityBasis | None = None

    @model_validator(mode="after")
    def _fact_shape(self) -> Self:
        if self.fact == "notice_fee":
            if self.amount_gbp is None:
                raise ValueError("a notice_fee fact needs amount_gbp")
            if self.value is not None:
                raise ValueError("a notice_fee fact has no value: use amount_gbp")
            return self
        if self.value is None:
            raise ValueError(f"a {self.fact} fact needs value")
        if self.amount_gbp is not None:
            raise ValueError(f"a {self.fact} fact has no amount_gbp")
        if self.fact == "email" and not _EMAIL_RE.match(self.value):
            raise ValueError(f"not an email address: {self.value!r}")
        if self.fact == "phone" and not _PHONE_RE.match(self.value):
            raise ValueError(f"not a phone number: {self.value!r}")
        return self


class RoomFact(ExtractedRecord):
    """A yes/no fact the council states about one or more of its rooms:
    step-free access, whether music is allowed, whether couples may say
    personal vows.

    A council often states this once for several rooms ("all our ceremony
    rooms are on the ground floor"); ``room_ids`` lists the rooms the
    statement covers, so one snippet supports each of them.
    """

    id: Slug
    authority_id: Slug
    room_ids: list[Slug] = Field(min_length=1)
    fact: RoomFactKind
    value: bool
    #: Any condition the council attaches, in its own words.
    condition: FreeText | None = None


# --------------------------------------------------------------------------- #
# NoticeGuidance
# --------------------------------------------------------------------------- #


class NoticeGuidance(ExtractedRecord):
    """The council's own wording about giving notice / choosing a venue.

    Project rule 6: this records the council's wording verbatim; it is not legal
    advice. The site links to the official GOV.UK page alongside it.
    """

    id: Slug
    room_id: Slug
    #: Verbatim wording the council requires, if it specifies any.
    exact_venue_wording_required: FreeText | None = None
