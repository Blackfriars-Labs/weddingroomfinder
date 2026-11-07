"""Tests for the fee-year convention: src/londonrooms/fee_years.py."""

from __future__ import annotations

from datetime import date

import pytest

from londonrooms.fee_years import parse_fee_year


@pytest.mark.parametrize(
    "text",
    [
        "2026-27",
        "2026/27",
        "2026 to 2027",
        "2026–27",  # en dash
        "2026—27",  # em dash
        "2026-2027",
        "Fees for the 2026-27 financial year apply from 1 April.",
    ],
)
def test_recognises_unambiguous_two_year_labels(text: str) -> None:
    result = parse_fee_year(text)
    assert result is not None
    assert result.start_year == 2026
    assert result.end_year == 2027
    assert result.valid_from == date(2026, 4, 1)
    assert result.valid_to == date(2027, 3, 31)


def test_two_digit_end_year_rolls_over_the_century() -> None:
    result = parse_fee_year("2099-00")
    assert result is not None
    assert result.start_year == 2099
    assert result.end_year == 2100
    assert result.valid_from == date(2099, 4, 1)
    assert result.valid_to == date(2100, 3, 31)


@pytest.mark.parametrize(
    "text",
    [
        "2026",
        "April 2026 to March 2027",
        "2026-29",
        "2026-27 and 2027-28",
        "fees may change without notice",
        "",
    ],
)
def test_rejects_ambiguous_or_non_fee_year_text(text: str) -> None:
    assert parse_fee_year(text) is None
