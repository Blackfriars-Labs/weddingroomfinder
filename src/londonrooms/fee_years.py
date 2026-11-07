"""The documented fee-year convention.

Many councils publish fees for a two-year label such as ``2026-27`` or
``2026/27`` without exact dates. The project rule is never to invent a period,
so this module recognises **only** those two-year labels and maps them to the
UK financial year: 1 April to 31 March.

Single years (``2026``), month-only ranges (``April 2026 to March 2027``) and
ambiguous text containing more than one fee year are deliberately not parsed.
The extraction pipeline records the page's wording in ``validity_text`` and
marks derived dates with ``validity_basis=fee_year``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

_FEE_YEAR_RE = re.compile(
    r"(?<!\d)(?P<start>20\d{2})\s*(?:-|/|–|—|to)\s*"
    r"(?P<end>20\d{2}|\d{2})(?!\d)(?![/-]\d)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FeeYear:
    """A two-year fee label and the period the convention assigns to it."""

    label: str
    start_year: int
    end_year: int
    valid_from: date
    valid_to: date


def parse_fee_year(text: str) -> FeeYear | None:
    """Return the fee year in ``text``, or ``None`` when it is not unambiguous."""
    normalised = unicodedata.normalize("NFKC", text)
    matches = list(_FEE_YEAR_RE.finditer(normalised))
    if not matches:
        return None

    years: dict[int, FeeYear] = {}
    for match in matches:
        start = int(match.group("start"))
        end = _end_year(start, match.group("end"))
        if end is None:
            continue
        years.setdefault(
            start,
            FeeYear(
                label=re.sub(r"\s+", " ", match.group(0)).strip(),
                start_year=start,
                end_year=end,
                valid_from=date(start, 4, 1),
                valid_to=date(end, 3, 31),
            ),
        )

    if len(years) != 1:
        return None
    return next(iter(years.values()))


def _end_year(start: int, raw: str) -> int | None:
    end = int(raw)
    if len(raw) == 2:
        end += (start // 100) * 100
        if end <= start:
            end += 100
    return end if end == start + 1 else None
