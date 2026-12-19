"""Phase 4: human review and approval of unverified extraction output.

Extraction (Phase 3) only ever produces ``meta.status=unverified`` records in
``data/extracted/<authority-id>.json``. Nothing in that file is published
(project rule 4); a human must approve each record before it is.

* **Approving** a record copies it into ``data/verified/<authority-id>.json``
  with ``meta.status=verified`` and an audit trail (``verified_by``,
  ``verified_at``). The extracted file is left untouched, so re-running
  ``extract`` never clobbers a review decision.
* **Rejecting** a record marks it ``needs_recheck`` in place in the extracted
  file and appends a warning explaining why, reusing the warnings list
  ``extract`` already writes rather than inventing a new field.
* A record is **pending** when its id has not been approved and it has not
  been rejected since the last approval.

Only ``data/verified/`` is meant to be read by the site generator (Phase 5).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, cast

from londonrooms.models import (
    ApprovedVenueFee,
    BookingTerms,
    CouncilFact,
    FeeEntry,
    NoticeGuidance,
    RecordStatus,
    Room,
    RoomFact,
)

RecordKind = Literal[
    "room",
    "fee",
    "booking_terms",
    "notice_guidance",
    "approved_venue_fee",
    "council_fact",
    "room_fact",
]
RECORD_KINDS: tuple[RecordKind, ...] = (
    "room",
    "fee",
    "booking_terms",
    "notice_guidance",
    "approved_venue_fee",
    "council_fact",
    "room_fact",
)

_MODEL_BY_KIND: dict[
    RecordKind,
    type[
        Room | FeeEntry | BookingTerms | NoticeGuidance | ApprovedVenueFee | CouncilFact | RoomFact
    ],
] = {
    "room": Room,
    "fee": FeeEntry,
    "booking_terms": BookingTerms,
    "notice_guidance": NoticeGuidance,
    "approved_venue_fee": ApprovedVenueFee,
    "council_fact": CouncilFact,
    "room_fact": RoomFact,
}

#: The JSON payload key each kind is stored under, matching extraction_payload.
_PAYLOAD_KEY_BY_KIND: dict[RecordKind, str] = {
    "room": "rooms",
    "fee": "fees",
    "booking_terms": "booking_terms",
    "notice_guidance": "notice_guidance",
    "approved_venue_fee": "approved_venue_fees",
    "council_fact": "council_facts",
    "room_fact": "room_facts",
}


class ReviewError(Exception):
    """An operator error: an unknown authority, record id, or missing file."""


@dataclass
class AuthorityRecords:
    """The extracted/verified record lists for one authority."""

    authority_id: str
    rooms: list[Room] = field(default_factory=list)
    fees: list[FeeEntry] = field(default_factory=list)
    booking_terms: list[BookingTerms] = field(default_factory=list)
    notice_guidance: list[NoticeGuidance] = field(default_factory=list)
    approved_venue_fees: list[ApprovedVenueFee] = field(default_factory=list)
    council_facts: list[CouncilFact] = field(default_factory=list)
    room_facts: list[RoomFact] = field(default_factory=list)

    def records(self, kind: RecordKind) -> list[Any]:
        return cast(list[Any], getattr(self, _PAYLOAD_KEY_BY_KIND[kind]))

    def set_records(self, kind: RecordKind, records: list[Any]) -> None:
        setattr(self, _PAYLOAD_KEY_BY_KIND[kind], records)

    def ids(self) -> set[str]:
        return {record.id for kind in RECORD_KINDS for record in self.records(kind)}


@dataclass
class PendingRecord:
    """One record awaiting a review decision."""

    kind: RecordKind
    record: Any
    status: Literal["pending", "needs_recheck"]


@dataclass
class ReviewSummary:
    """Counts of where every extracted record for an authority stands."""

    authority_id: str
    total: int = 0
    verified: int = 0
    pending: int = 0
    needs_recheck: int = 0


def _authority_path(directory: Path, authority_id: str) -> Path:
    return directory / f"{authority_id}.json"


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _records_from_payload(authority_id: str, payload: dict[str, Any]) -> AuthorityRecords:
    records = AuthorityRecords(authority_id=authority_id)
    for kind in RECORD_KINDS:
        model_cls = _MODEL_BY_KIND[kind]
        items = payload.get(_PAYLOAD_KEY_BY_KIND[kind], [])
        records.set_records(kind, [model_cls.model_validate(item) for item in items])
    return records


def _find_in_payload(payload: dict[str, Any], record_id: str) -> tuple[RecordKind, int] | None:
    for kind in RECORD_KINDS:
        for index, item in enumerate(payload.get(_PAYLOAD_KEY_BY_KIND[kind], [])):
            if item.get("id") == record_id:
                return kind, index
    return None


def load_extracted(directory: Path, authority_id: str) -> AuthorityRecords:
    """Load ``<authority_id>.json`` from the extraction output directory."""
    payload = _read_json(_authority_path(directory, authority_id))
    if payload is None:
        raise ReviewError(f"no extraction output for '{authority_id}' in {directory}")
    return _records_from_payload(authority_id, payload)


def load_verified(directory: Path, authority_id: str) -> AuthorityRecords:
    """Load ``<authority_id>.json`` from the verified output directory, or empty."""
    payload = _read_json(_authority_path(directory, authority_id))
    if payload is None:
        return AuthorityRecords(authority_id=authority_id)
    return _records_from_payload(authority_id, payload)


def write_verified(directory: Path, records: AuthorityRecords) -> Path:
    path = _authority_path(directory, records.authority_id)
    payload = {
        "authority_id": records.authority_id,
        **{
            _PAYLOAD_KEY_BY_KIND[kind]: [
                record.model_dump(mode="json") for record in records.records(kind)
            ]
            for kind in RECORD_KINDS
        },
    }
    _write_json_atomic(path, payload)
    return path


def list_pending(
    extracted_dir: Path,
    verified_dir: Path,
    authority_id: str,
    *,
    kinds: Iterable[RecordKind] | None = None,
) -> list[PendingRecord]:
    """Records for this authority not yet approved, in extraction order."""
    extracted = load_extracted(extracted_dir, authority_id)
    verified_ids = load_verified(verified_dir, authority_id).ids()
    wanted = tuple(kinds) if kinds else RECORD_KINDS
    pending: list[PendingRecord] = []
    for kind in wanted:
        for record in extracted.records(kind):
            if record.id in verified_ids:
                continue
            if record.meta.status == RecordStatus.NEEDS_RECHECK:
                pending.append(PendingRecord(kind=kind, record=record, status="needs_recheck"))
            else:
                pending.append(PendingRecord(kind=kind, record=record, status="pending"))
    return pending


def summarize(extracted_dir: Path, verified_dir: Path, authority_id: str) -> ReviewSummary:
    """Counts of verified / pending / needs_recheck records for an authority."""
    extracted = _read_json(_authority_path(extracted_dir, authority_id))
    if extracted is None:
        raise ReviewError(f"no extraction output for '{authority_id}' in {extracted_dir}")
    verified_ids = load_verified(verified_dir, authority_id).ids()

    summary = ReviewSummary(authority_id=authority_id)
    for kind in RECORD_KINDS:
        for item in extracted.get(_PAYLOAD_KEY_BY_KIND[kind], []):
            summary.total += 1
            if item.get("id") in verified_ids:
                summary.verified += 1
            elif item.get("meta", {}).get("status") == RecordStatus.NEEDS_RECHECK.value:
                summary.needs_recheck += 1
            else:
                summary.pending += 1
    return summary


def describe(kind: RecordKind, record: Any) -> str:
    """A short human-readable line identifying a record for review output."""
    if kind == "room":
        suffix = f" — {record.building_name}" if record.building_name else ""
        return f"{record.room_name}{suffix}"
    if kind in ("fee", "approved_venue_fee"):
        amount = record.amount_gbp if record.amount_gbp is not None else record.certificate_fee_gbp
        label = record.day_type or "fee"
        return f"{label}: £{amount}" if amount is not None else label
    if kind == "booking_terms":
        return f"deposit={record.deposit_gbp_or_pct or 'not stated'}"
    if kind == "council_fact":
        shown = f"£{record.amount_gbp}" if record.amount_gbp is not None else record.value
        return f"{record.fact}: {shown}" + (f" ({record.label})" if record.label else "")
    if kind == "room_fact":
        rooms = ", ".join(record.room_ids)
        return f"{record.fact}={'yes' if record.value else 'no'} for {rooms}"
    text = record.exact_venue_wording_required or ""
    return text[:80] + ("…" if len(text) > 80 else "")


def approve_records(
    extracted_dir: Path,
    verified_dir: Path,
    authority_id: str,
    record_ids: Iterable[str],
    *,
    reviewer: str,
    now: datetime,
) -> list[tuple[RecordKind, Any]]:
    """Approve one or more records by id, writing the verified output file.

    All ids must exist in the extracted output or nothing is written.
    """
    extracted = _read_json(_authority_path(extracted_dir, authority_id))
    if extracted is None:
        raise ReviewError(f"no extraction output for '{authority_id}' in {extracted_dir}")

    located: list[tuple[RecordKind, dict[str, Any]]] = []
    missing: list[str] = []
    for record_id in record_ids:
        found = _find_in_payload(extracted, record_id)
        if found is None:
            missing.append(record_id)
            continue
        kind, index = found
        located.append((kind, extracted[_PAYLOAD_KEY_BY_KIND[kind]][index]))
    if missing:
        raise ReviewError(
            f"no record(s) {', '.join(missing)} in extraction output for '{authority_id}'"
        )

    verified = load_verified(verified_dir, authority_id)
    approved: list[tuple[RecordKind, Any]] = []
    for kind, raw in located:
        record = _MODEL_BY_KIND[kind].model_validate(raw)
        verified_meta = record.meta.model_copy(
            update={
                "status": RecordStatus.VERIFIED,
                "verified_by": reviewer,
                "verified_at": now,
            }
        )
        verified_record = record.model_copy(update={"meta": verified_meta})

        existing = verified.records(kind)
        for index, item in enumerate(existing):
            if item.id == verified_record.id:
                existing[index] = verified_record
                break
        else:
            existing.append(verified_record)
        verified.set_records(kind, existing)
        approved.append((kind, verified_record))

    write_verified(verified_dir, verified)
    return approved


def approve_all_pending(
    extracted_dir: Path,
    verified_dir: Path,
    authority_id: str,
    *,
    reviewer: str,
    now: datetime,
) -> list[tuple[RecordKind, Any]]:
    """Approve every currently-pending record (not ``needs_recheck``) at once."""
    pending_ids = [
        item.record.id
        for item in list_pending(extracted_dir, verified_dir, authority_id)
        if item.status == "pending"
    ]
    if not pending_ids:
        return []
    return approve_records(
        extracted_dir, verified_dir, authority_id, pending_ids, reviewer=reviewer, now=now
    )


def reject_record(
    extracted_dir: Path,
    authority_id: str,
    record_id: str,
    *,
    reason: str,
    reviewer: str,
) -> RecordKind:
    """Mark a record ``needs_recheck`` in the extracted file, with a reason."""
    path = _authority_path(extracted_dir, authority_id)
    payload = _read_json(path)
    if payload is None:
        raise ReviewError(f"no extraction output for '{authority_id}' in {extracted_dir}")

    found = _find_in_payload(payload, record_id)
    if found is None:
        raise ReviewError(f"no record '{record_id}' in extraction output for '{authority_id}'")
    kind, index = found
    key = _PAYLOAD_KEY_BY_KIND[kind]

    record = _MODEL_BY_KIND[kind].model_validate(payload[key][index])
    updated = record.model_copy(
        update={"meta": record.meta.model_copy(update={"status": RecordStatus.NEEDS_RECHECK})}
    )
    payload[key][index] = updated.model_dump(mode="json")
    payload.setdefault("warnings", []).append(
        f"review: '{record_id}' ({kind}) marked needs_recheck by {reviewer}: {reason}"
    )
    _write_json_atomic(path, payload)
    return kind
