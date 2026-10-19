"""Verbatim-snippet checking (project rule 2).

Every extracted fee and capacity must be supported by a short excerpt of the
source page. :func:`check_snippet` verifies that the excerpt really is on the
page, tolerating only cosmetic differences: whitespace, case, curly vs straight
quotes/dashes and non-breaking spaces. Wording is never tolerated to differ.

Snippets that legitimately quote two separate passages may be joined with an
ellipsis (``...`` or ``…``); each fragment must then appear on the page.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum

ELLIPSIS_RE = re.compile(r"\s*(?:\.\.\.|\u2026)\s*")

#: Cosmetic-only replacements applied before comparison.
_COSMETIC = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u00a0": " ",
        "\u2007": " ",
        "\u202f": " ",
        "\u2009": " ",
        "\u200a": " ",
        "\u00ad": "",  # soft hyphen
        "\ufeff": "",
    }
)


class MatchMethod(StrEnum):
    EXACT = "exact"
    NORMALISED = "normalised"
    MULTIPLE_PARTS = "multiple_parts"
    NOT_FOUND = "not_found"


@dataclass(frozen=True)
class SnippetMatch:
    """Outcome of checking one snippet against the source page text."""

    snippet: str
    found: bool
    method: MatchMethod
    missing_parts: list[str] = field(default_factory=list)

    @property
    def is_low_confidence(self) -> bool:
        """A snippet that cannot be found makes the record low-confidence."""
        return not self.found


def normalise_text(value: str) -> str:
    """Normalise text for a cosmetic-only comparison."""
    text = unicodedata.normalize("NFKC", value)
    text = text.translate(_COSMETIC)
    text = text.casefold()
    return re.sub(r"\s+", " ", text).strip()


def split_snippet_parts(snippet: str) -> list[str]:
    """Split a snippet on ellipses so multi-passage quotes can be checked."""
    parts = [part for part in ELLIPSIS_RE.split(snippet) if part.strip()]
    return parts or [snippet]


def check_snippet(snippet: str, source_text: str) -> SnippetMatch:
    """Check that ``snippet`` is present in ``source_text``."""
    if snippet in source_text:
        return SnippetMatch(snippet=snippet, found=True, method=MatchMethod.EXACT)

    normalised_source = normalise_text(source_text)
    parts = split_snippet_parts(snippet)

    if len(parts) == 1:
        needle = normalise_text(parts[0])
        if needle and needle in normalised_source:
            return SnippetMatch(snippet=snippet, found=True, method=MatchMethod.NORMALISED)
        return SnippetMatch(
            snippet=snippet,
            found=False,
            method=MatchMethod.NOT_FOUND,
            missing_parts=[parts[0]],
        )

    missing = [part for part in parts if normalise_text(part) not in normalised_source]
    if missing:
        return SnippetMatch(
            snippet=snippet, found=False, method=MatchMethod.NOT_FOUND, missing_parts=missing
        )
    return SnippetMatch(snippet=snippet, found=True, method=MatchMethod.MULTIPLE_PARTS)


def apply_snippet_check(record: object, source_text: str) -> list[SnippetMatch]:
    """Check every snippet on an extracted record.

    Records whose snippet cannot be found are downgraded to
    ``extraction_confidence = low`` (verified records are never touched).
    Returns the per-snippet results.
    """
    from londonrooms.models import ExtractedRecord, ExtractionConfidence, RecordStatus

    if not isinstance(record, ExtractedRecord):  # pragma: no cover - defensive
        raise TypeError(f"expected an ExtractedRecord, got {type(record).__name__}")

    snippets: list[str] = [record.source_snippet]
    capacity_snippet = getattr(record, "capacity_source_snippet", None)
    if capacity_snippet:
        snippets.append(capacity_snippet)

    results = [check_snippet(snippet, source_text) for snippet in snippets]

    unwanted = any(result.is_low_confidence for result in results)
    if unwanted and record.meta.status is not RecordStatus.VERIFIED:
        record.meta.extraction_confidence = ExtractionConfidence.LOW
    return results
