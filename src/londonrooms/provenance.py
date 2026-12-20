"""Snippet checking (project rule 2).

Every extracted fee and capacity must be supported by a short snippet from the
source page: either a quote, or a faithful summary with the same meaning
(project owner's decision, 20 December 2026). :func:`check_snippet` accepts:

* a quote, tolerating only cosmetic differences: whitespace, case, curly vs
  straight quotes/dashes and non-breaking spaces;
* passages joined with an ellipsis (``...`` or ``…``), each on the page;
* a summary, when every figure in it (prices, capacities, dates, times) appears
  on the page and most of its words do too. A figure is never allowed to
  differ: "£180" on the page does not support "£190".

Whether a summary keeps the page's meaning is checked by the human approver
(project rule 4); summaries are marked ``summary`` so they can be spotted.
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
    SUMMARY = "summary"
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


_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_WORD_RE = re.compile(r"[a-z]{4,}")
#: Share of a summary's words (4+ letters) that must also be on the page.
SUMMARY_WORD_SHARE = 0.6


def _figures(text: str) -> set[str]:
    """Numbers in ``text``, written one way: "£1,040.00" and "1040" both -> "1040"."""
    out = set()
    for raw in _NUMBER_RE.findall(text):
        value = raw.replace(",", "")
        if "." in value:
            value = value.rstrip("0").rstrip(".")
        out.add(value)
    return out


def is_faithful_summary(snippet: str, source_text: str) -> bool:
    """True when every figure in ``snippet`` is on the page and most of its words are."""
    figures = _figures(snippet)
    if not figures <= _figures(source_text):
        return False
    words = _WORD_RE.findall(normalise_text(snippet))
    if not words:
        return bool(figures)
    page_words = set(_WORD_RE.findall(normalise_text(source_text)))
    return sum(word in page_words for word in words) >= SUMMARY_WORD_SHARE * len(words)


def split_snippet_parts(snippet: str) -> list[str]:
    """Split a snippet on ellipses so multi-passage quotes can be checked."""
    parts = [part for part in ELLIPSIS_RE.split(snippet) if part.strip()]
    return parts or [snippet]


def check_snippet(snippet: str, source_text: str) -> SnippetMatch:
    """Check that ``snippet`` is quoted or faithfully summarised from ``source_text``."""
    match = _check_quote(snippet, source_text)
    if not match.found and is_faithful_summary(snippet, source_text):
        return SnippetMatch(snippet=snippet, found=True, method=MatchMethod.SUMMARY)
    return match


def _check_quote(snippet: str, source_text: str) -> SnippetMatch:
    """Check that ``snippet`` is quoted (cosmetic differences aside) in ``source_text``."""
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
