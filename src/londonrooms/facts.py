"""Council facts (phone, email, notice fee) and room facts (step-free access,
music, personal vows), recorded by reading council pages.

These facts are recorded by hand from stored page snapshots, in one reviewed
YAML file per council (``data/facts/<authority-id>.yaml``), rather than by the
page extractor. Recording a file:

* finds the newest stored snapshot of each entry's page (``data/raw``),
* checks that the entry's snippet is on that page, word for word, and that
  the snippet itself contains the value it supports (the phone number, the
  email address, the amount), so a fact cannot drift from its evidence,
* writes ``meta.status=unverified`` records into
  ``data/extracted/<authority-id>.json`` under ``council_facts`` and
  ``room_facts``, where ``londonrooms review`` approves them like any record.

Nothing here is inferred: an entry exists only when a page states the fact.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from londonrooms.extraction import document_from_snapshot
from londonrooms.models import (
    CouncilFact,
    ExtractionConfidence,
    RecordMeta,
    RoomFact,
)
from londonrooms.provenance import check_snippet
from londonrooms.snapshots import SnapshotMeta, SnapshotStore

#: Recorded in ``meta.extraction_model`` so a reviewer knows how the fact was read.
RECORDED_BY = "claude-code (read by hand from stored snapshots)"


_ALLOWED_KEYS = {
    "fact",
    "url",
    "snippet",
    "value",
    "label",
    "day_type",
    "amount_gbp",
    "valid_from",
    "valid_to",
    "validity_text",
    "validity_basis",
    "rooms",
    "condition",
}


class FactsError(Exception):
    """A facts file that cannot be recorded: bad entry, missing page, or a
    snippet that is not on the page."""


@dataclass
class RecordedFacts:
    authority_id: str
    council_facts: list[CouncilFact] = field(default_factory=list)
    room_facts: list[RoomFact] = field(default_factory=list)


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _amount_in(snippet: str, amount: Decimal) -> bool:
    """True when the snippet states ``amount`` as a pound figure."""
    for match in re.finditer(r"£\s?([\d,]+(?:\.\d{1,2})?)", snippet):
        if Decimal(match.group(1).replace(",", "")) == amount:
            return True
    return False


def _stable_id(prefix: str, *parts: object) -> str:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:10]
    return f"{prefix}-{digest}"


def _find_snapshot(store: SnapshotStore, authority_id: str, url: str) -> SnapshotMeta:
    meta = store.latest(authority_id, url)
    if meta is None:
        # The page may have been saved under its address after redirects.
        root = store.raw_dir / authority_id
        for meta_path in root.glob("*/*.meta.json"):
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            if raw.get("final_url") == url:
                meta = store.latest(authority_id, raw["url"])
                break
    if meta is None or not meta.ok:
        raise FactsError(f"{authority_id}: no usable stored snapshot of {url}")
    return meta


def record_facts_file(
    path: Path, store: SnapshotStore, *, authority_name: str, known_room_ids: set[str]
) -> RecordedFacts:
    """Read one ``data/facts/<authority-id>.yaml`` file and build its records."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    authority_id = path.stem
    result = RecordedFacts(authority_id=authority_id)
    texts: dict[str, tuple[SnapshotMeta, str]] = {}

    def page(url: str) -> tuple[SnapshotMeta, str]:
        if url not in texts:
            meta = _find_snapshot(store, authority_id, url)
            document = document_from_snapshot(store, meta, authority_name=authority_name)
            texts[url] = (meta, document.text)
        return texts[url]

    for number, entry in enumerate(data.get("facts", []), start=1):
        where = f"{path.name} entry {number}"
        unknown_keys = set(entry) - _ALLOWED_KEYS if isinstance(entry, dict) else set()
        if unknown_keys:
            raise FactsError(f"{where}: unknown key(s) {', '.join(sorted(map(str, unknown_keys)))}")
        try:
            url = entry["url"]
            snippet = entry["snippet"]
            fact = entry["fact"]
        except (KeyError, TypeError) as exc:
            raise FactsError(f"{where}: needs url, snippet and fact") from exc
        meta, text = page(url)
        match = check_snippet(snippet, text)
        if not match.found:
            raise FactsError(f"{where}: snippet not on the page {url}: {match.missing_parts}")

        common: dict[str, Any] = {
            "source_url": meta.final_url or meta.url,
            "source_snippet": snippet,
            "fetched_at": meta.fetched_at,
            "meta": RecordMeta(
                extraction_model=RECORDED_BY,
                extraction_confidence=ExtractionConfidence.HIGH,
            ),
        }
        if fact in ("phone", "email", "notice_fee"):
            value = entry.get("value")
            amount = entry.get("amount_gbp")
            if fact == "phone" and (value is None or _digits(value) not in _digits(snippet)):
                raise FactsError(f"{where}: the snippet does not contain the number {value}")
            if fact == "email" and (value is None or value.lower() not in snippet.lower()):
                raise FactsError(f"{where}: the snippet does not contain {value}")
            if fact == "notice_fee" and (
                amount is None or not _amount_in(snippet, Decimal(str(amount)))
            ):
                raise FactsError(f"{where}: the snippet does not state £{amount}")
            valid_from = entry.get("valid_from")
            if entry.get("validity_basis") == "as_verified" and valid_from is None:
                # No date on the page: valid from the day it was read, as for
                # ceremony fees (ValidityBasis.AS_VERIFIED).
                valid_from = meta.fetched_at[:10]
            record = CouncilFact(
                id=_stable_id(
                    f"{authority_id}-{fact.replace('_', '-')}", url, snippet, value, amount
                ),
                authority_id=authority_id,
                fact=fact,
                label=entry.get("label"),
                value=value,
                day_type=entry.get("day_type"),
                amount_gbp=Decimal(str(amount)) if amount is not None else None,
                valid_from=valid_from,
                valid_to=entry.get("valid_to"),
                validity_text=entry.get("validity_text"),
                validity_basis=entry.get("validity_basis"),
                **common,
            )
            result.council_facts.append(record)
        elif fact in ("step_free_access", "music", "personal_vows"):
            room_ids = entry.get("rooms") or []
            unknown = [room_id for room_id in room_ids if room_id not in known_room_ids]
            if unknown:
                raise FactsError(f"{where}: unknown room id(s) {', '.join(unknown)}")
            if not isinstance(entry.get("value"), bool):
                raise FactsError(f"{where}: value must be true or false")
            room_fact = RoomFact(
                id=_stable_id(
                    f"{authority_id}-{fact.replace('_', '-')}", url, snippet, sorted(room_ids)
                ),
                authority_id=authority_id,
                room_ids=room_ids,
                fact=fact,
                value=entry["value"],
                condition=entry.get("condition"),
                **common,
            )
            result.room_facts.append(room_fact)
        else:
            raise FactsError(f"{where}: unknown fact {fact!r}")
    return result


def write_into_extracted(extracted_dir: Path, recorded: RecordedFacts, *, now: datetime) -> Path:
    """Replace the council's ``council_facts`` / ``room_facts`` in its extracted file."""
    path = extracted_dir / f"{recorded.authority_id}.json"
    if not path.is_file():
        raise FactsError(f"no extraction output for {recorded.authority_id} in {extracted_dir}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["council_facts"] = [r.model_dump(mode="json") for r in recorded.council_facts]
    payload["room_facts"] = [r.model_dump(mode="json") for r in recorded.room_facts]
    payload["facts_recorded_at"] = now.isoformat()
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)
    return path
