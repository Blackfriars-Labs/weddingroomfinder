"""The authority registry (Phase 1): load, validate and check every region's councils.

The registry is ``data/authorities.yaml``: hand-authored, but every URL in it
must have been fetched and confirmed. This module loads it into
:class:`~londonrooms.models.Authority` objects, reports coverage gaps (an
authority with no fees page is a *finding*, not an error), and can check every
URL online with the polite client.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from londonrooms.config import Settings, get_settings
from londonrooms.fetching import FetchResult, PoliteClient
from londonrooms.models import Authority
from londonrooms.regions import LONDON, REGIONS

DEFAULT_REGISTRY_PATH = Path("data/authorities.yaml")

#: London's 33 local authorities: kept for callers that only know London.
EXPECTED_AUTHORITY_IDS: frozenset[str] = LONDON.authority_ids

#: Words that should appear on a genuinely relevant registration page.
RELEVANCE_KEYWORDS = (
    "ceremony",
    "marriage",
    "civil partnership",
    "registrar",
    "wedding",
)


class RegistryError(RuntimeError):
    """Raised when the registry file cannot be loaded."""


class UrlKind(StrEnum):
    REGISTRATION_SERVICE = "registration_service"
    FEES_PAGE = "fees_page"
    BOOKING_PAGE = "booking_page"
    #: Council pages on giving notice, contact details and access: read for
    #: council facts (phone, email, notice fee) and room facts (step-free
    #: access, music, personal vows).
    INFO_PAGE = "info_page"


class Registry:
    """An in-memory view over the authority registry."""

    def __init__(self, authorities: Iterable[Authority]) -> None:
        self.authorities: list[Authority] = list(authorities)

    @property
    def by_id(self) -> dict[str, Authority]:
        return {authority.id: authority for authority in self.authorities}

    @property
    def ids(self) -> set[str]:
        return {authority.id for authority in self.authorities}

    def get(self, authority_id: str) -> Authority:
        try:
            return self.by_id[authority_id]
        except KeyError as exc:  # pragma: no cover - defensive
            raise RegistryError(f"unknown authority id: {authority_id}") from exc

    # -- reporting ---------------------------------------------------------
    def missing_fees_pages(self) -> list[Authority]:
        """Authorities with no verified fees page yet (a finding, not a bug)."""
        return [authority for authority in self.authorities if not authority.fees_page_urls]

    def missing_registration_service_url(self) -> list[Authority]:
        return [
            authority
            for authority in self.authorities
            if authority.registration_service_url is None
        ]

    def urls(self, kinds: Iterable[UrlKind] | None = None) -> list[tuple[str, UrlKind, str]]:
        """Every ``(authority_id, kind, url)`` triple in the registry."""
        wanted = set(kinds) if kinds is not None else set(UrlKind)
        triples: list[tuple[str, UrlKind, str]] = []
        for authority in self.authorities:
            if UrlKind.REGISTRATION_SERVICE in wanted and authority.registration_service_url:
                triples.append(
                    (
                        authority.id,
                        UrlKind.REGISTRATION_SERVICE,
                        str(authority.registration_service_url),
                    )
                )
            if UrlKind.FEES_PAGE in wanted:
                triples.extend(
                    (authority.id, UrlKind.FEES_PAGE, str(url)) for url in authority.fees_page_urls
                )
            if UrlKind.BOOKING_PAGE in wanted:
                triples.extend(
                    (authority.id, UrlKind.BOOKING_PAGE, str(url))
                    for url in authority.booking_page_urls
                )
            if UrlKind.INFO_PAGE in wanted:
                triples.extend(
                    (authority.id, UrlKind.INFO_PAGE, str(url)) for url in authority.info_page_urls
                )
        return triples

    def coverage_problems(self) -> list[str]:
        """Structural problems worth failing a build over (not data gaps)."""
        problems: list[str] = []
        ids = [authority.id for authority in self.authorities]
        duplicates = sorted({authority_id for authority_id in ids if ids.count(authority_id) > 1})
        if duplicates:
            problems.append(f"duplicate authority ids: {', '.join(duplicates)}")
        problems.extend(_region_problems(self.authorities))
        for authority in self.authorities:
            if authority.served_by is not None and (
                authority.served_by == authority.id or authority.served_by not in ids
            ):
                problems.append(
                    f"{authority.id}: served_by {authority.served_by} is not another authority"
                )
            for url in authority.fees_page_urls + authority.booking_page_urls:
                if url.scheme != "https":
                    problems.append(f"{authority.id}: non-https URL {url}")
            if (
                authority.registration_service_url
                and authority.registration_service_url.scheme != "https"
            ):
                problems.append(f"{authority.id}: non-https registration URL")
        return problems


def _region_problems(authorities: list[Authority]) -> list[str]:
    """Each council sits in a known region that lists it, and London and every
    region with councils in the registry is complete. A region with none yet is
    planned and not checked."""
    problems: list[str] = []
    present: dict[str, set[str]] = {LONDON.id: set()}
    unexpected: list[str] = []
    for authority in authorities:
        region = REGIONS.get(authority.region)
        if region is None:
            problems.append(f"{authority.id}: unknown region {authority.region}")
            continue
        present.setdefault(region.id, set()).add(authority.id)
        if authority.id not in region.authority_ids:
            unexpected.append(authority.id)
    if unexpected:
        problems.append(f"unexpected authority ids: {', '.join(sorted(unexpected))}")
    for region_id, ids in present.items():
        missing = sorted(REGIONS[region_id].authority_ids - ids)
        if missing:
            problems.append(f"missing authorities: {', '.join(missing)}")
    return problems


def load_authorities(path: Path | str = DEFAULT_REGISTRY_PATH) -> list[Authority]:
    """Load and model-validate the registry file."""
    registry_path = Path(path)
    if not registry_path.exists():
        raise RegistryError(f"registry not found: {registry_path}")
    raw = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    if raw is None:
        raise RegistryError(f"registry is empty: {registry_path}")
    if not isinstance(raw, list):
        raise RegistryError(f"registry must be a YAML list of authorities: {registry_path}")

    authorities: list[Authority] = []
    problems: list[str] = []
    for index, entry in enumerate(raw):
        identifier = entry.get("id") if isinstance(entry, dict) else None
        try:
            authorities.append(Authority.model_validate(entry))
        except ValidationError as exc:
            problems.append(
                f"entry {index} ({identifier or 'no id'}): {exc.error_count()} error(s)"
            )
            problems.extend(f"    {error['loc']}: {error['msg']}" for error in exc.errors())
    if problems:
        raise RegistryError("invalid registry entries:\n" + "\n".join(problems))
    return authorities


def load_registry(path: Path | str = DEFAULT_REGISTRY_PATH) -> Registry:
    return Registry(load_authorities(path))


# --------------------------------------------------------------------------- #
# Online checking
# --------------------------------------------------------------------------- #


@dataclass
class LinkCheck:
    """Result of checking one registry URL."""

    authority_id: str
    kind: UrlKind
    url: str
    ok: bool
    status_code: int | None = None
    final_url: str | None = None
    content_type: str | None = None
    error: str | None = None
    blocked_by_robots: bool = False
    blocked_by_bot_protection: bool = False
    needs_manual_handling: bool = False
    manual_reason: str | None = None
    relevant: bool | None = None
    matched_keywords: list[str] = field(default_factory=list)

    @property
    def problem(self) -> str | None:
        """A short reason why this link is not usable, or None."""
        if self.blocked_by_robots:
            return "blocked by robots.txt"
        if self.error:
            return self.error
        if not self.ok:
            suffix = " (bot protection)" if self.blocked_by_bot_protection else ""
            return f"HTTP {self.status_code}{suffix}"
        return None

    @property
    def passed(self) -> bool:
        return self.ok


def _relevance(text: str | None) -> tuple[bool | None, list[str]]:
    if not text:
        return None, []
    lowered = text.lower()
    matched = [keyword for keyword in RELEVANCE_KEYWORDS if keyword in lowered]
    return bool(matched), matched


def check_link(client: PoliteClient, authority_id: str, kind: UrlKind, url: str) -> LinkCheck:
    result: FetchResult = client.get(url)
    relevant, matched = _relevance(result.text)
    return LinkCheck(
        authority_id=authority_id,
        kind=kind,
        url=url,
        ok=result.ok,
        status_code=result.status_code,
        final_url=result.final_url,
        content_type=result.content_type,
        error=result.error,
        blocked_by_robots=result.blocked_by_robots,
        blocked_by_bot_protection=result.blocked_by_bot_protection,
        needs_manual_handling=result.needs_manual_handling,
        manual_reason=result.manual_reason,
        relevant=relevant,
        matched_keywords=matched,
    )


def check_registry(
    registry: Registry,
    *,
    settings: Settings | None = None,
    kinds: Iterable[UrlKind] | None = None,
    transport: Any | None = None,
) -> list[LinkCheck]:
    """Check every registry URL online, politely, and return the results."""
    resolved = settings or get_settings()
    checks: list[LinkCheck] = []
    with PoliteClient(resolved, transport=transport) as client:
        for authority_id, kind, url in registry.urls(kinds):
            checks.append(check_link(client, authority_id, kind, url))
    return checks
