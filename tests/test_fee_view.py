"""Tests for which fee applies on which day and date."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from londonrooms.fee_view import (
    FeeOption,
    day_span,
    expand_day_text,
    fee_for,
    fee_options,
    money,
    open_days,
    table_cell,
)
from londonrooms.models import FeeEntry, Room

TODAY = date(2026, 12, 19)
MON_THU = ["monday", "tuesday", "wednesday", "thursday"]


def _opt(
    days: tuple[str, ...],
    amount: str,
    start: str | None = None,
    end: str | None = None,
    hire: bool = False,
) -> FeeOption:
    return FeeOption(
        days=days,
        amount=Decimal(amount),
        valid_from=date.fromisoformat(start) if start else None,
        valid_to=date.fromisoformat(end) if end else None,
        label=None,
        excludes_hire=hire,
    )


def test_a_single_day_fee_is_marked_as_that_day_only() -> None:
    cell = table_cell([_opt(("thursday",), "304")], MON_THU, TODAY, [])
    assert (cell.amount, cell.note) == (Decimal("304"), "Thu only")


def test_different_prices_in_one_column_say_from_with_the_detail() -> None:
    options = [_opt(("monday",), "61"), _opt(("tuesday", "wednesday", "thursday", "friday"), "137")]
    cell = table_cell(options, MON_THU, TODAY, [])
    assert (cell.amount, cell.note) == (Decimal("61"), "from")
    assert cell.detail == "Mon £61 · Tue–Thu £137"


def test_a_later_fee_year_replaces_the_earlier_one_from_its_start() -> None:
    options = [_opt(("sunday",), "679", "2026-04-01"), _opt(("sunday",), "703.85", "2027-04-01")]
    assert fee_for(options, "sunday", date(2027, 3, 31)).amount == Decimal("679")  # type: ignore[union-attr]
    assert fee_for(options, "sunday", date(2027, 6, 6)).amount == Decimal("703.85")  # type: ignore[union-attr]


def test_no_fee_after_the_published_period_ends() -> None:
    options = [_opt(("saturday",), "595", "2026-04-01", "2027-03-31")]
    assert fee_for(options, "saturday", date(2027, 7, 17)) is None


def test_stated_bookable_days_win_and_other_fee_days_are_flagged(room: Room) -> None:
    westbury = room.model_copy(update={"bookable_days": ["Monday to Saturday"]})
    options = [_opt(("saturday",), "532"), _opt(("sunday",), "679"), _opt(("bank_holiday",), "877")]
    days = open_days(westbury, options)
    assert "sunday" not in days.days
    assert days.unclear == ["sunday"]
    assert "bank_holiday" in days.days
    cell = table_cell(options, ["sunday", "bank_holiday"], TODAY, days.unclear)
    assert cell.conflict


def test_registrar_only_fees_are_flagged() -> None:
    cell = table_cell([_opt(("saturday",), "595", hire=True)], ["saturday"], TODAY, [])
    assert cell.excludes_hire


def test_small_helpers() -> None:
    assert money(Decimal("1234.00")) == "£1,234"
    assert money(Decimal("61.5")) == "£61.50"
    assert day_span(["monday", "wednesday", "thursday"]) == "Mon, Wed–Thu"
    assert expand_day_text("Monday to Saturday") == {
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
    }


def test_when_no_fee_is_current_the_last_published_one_is_shown_as_stale() -> None:
    options = [_opt(("saturday",), "595", "2025-04-01", "2026-03-31")]
    cell = table_cell(options, ["saturday"], TODAY, [])
    assert (cell.amount, cell.stale) == (Decimal("595"), True)


def _fee(base: FeeEntry, amount: str, **changes: object) -> FeeEntry:
    return base.model_copy(update={"amount_gbp": Decimal(amount), **changes})


def test_prices_for_the_same_day_are_told_apart_in_the_councils_words(fee: FeeEntry) -> None:
    sat = {
        "day_type": "Saturday",
        "day_type_normalised": ["saturday"],
        "time_band": "last ceremony 14:30",
    }
    fees = [
        _fee(fee, "435", includes="Registration Only / Simple Ceremonies", **sat),
        _fee(fee, "730", includes="Enhanced Ceremonies", **sat),
    ]
    cell = table_cell(fee_options(fees), ["saturday"], TODAY, [])
    assert (cell.amount, cell.several) == (Decimal("435"), True)
    assert cell.lines == (
        "£435 Registration Only / Simple Ceremonies, last ceremony 14:30",
        "£730 Enhanced Ceremonies, last ceremony 14:30",
    )


def test_a_single_price_shows_its_time_limit_and_same_wording_is_not_repeated(
    fee: FeeEntry,
) -> None:
    fees = [
        _fee(
            fee,
            "500",
            day_type="Saturday",
            day_type_normalised=["saturday"],
            time_band="last ceremony 14:30",
            includes="two certificates",
        ),
    ]
    cell = table_cell(fee_options(fees), ["saturday"], TODAY, [])
    assert (cell.several, cell.lines) == (False, ("last ceremony 14:30",))


def test_the_next_price_change_is_named() -> None:
    options = [
        _opt(("friday",), "335", "2026-04-01", "2027-03-31"),
        _opt(("friday",), "367", "2027-04-01"),
    ]
    cell = table_cell(options, ["friday"], TODAY, [])
    assert (cell.amount, cell.changes_on) == (Decimal("335"), date(2027, 4, 1))
    assert table_cell(options[1:], ["friday"], date(2027, 5, 1), []).changes_on is None
