"""Which published fee applies on which day and date, for display.

Councils publish fees for groups of days ("Tuesday to Friday", "Thursday",
"Sundays") and for periods (a fee year, or "from 1 April 2027"). The
comparison table has wider day columns (Mon–Thu, Fri, Sat, Sun / bank
holiday), so a fee must never be shown as covering days it does not cover:
a Thursday-only fee is labelled "Thu only", and a column whose days have
different prices says "from" with the day-by-day detail.

For a given date the fee is the cheapest option for that day that is valid on
the date; when a later fee year starts, it replaces the earlier one from its
start date. Nothing here invents a price: when no fee is valid on a date the
answer is "not published yet", with the latest published fee only as a guide.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from londonrooms.models import FeeEntry, Room

DAY_ORDER = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ALL_DAYS = [*DAY_ORDER, "bank_holiday"]
DAY_SHORT = {
    "monday": "Mon",
    "tuesday": "Tue",
    "wednesday": "Wed",
    "thursday": "Thu",
    "friday": "Fri",
    "saturday": "Sat",
    "sunday": "Sun",
    "bank_holiday": "Bank hol.",
}

#: The comparison table's day columns.
TABLE_COLUMNS: list[tuple[str, list[str]]] = [
    ("Mon–Thu", ["monday", "tuesday", "wednesday", "thursday"]),
    ("Friday", ["friday"]),
    ("Saturday", ["saturday"]),
    ("Sun / bank holiday", ["sunday", "bank_holiday"]),
]

#: Fee wording that says the venue itself costs extra (registrar-only fees).
_EXCLUDES_HIRE_RE = re.compile(
    r"hire (fee )?(for|of) the venue is not included"
    r"|venue hire (fee )?(is )?(not included|extra|separate|payable separately)"
    r"|does not include (the )?(venue|room) hire",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FeeOption:
    """One priced fee, reduced to what the day/date logic needs."""

    days: tuple[str, ...]
    amount: Decimal
    valid_from: date | None
    valid_to: date | None
    label: str | None
    excludes_hire: bool

    def valid_on(self, on: date) -> bool:
        return (self.valid_from is None or self.valid_from <= on) and (
            self.valid_to is None or on <= self.valid_to
        )

    def to_json(self) -> list[Any]:
        """Compact form for the pages' scripts: [days, amount, from, to, excludes_hire]."""
        return [
            list(self.days),
            float(self.amount),
            self.valid_from.isoformat() if self.valid_from else None,
            self.valid_to.isoformat() if self.valid_to else None,
            self.excludes_hire,
        ]


def excludes_hire(fee: FeeEntry) -> bool:
    return any(text and _EXCLUDES_HIRE_RE.search(text) for text in (fee.includes, fee.day_type))


def fee_options(fees: Iterable[FeeEntry]) -> list[FeeOption]:
    """Every fee with an amount and known days. Others cannot be put on a day."""
    return [
        FeeOption(
            days=tuple(day for day in ALL_DAYS if day in fee.day_type_normalised),
            amount=fee.amount_gbp,
            valid_from=fee.valid_from,
            valid_to=fee.valid_to,
            label=fee.day_type,
            excludes_hire=excludes_hire(fee),
        )
        for fee in fees
        if fee.amount_gbp is not None and fee.day_type_normalised
    ]


def options_on(options: list[FeeOption], day: str, on: date) -> list[FeeOption]:
    """Options for ``day`` valid on ``on``; a later fee year replaces an earlier one."""
    valid = [o for o in options if day in o.days and o.valid_on(on)]
    if not valid:
        return []
    latest = max((o.valid_from or date.min) for o in valid)
    return [o for o in valid if (o.valid_from or date.min) == latest]


def fee_for(options: list[FeeOption], day: str, on: date) -> FeeOption | None:
    """The cheapest fee for ``day`` on date ``on``, if one is published."""
    candidates = options_on(options, day, on)
    return min(candidates, key=lambda o: o.amount) if candidates else None


def last_published(options: list[FeeOption], day: str) -> FeeOption | None:
    """The most recent fee for ``day`` whatever its dates: a guide when none is current."""
    for_day = [o for o in options if day in o.days]
    if not for_day:
        return None
    latest = max((o.valid_from or date.min) for o in for_day)
    return min((o for o in for_day if (o.valid_from or date.min) == latest), key=lambda o: o.amount)


# --------------------------------------------------------------------------- #
# Days the room takes ceremonies on
# --------------------------------------------------------------------------- #

_DAY_RANGE_RE = re.compile(
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"\s*(?:to|-|–|—)\s*"
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
)


def expand_day_text(text: str) -> set[str]:
    """Canonical day tokens implied by one free-text ``bookable_days`` entry."""
    lowered = text.lower()
    days: set[str] = set()
    if "bank holiday" in lowered:
        days.add("bank_holiday")
    for match in _DAY_RANGE_RE.finditer(lowered):
        start, end = DAY_ORDER.index(match.group(1)), DAY_ORDER.index(match.group(2))
        if start <= end:
            days.update(DAY_ORDER[start : end + 1])
        else:
            days.update(DAY_ORDER[start:] + DAY_ORDER[: end + 1])
    if not days - {"bank_holiday"}:
        days.update(day for day in DAY_ORDER if day in lowered)
    return days


@dataclass(frozen=True)
class OpenDays:
    """Days a room holds ceremonies, and days where the council contradicts itself."""

    days: list[str]
    #: Days with a published fee that the room's stated bookable days leave out.
    unclear: list[str]
    #: The council's own wording for the bookable days, when it gives one.
    stated: str | None


def open_days(room: Room, options: list[FeeOption]) -> OpenDays:
    """The room's stated bookable days win; fees on other days are flagged.

    Without stated bookable days, the days with a published fee are used.
    Bank holidays are only treated as open when a fee or the text says so.
    """
    fee_days = {day for option in options for day in option.days}
    stated_days: set[str] = set()
    for text in room.bookable_days or []:
        stated_days.update(expand_day_text(text))
    stated_weekdays = stated_days - {"bank_holiday"}
    if not stated_weekdays:
        days = fee_days | stated_days
        unclear: set[str] = set()
    else:
        # Bank holidays fall on weekdays, so "Monday to Saturday" neither
        # rules them in nor out: keep a published bank-holiday fee.
        days = stated_days | (fee_days & {"bank_holiday"})
        unclear = (fee_days - {"bank_holiday"}) - stated_weekdays
    stated = "; ".join(room.bookable_days) if room.bookable_days else None
    return OpenDays(
        days=[d for d in ALL_DAYS if d in days],
        unclear=[d for d in ALL_DAYS if d in unclear],
        stated=stated,
    )


# --------------------------------------------------------------------------- #
# Table cells
# --------------------------------------------------------------------------- #


def day_span(days: list[str]) -> str:
    """'Mon', 'Tue–Thu', 'Mon, Wed' — consecutive weekdays joined with a dash."""
    groups: list[list[str]] = []
    for day in days:
        if (
            groups
            and day in DAY_ORDER
            and groups[-1][-1] in DAY_ORDER
            and DAY_ORDER.index(day) == DAY_ORDER.index(groups[-1][-1]) + 1
        ):
            groups[-1].append(day)
        else:
            groups.append([day])
    return ", ".join(
        DAY_SHORT[g[0]] if len(g) == 1 else f"{DAY_SHORT[g[0]]}–{DAY_SHORT[g[-1]]}" for g in groups
    )


def money(amount: Decimal) -> str:
    """£1,234 or £61.50 — pence only when there are any."""
    text = f"{amount:,.2f}"
    return "£" + (text[:-3] if text.endswith(".00") else text)


@dataclass(frozen=True)
class TableCell:
    """One day-column cell of the comparison table."""

    amount: Decimal | None = None
    #: Shown under the price: "Thu only", "from", or "".
    note: str = ""
    #: Day-by-day detail, for the cell's tooltip.
    detail: str = ""
    excludes_hire: bool = False
    #: Some of these fees fall on days the council says the room is closed.
    conflict: bool = False
    #: No fee is valid today: these are the last published fees, now ended
    #: (or not started yet), shown only as a guide.
    stale: bool = False


def table_cell(
    options: list[FeeOption], column_days: list[str], on: date, unclear: list[str]
) -> TableCell:
    """The cell for one day column, using the fees valid on ``on`` (the build date)."""
    per_day = {day: fee_for(options, day, on) for day in column_days}
    stated = {day: option for day, option in per_day.items() if option is not None}
    stale = False
    if not stated:
        guide = {day: last_published(options, day) for day in column_days}
        stated = {day: option for day, option in guide.items() if option is not None}
        stale = bool(stated)
    if not stated:
        return TableCell()
    lowest = min(option.amount for option in stated.values())
    # Group days by price, in day order, for the detail line.
    by_amount: dict[Decimal, list[str]] = {}
    for day in column_days:
        if day in stated:
            by_amount.setdefault(stated[day].amount, []).append(day)
    detail = " · ".join(f"{day_span(days)} {money(amount)}" for amount, days in by_amount.items())
    weekdays = [d for d in column_days if d != "bank_holiday"]
    stated_weekdays = [d for d in weekdays if d in stated]
    if stated_weekdays and len(stated_weekdays) < len(weekdays):
        note = f"{day_span(stated_weekdays)} only"
    elif not stated_weekdays:
        note = f"{day_span(list(stated))} only"
    elif len(by_amount) > 1:
        note = "from"
    else:
        note = ""
    return TableCell(
        amount=lowest,
        note=note,
        detail=detail,
        excludes_hire=any(option.excludes_hire for option in stated.values()),
        conflict=any(day in unclear for day in stated),
        stale=stale,
    )
