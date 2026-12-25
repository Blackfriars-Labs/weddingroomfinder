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
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from londonrooms.models import FeeEntry, Room, ValidityBasis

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
    #: What sets this price apart from others for the same day, in the
    #: council's words: a time ("before 4pm", "last ceremony 14:30") or a
    #: kind of ceremony ("Enhanced Ceremonies"). None when nothing does.
    variant: str | None = None
    #: A certificate charge the council states separately for this fee.
    certificate: Decimal | None = None
    #: The council gives no start date: ``valid_from`` is only the day we read
    #: the price, so it says nothing about replacing an earlier fee year.
    undated: bool = False

    def valid_on(self, on: date) -> bool:
        return (self.valid_from is None or self.valid_from <= on) and (
            self.valid_to is None or on <= self.valid_to
        )

    def to_json(self) -> list[Any]:
        """Compact form for the pages' scripts:
        [days, amount, from, to, excludes_hire, variant, certificate, undated]."""
        return [
            list(self.days),
            float(self.amount),
            self.valid_from.isoformat() if self.valid_from else None,
            self.valid_to.isoformat() if self.valid_to else None,
            self.excludes_hire,
            self.variant,
            float(self.certificate) if self.certificate is not None else None,
            self.undated,
        ]


def excludes_hire(fee: FeeEntry) -> bool:
    return any(text and _EXCLUDES_HIRE_RE.search(text) for text in (fee.includes, fee.day_type))


#: A charge the council adds to a room's ceremony fee on some days (bank
#: holidays, Christmas Eve...), not a ceremony fee of its own.
_SURCHARGE_RE = re.compile(
    r"(additional|extra) (charge|fee) on top of"
    r"|on top of the (standard|usual|normal) (ceremony )?fee"
    r"|\bsurcharge\b",
    re.IGNORECASE,
)


def is_surcharge(fee: FeeEntry) -> bool:
    """Whether the council words this fee as an extra charge on top of the
    ceremony fee: it is listed with the room's fees, but never compared as
    a price for the ceremony."""
    return any(text and _SURCHARGE_RE.search(text) for text in (fee.includes, fee.day_type))


def _variant(fee: FeeEntry, siblings: list[FeeEntry]) -> str | None:
    """The council's words that tell ``fee`` apart from other prices for the same day.

    What the fee includes (a kind of ceremony) when that differs between the
    day's prices, and any stated time (it limits when the ceremony can be).
    When neither tells the prices apart, the day wording does
    ("Weekday evenings").
    """
    parts: list[str] = []
    if fee.includes and any(other.includes != fee.includes for other in siblings):
        parts.append(fee.includes)
    if fee.time_band:
        parts.append(fee.time_band)
    told_apart = any(
        other.includes != fee.includes or other.time_band != fee.time_band for other in siblings
    )
    if (
        siblings
        and not told_apart
        and fee.day_type
        and any(other.day_type != fee.day_type for other in siblings)
    ):
        parts.append(fee.day_type)
    return ", ".join(parts) or None


#: The only words a day wording may hold for its days to be read from it.
_DAY_WORDING_RE = re.compile(
    r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)days?|weekdays?|weekends?"
    r"|(?:bank|public) holidays?|any day|every day|to|and|or|[-–—,/&\s])+"
)
#: Asides that do not change which days are meant: a package's name, or the
#: holidays a bank-holiday fee leaves out.
_DAY_ASIDE_RE = re.compile(r"\((?:[a-z]+ package|(?:not including|excluding) [^)]*)\)")


def fee_days(fee: FeeEntry) -> tuple[str, ...]:
    """The days a fee applies on: the recorded ones, else those its wording
    names outright ("Weekday", "Any day", "Sunday or Public Holiday").

    Wording with anything else in it (a season, a time of day, "limited
    dates") is not read: the fee stays without a day.
    """
    if fee.day_type_normalised:
        return tuple(day for day in ALL_DAYS if day in fee.day_type_normalised)
    text = _DAY_ASIDE_RE.sub("", (fee.day_type or "").lower()).strip()
    if not text or not _DAY_WORDING_RE.fullmatch(text):
        return ()
    found = expand_day_text(text)
    return tuple(day for day in ALL_DAYS if day in found)


def fee_options(fees: Iterable[FeeEntry]) -> list[FeeOption]:
    """Every fee with an amount and known days. Others cannot be put on a day."""
    return _options([(fee, days) for fee in fees if (days := fee_days(fee))])


def _options(dated: list[tuple[FeeEntry, tuple[str, ...]]]) -> list[FeeOption]:
    priced = [(fee, days) for fee, days in dated if fee.amount_gbp is not None]

    def siblings(fee: FeeEntry, days: tuple[str, ...]) -> list[FeeEntry]:
        """Other prices for one of the same days in the same fee period."""
        return [
            other
            for other, other_days in priced
            if other is not fee
            and other.amount_gbp != fee.amount_gbp
            and (other.valid_from == fee.valid_from or _undated(other) or _undated(fee))
            and set(other_days) & set(days)
        ]

    return [
        FeeOption(
            days=days,
            amount=fee.amount_gbp,  # type: ignore[arg-type]
            valid_from=fee.valid_from,
            valid_to=fee.valid_to,
            label=fee.day_type,
            excludes_hire=excludes_hire(fee),
            variant=_variant(fee, siblings(fee, days)),
            certificate=fee.certificate_fee_gbp,
            undated=_undated(fee),
        )
        for fee, days in priced
    ]


def _undated(fee: FeeEntry) -> bool:
    return fee.validity_basis is ValidityBasis.AS_VERIFIED


def _is_dayless_price(fee: FeeEntry) -> bool:
    """A ceremony price that names no day. Surcharges and registrar-attendance
    fees are not ceremony prices."""
    return (
        fee.amount_gbp is not None
        and not fee_days(fee)
        and not is_surcharge(fee)
        and not (fee.day_type and "registrar" in fee.day_type.lower())
    )


def dayless_options(fees: Iterable[FeeEntry]) -> list[FeeOption]:
    """For a room none of whose fees names a day (a £62 statutory ceremony):
    its prices, offered to the date and budget search on every day. Which days
    the room opens is a separate question (see :class:`OpenDays`)."""
    return _options([(fee, tuple(ALL_DAYS)) for fee in fees if _is_dayless_price(fee)])


def offers(fees: Iterable[FeeEntry]) -> list[FeeOption]:
    """Prices that name no plain day, at a room that also has day prices ("winter
    promotion", "limited availability"). They carry no day, so they count
    towards the room's cheapest price but never answer for a given date."""
    return _options([(fee, ()) for fee in fees if _is_dayless_price(fee)])


def lowest_offer(options: list[FeeOption], on: date) -> FeeOption | None:
    """The cheapest offer valid on ``on``."""
    return min(_in_force(options, on), key=lambda o: o.amount, default=None)


@dataclass(frozen=True)
class DaylessPrice:
    """The cheapest ceremony price among a room's fees that name no day."""

    amount: Decimal
    several: bool
    excludes_hire: bool
    #: Only fees that have ended or not yet started are known.
    stale: bool
    #: When the price is only upcoming: the day it starts.
    starts: date | None = None


def dayless_price(fees: Iterable[FeeEntry], on: date) -> DaylessPrice | None:
    """For rooms whose fees can't be put on a day ("Any day", a statutory
    ceremony, a package named per day but not read as days): their cheapest
    fee valid on ``on``, else the latest published. Surcharges and
    registrar-attendance fees are not ceremony prices and are left out."""
    options = dayless_options(fees)
    if not options:
        return None
    current = _in_force(options, on)
    stale = not current
    if stale:
        current = _guide_options(options, on)
    amounts = {option.amount for option in current}
    lowest = min(amounts)
    return DaylessPrice(
        amount=lowest,
        several=len(amounts) > 1,
        excludes_hire=any(o.excludes_hire for o in current if o.amount == lowest),
        stale=stale,
        starts=_starts(current, on),
    )


def _in_force(options: list[FeeOption], on: date) -> list[FeeOption]:
    """Options valid on ``on``. A later fee year replaces an earlier one, but a
    price the council does not date replaces nothing and stays beside it."""
    valid = [o for o in options if o.valid_on(on)]
    latest = max((o.valid_from or date.min for o in valid if not o.undated), default=None)
    return [o for o in valid if o.undated or (o.valid_from or date.min) == latest]


def _guide_options(options: list[FeeOption], on: date) -> list[FeeOption]:
    """When nothing is valid on ``on``: the last fees that have ended, else
    (none has) the next ones to start."""
    ended = [o for o in options if o.valid_to is not None and o.valid_to < on]
    if ended:
        latest = max(o.valid_from or date.min for o in ended)
        return [o for o in ended if (o.valid_from or date.min) == latest]
    if not options:
        return []
    first = min(o.valid_from or date.min for o in options)
    return [o for o in options if (o.valid_from or date.min) == first]


def _starts(options: list[FeeOption], on: date) -> date | None:
    """The start date of prices that are all still to come, else None."""
    starts = [o.valid_from for o in options if o.valid_from is not None and o.valid_from > on]
    return min(starts) if starts and len(starts) == len(options) else None


def options_on(options: list[FeeOption], day: str, on: date) -> list[FeeOption]:
    """Options for ``day`` valid on ``on``; a later fee year replaces an earlier one."""
    return _in_force([o for o in options if day in o.days], on)


def fee_for(options: list[FeeOption], day: str, on: date) -> FeeOption | None:
    """The cheapest fee for ``day`` on date ``on``, if one is published."""
    candidates = options_on(options, day, on)
    return min(candidates, key=lambda o: o.amount) if candidates else None


# --------------------------------------------------------------------------- #
# Days the room takes ceremonies on
# --------------------------------------------------------------------------- #

_DAY_RANGE_RE = re.compile(
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"\s*(?:to|-|–|—)\s*"
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
)


#: "not available Thursday to Sunday or bank holidays": days ruled out.
_NOT_AVAILABLE_RE = re.compile(r"\(?\bnot (?:available|open)\b[^);]*\)?")
#: Wording for a day the room opens on only now and then.
_NOW_AND_THEN_RE = re.compile(
    r"\b(?:first|second|third|fourth|last|one|every other|select|selected|limited)\b"
)


def expand_day_text(text: str) -> set[str]:
    """Canonical day tokens implied by one free-text ``bookable_days`` entry.

    Days the text rules out ("not available Thursday to Sunday", "excluding
    bank holidays") are not among them.
    """
    lowered = _NOT_AVAILABLE_RE.sub("", text.lower())
    without = re.sub(r"\(?(?:excluding|except) (?:bank|public) holidays?\)?", "", lowered)
    days: set[str] = set()
    if re.search(r"(?:bank|public) holiday", without):
        days.add("bank_holiday")
    if re.search(r"\b(?:any|every) day\b", without):
        days.update(DAY_ORDER)
    if "weekday" in without:
        days.update(DAY_ORDER[:5])
    if "weekend" in without:
        days.update(DAY_ORDER[5:])
    for match in _DAY_RANGE_RE.finditer(without):
        start, end = DAY_ORDER.index(match.group(1)), DAY_ORDER.index(match.group(2))
        if start <= end:
            days.update(DAY_ORDER[start : end + 1])
        else:
            days.update(DAY_ORDER[start:] + DAY_ORDER[: end + 1])
    # Days named beside a range count too ("Monday to Friday; Saturday mornings").
    days.update(day for day in DAY_ORDER if day in without)
    return days


def rules_out_bank_holidays(text: str) -> bool:
    lowered = text.lower()
    if re.search(r"(?:excluding|except) (?:bank|public) holidays?", lowered):
        return True
    ruled_out = _NOT_AVAILABLE_RE.search(lowered)
    return bool(ruled_out and "bank holiday" in ruled_out.group())


@dataclass(frozen=True)
class OpenDays:
    """Days a room holds ceremonies, and days where the council contradicts itself.

    All of ``days``, ``unclear`` and ``now_and_then`` empty means the council
    does not say which days the room opens: that is "not stated", never "closed".
    """

    days: list[str]
    #: Days with a published fee that the room's stated bookable days leave out.
    unclear: list[str]
    #: The council's own wording for the bookable days, when it gives one.
    stated: str | None
    #: Days the room opens on only some weeks ("first Tuesday of the month").
    now_and_then: list[str] = field(default_factory=list)
    #: The council says the room is closed on bank holidays.
    no_bank_holidays: bool = False

    @property
    def tokens(self) -> list[str]:
        """``days`` for the pages' scripts, with bank holidays ruled out by name."""
        return [*self.days, *(["no_bank_holiday"] if self.no_bank_holidays else [])]


def open_days(room: Room, options: list[FeeOption]) -> OpenDays:
    """The room's stated bookable days win; fees on other days are flagged.

    Without stated bookable days, the days with a published fee are used.
    Bank holidays are only treated as open when a fee or the text says so.
    """
    fee_days = {day for option in options for day in option.days}
    stated_days: set[str] = set()
    some_weeks: set[str] = set()
    texts = room.bookable_days or []
    for text in texts:
        found = expand_day_text(text)
        # "Thursday and Fridays (select Saturdays ...)" is regular except for
        # the aside, which is too fine to read: only whole entries count.
        occasional = _NOW_AND_THEN_RE.search(re.sub(r"\([^)]*\)", "", text.lower()))
        (some_weeks if occasional else stated_days).update(found)
    some_weeks -= stated_days
    no_bank_holidays = any(rules_out_bank_holidays(text) for text in texts)
    stated_weekdays = (stated_days | some_weeks) - {"bank_holiday"}
    if not stated_weekdays:
        days = fee_days | stated_days
        unclear: set[str] = set()
    else:
        # Bank holidays fall on weekdays, so "Monday to Saturday" neither
        # rules them in nor out: keep a published bank-holiday fee.
        days = stated_days | (fee_days & {"bank_holiday"})
        unclear = (fee_days - {"bank_holiday"}) - stated_weekdays
    if "bank_holiday" in days:
        no_bank_holidays = False
    stated = "; ".join(room.bookable_days) if room.bookable_days else None
    return OpenDays(
        days=[d for d in ALL_DAYS if d in days],
        unclear=[d for d in ALL_DAYS if d in unclear],
        stated=stated,
        now_and_then=[d for d in ALL_DAYS if d in some_weeks],
        no_bank_holidays=no_bank_holidays,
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
    #: When ``stale`` prices are only upcoming: the day they start.
    starts: date | None = None
    #: The prices behind the cell, one line each, with what sets them apart
    #: ("£435 Registration Only / Simple Ceremonies", "Sat £451 before 1.30pm"),
    #: or a single time limit ("last ceremony 14:30"). Empty when one plain price.
    lines: tuple[str, ...] = ()
    #: More than one price applies within the column.
    several: bool = False
    #: The next date the column's prices change (a new fee year or season).
    changes_on: date | None = None


def _choices(options: list[FeeOption]) -> tuple[tuple[Decimal, str | None], ...]:
    """Distinct (amount, variant) pairs, cheapest first."""
    return tuple(sorted({(o.amount, o.variant) for o in options}, key=lambda c: (c[0], c[1] or "")))


def _priced(amount: Decimal, variant: str | None) -> str:
    return f"{money(amount)} {variant}" if variant else money(amount)


def _day_choices(
    options: list[FeeOption], column_days: list[str], on: date
) -> tuple[dict[str, list[FeeOption]], bool]:
    """Options per day valid on ``on``; else the last published ones (stale)."""
    current = {day: options_on(options, day, on) for day in column_days}
    current = {day: found for day, found in current.items() if found}
    if current:
        return current, False
    guide = {day: _guide_options([o for o in options if day in o.days], on) for day in column_days}
    guide = {day: found for day, found in guide.items() if found}
    return guide, bool(guide)


def table_cell(
    options: list[FeeOption], column_days: list[str], on: date, unclear: list[str]
) -> TableCell:
    """The cell for one day column, using the fees valid on ``on`` (the build date)."""
    per_day, stale = _day_choices(options, column_days, on)
    if not per_day:
        return TableCell()
    choices = {day: _choices(found) for day, found in per_day.items()}
    lowest = min(c[0][0] for c in choices.values())
    # Group days that share the same prices, in day order.
    groups: dict[tuple[tuple[Decimal, str | None], ...], list[str]] = {}
    for day in column_days:
        if day in choices:
            groups.setdefault(choices[day], []).append(day)
    several = len({amount for c in choices.values() for amount, _ in c}) > 1
    by_days = tuple(
        f"{day_span(days)} " + ", ".join(_priced(amount, variant) for amount, variant in group)
        for group, days in groups.items()
    )
    if len(groups) > 1:
        lines = by_days
    else:
        (only,) = groups
        if len(only) > 1:
            lines = tuple(_priced(amount, variant) for amount, variant in only)
        else:
            lines = (only[0][1],) if only[0][1] else ()
    detail = " · ".join(by_days)
    weekdays = [d for d in column_days if d != "bank_holiday"]
    stated_weekdays = [d for d in weekdays if d in per_day]
    if stated_weekdays and len(stated_weekdays) < len(weekdays):
        note = f"{day_span(stated_weekdays)} only"
    elif not stated_weekdays:
        note = f"{day_span(list(per_day))} only"
    elif several:
        note = "from"
    else:
        note = ""
    stated = [o for found in per_day.values() for o in found]
    return TableCell(
        amount=lowest,
        note=note,
        detail=detail,
        excludes_hire=any(option.excludes_hire for option in stated),
        conflict=any(day in unclear for day in per_day),
        stale=stale,
        starts=_starts(stated, on) if stale else None,
        lines=lines,
        several=several,
        changes_on=None if stale else _next_change(options, column_days, on, choices),
    )


def _next_change(
    options: list[FeeOption],
    column_days: list[str],
    on: date,
    now: dict[str, tuple[tuple[Decimal, str | None], ...]],
) -> date | None:
    """The first later start date at which the column's published prices differ."""
    starts = sorted(
        {
            o.valid_from
            for o in options
            if o.valid_from and o.valid_from > on and set(o.days) & set(column_days)
        }
    )
    for start in starts:
        then = {day: options_on(options, day, start) for day in column_days}
        then_choices = {day: _choices(found) for day, found in then.items() if found}
        if then_choices and then_choices != now:
            return start
    return None
