"""The day and price rules, in Python (the pages) and in dates.js (the search).

Both answer "what does this room cost, and is it open?", so the last test runs
the browser's code and checks that it agrees with the site build.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from londonrooms.fee_view import (
    ALL_DAYS,
    dayless_options,
    dayless_price,
    fee_days,
    fee_for,
    fee_options,
    lowest_offer,
    offers,
    open_days,
    table_cell,
)
from londonrooms.models import FeeEntry, Room, ValidityBasis
from londonrooms.site import capacity_unit

TODAY = date(2026, 12, 24)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday")
DATES_JS = Path(__file__).parents[1] / "src/londonrooms/templates/static/dates.js"


def _fee(base: FeeEntry, amount: str, day_type: str | None, **changes: object) -> FeeEntry:
    values: dict[str, object] = {
        "amount_gbp": Decimal(amount),
        "day_type": day_type,
        "day_type_normalised": None,
        "includes": None,
        "time_band": None,
        "valid_from": date(2026, 4, 1),
        "valid_to": None,
        "validity_basis": ValidityBasis.STATED_DATE,
    }
    return base.model_copy(update=values | changes)


@pytest.mark.parametrize(
    ("wording", "days"),
    [
        ("Weekday", WEEKDAYS),
        ("Weekdays", WEEKDAYS),
        ("Any day", tuple(ALL_DAYS[:7])),
        ("Monday - Saturday", (*WEEKDAYS, "saturday")),
        ("Sunday or Public Holiday", ("sunday", "bank_holiday")),
        ("Friday (Sapphire package)", ("friday",)),
        ("Bank holidays (not including Christmas day or Good Friday)", ("bank_holiday",)),
        # Anything less than plain is left without a day, never guessed.
        ("Limited dates", ()),
        ("Friday and Saturday morning", ()),
        ("Monday to Saturday (winter promotion January to March)", ()),
        ("Bank Holidays & All Other Times, up to 20 guests", ()),
        (None, ()),
    ],
)
def test_days_are_read_only_from_plain_wording(
    fee: FeeEntry, wording: str | None, days: tuple[str, ...]
) -> None:
    assert fee_days(_fee(fee, "100", wording)) == days


@pytest.mark.parametrize(
    ("text", "tokens", "now_and_then"),
    [
        ("Monday to Friday (excluding Bank Holidays)", [*WEEKDAYS, "no_bank_holiday"], []),
        (
            "Monday or Tuesday (not available Thursday to Sunday or bank holidays)",
            ["monday", "tuesday", "no_bank_holiday"],
            [],
        ),
        ("every day", ALL_DAYS[:7], []),
        ("Monday to Friday; Saturday mornings", [*WEEKDAYS, "saturday"], []),
        ("first Tuesday of the month", [], ["tuesday"]),
        ("selected dates", [], []),
    ],
)
def test_opening_days_follow_the_councils_wording(
    room: Room, text: str, tokens: list[str], now_and_then: list[str]
) -> None:
    days = open_days(room.model_copy(update={"bookable_days": [text]}), [])
    assert (days.tokens, days.now_and_then) == (tokens, now_and_then)


def test_a_price_without_a_start_date_does_not_replace_a_dated_one(fee: FeeEntry) -> None:
    options = fee_options(
        [
            _fee(fee, "62", "Wednesday", day_type_normalised=["wednesday"]),
            _fee(
                fee,
                "145",
                "Monday to Thursday",
                day_type_normalised=["monday", "tuesday", "wednesday", "thursday"],
                valid_from=date(2026, 12, 23),
                validity_basis=ValidityBasis.AS_VERIFIED,
            ),
        ]
    )
    cheapest = fee_for(options, "wednesday", TODAY)
    assert cheapest is not None and cheapest.amount == Decimal("62")


def test_only_upcoming_fees_show_the_next_one_and_when_it_starts(fee: FeeEntry) -> None:
    fees = [
        _fee(fee, "300", "Saturday", valid_from=date(2027, 1, 1), valid_to=date(2027, 12, 31)),
        _fee(fee, "350", "Saturday", valid_from=date(2029, 1, 1), valid_to=date(2029, 12, 31)),
    ]
    cell = table_cell(fee_options(fees), ["saturday"], TODAY, [])
    assert (cell.amount, cell.stale, cell.starts) == (Decimal("300"), True, date(2027, 1, 1))


def test_a_price_that_names_no_day_can_be_searched(fee: FeeEntry) -> None:
    fees = [_fee(fee, "62", "Statutory ceremony")]
    assert fee_options(fees) == []
    (option,) = dayless_options(fees)
    assert (option.amount, list(option.days)) == (Decimal("62"), ALL_DAYS)
    price = dayless_price(fees, TODAY)
    assert price is not None and price.amount == Decimal("62")


def test_a_special_offer_counts_towards_the_cheapest_price(fee: FeeEntry) -> None:
    promotion = _fee(fee, "327.50", "Monday to Saturday (winter promotion January to March)")
    found = offers([_fee(fee, "492.50", "Saturday"), promotion])
    cheapest = lowest_offer(found, TODAY)
    assert cheapest is not None and (cheapest.amount, cheapest.days) == (Decimal("327.50"), ())
    assert lowest_offer(found, date(2025, 1, 1)) is None


@pytest.mark.parametrize(
    ("includes", "unit"),
    [
        (None, "guests"),
        ("guests", "guests"),
        ("guests (adults, babies and children), plus the couple", "people"),
        ("plus the couple", "guests"),
        ("guests, not including the couple and registration staff", "guests"),
        ("including the couple", "people"),
        ("the couple and two witnesses", "people"),
        ("22 guests plus the couple and two witnesses", "people"),
    ],
)
def test_a_capacity_that_counts_the_couple_is_not_called_guests(
    includes: str | None, unit: str
) -> None:
    assert capacity_unit(includes) == unit


_HARNESS = """
global.window = {location: {search: ""}};
global.document = {documentElement: {getAttribute: () => null}};
require(process.argv[1]);
const D = window.LondonRoomsDates;
const day = (iso) => D.parseDateInputValue(iso);
const q = (o) => Object.assign(
  {council: "", hide: [], guests: null, budget: null, budgetMin: null,
   date: null, openOnly: true}, o);
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const room = (o) => Object.assign(
  {council: "", area: "", type: null, capacity: null, days: [], unclear: [], options: []}, o);
console.log(JSON.stringify({
  fees: input.dates.map((iso) => { const f = D.feeOn(input.options, day(iso));
    return f.status === "ok" ? f.amount : null; }),
  upcoming: D.feeOn(input.future, day("2026-12-26")),
  last: D.feeOn(input.ended, day("2027-06-05")),
  unknown: D.dayStatus(room({}), day("2027-02-10")).state,
  unknownHidden: D.searchReason(room({}), q({date: day("2027-02-10")})),
  closedHidden: D.searchReason(room({days: ["friday"]}), q({date: day("2027-02-10")})),
  someWeeks: D.dayStatus(room({someWeeks: ["tuesday"]}), day("2027-02-09")).state,
  easterMonday: ["bank_holiday", "no_bank_holiday", "monday"].map((t) =>
    D.dayStatus(room({days: ["monday", t]}), day("2027-03-29")).state),
  christmas: D.dayStatus(room({days: ["friday", "bank_holiday"]}), day("2026-12-25")).state,
  belfast: [undefined, "northern-ireland"].map((c) => D.isBankHoliday(day("2027-07-12"), c)),
  offer: [D.quoteFor(input.offer, null).amount, D.quoteFor(input.offer, null).offer,
    D.quoteFor(input.offer, day("2027-02-13")).amount],
  budget: D.searchReason(room({options: input.dayless}), q({budget: 100})),
}));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to run the page's script")
def test_the_browser_search_follows_the_same_rules(fee: FeeEntry) -> None:
    options = fee_options(
        [
            _fee(fee, "221", "Weekday", valid_to=date(2027, 3, 31)),
            _fee(fee, "240", "Weekday", valid_from=date(2027, 4, 1)),
            _fee(fee, "243", "Saturday"),
            _fee(fee, "1093", "Bank holidays"),
            _fee(
                fee,
                "200",
                "Saturday",
                valid_from=date(2026, 12, 1),
                validity_basis=ValidityBasis.AS_VERIFIED,
            ),
        ]
    )
    dates = ["2027-02-10", "2027-04-07", "2027-02-13", "2027-02-14", "2027-03-29"]
    tokens = ["wednesday", "wednesday", "saturday", "sunday", "bank_holiday"]
    future = [
        _fee(fee, "350", "Saturday", valid_from=date(2029, 1, 1)),
        _fee(fee, "300", "Saturday", valid_from=date(2027, 1, 1)),
    ]
    ended = [
        _fee(fee, "1338", "Saturday", valid_to=date(2027, 3, 31)),
        _fee(fee, "1113", "Saturday", valid_to=date(2027, 3, 31)),
    ]
    # Whatever day the test runs: these two have no end date.
    offered = [_fee(fee, "312", "Saturday"), _fee(fee, "168.50", "Limited availability")]
    payload = {
        "options": [o.to_json() for o in options],
        "future": [o.to_json() for o in fee_options(future)],
        "ended": [o.to_json() for o in fee_options(ended)],
        "dayless": [o.to_json() for o in dayless_options([_fee(fee, "62", "Statutory")])],
        "offer": [o.to_json() for o in [*fee_options(offered), *offers(offered)]],
        "dates": dates,
    }
    run = subprocess.run(
        ["node", "-e", _HARNESS, str(DATES_JS)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    seen = json.loads(run.stdout)
    built = [
        fee_for(options, token, date.fromisoformat(iso))
        for token, iso in zip(tokens, dates, strict=True)
    ]
    assert seen["fees"] == [float(o.amount) if o else None for o in built]
    assert seen["fees"] == [221, 240, 200, None, 1093]
    assert seen["upcoming"]["latest"] == 300
    assert seen["last"]["latest"] == 1113
    # Days the council does not state are never reported as closed.
    assert (seen["unknown"], seen["unknownHidden"], seen["closedHidden"]) == (
        "unknown",
        None,
        "closed",
    )
    assert seen["someWeeks"] == "check"
    assert seen["easterMonday"] == ["yes", "no", "check"]
    assert seen["christmas"] == "check"
    assert seen["belfast"] == [False, True]
    # An offer is the cheapest price, but is not promised for a given date.
    assert seen["offer"] == [168.5, True, 312]
    assert seen["budget"] is None


def test_the_live_site_covers_every_region() -> None:
    from londonrooms.regions import LIVE_EXTRA_REGIONS, REGIONS

    assert {"london", *LIVE_EXTRA_REGIONS} == set(REGIONS)
    assert len(LIVE_EXTRA_REGIONS) == len(set(LIVE_EXTRA_REGIONS))
