// Shared date helpers for the comparison table and the map.
(function () {
  "use strict";

  // --- Bank holidays, including the standard weekend substitute-day rules.
  // England & Wales: New Year's Day, Good Friday, Easter Monday, early May,
  // spring, late summer (last Monday of August), Christmas, Boxing Day.
  // Scotland (pages with <html data-holidays="scotland">): 1 and 2 January,
  // Good Friday, early May, spring, summer (first Monday of August),
  // St Andrew's Day, Christmas, Boxing Day; no Easter Monday.
  // Northern Ireland (<html data-holidays="northern-ireland">): England and
  // Wales's days plus St Patrick's Day (17 March) and the Battle of the Boyne
  // (12 July), each moved to the Monday after when it falls on a weekend.
  // Councils add local holidays of their own, which are not covered. ---

  function easterSunday(year) {
    var a = year % 19;
    var b = Math.floor(year / 100);
    var c = year % 100;
    var d = Math.floor(b / 4);
    var e = b % 4;
    var f = Math.floor((b + 8) / 25);
    var g = Math.floor((b - f + 1) / 3);
    var h = (19 * a + b - d - g + 15) % 30;
    var k = Math.floor(c / 4);
    var m = c % 4;
    var l = (32 + 2 * e + 2 * k - h - m) % 7;
    var n = Math.floor((a + 11 * h + 22 * l) / 451);
    var monthDay = h + l - 7 * n + 114;
    var month = Math.floor(monthDay / 31);
    var day = (monthDay % 31) + 1;
    return new Date(year, month - 1, day);
  }

  function addDays(date, amount) {
    var result = new Date(date.getTime());
    result.setDate(result.getDate() + amount);
    return result;
  }

  function firstMondayOfMonth(year, monthIndex) {
    var d = new Date(year, monthIndex, 1);
    var offset = (1 - d.getDay() + 7) % 7;
    d.setDate(1 + offset);
    return d;
  }

  function lastMondayOfMonth(year, monthIndex) {
    var last = new Date(year, monthIndex + 1, 0);
    var offset = (last.getDay() - 1 + 7) % 7;
    last.setDate(last.getDate() - offset);
    return last;
  }

  function newYearsDayObserved(year) {
    var d = new Date(year, 0, 1);
    if (d.getDay() === 6) return new Date(year, 0, 3);
    if (d.getDay() === 0) return new Date(year, 0, 2);
    return d;
  }

  function christmasAndBoxingDayObserved(year) {
    var christmasDay = new Date(year, 11, 25).getDay();
    if (christmasDay === 6) {
      return [new Date(year, 11, 27), new Date(year, 11, 28)];
    }
    if (christmasDay === 0) {
      return [new Date(year, 11, 27), new Date(year, 11, 26)];
    }
    if (christmasDay === 5) {
      return [new Date(year, 11, 25), new Date(year, 11, 28)];
    }
    return [new Date(year, 11, 25), new Date(year, 11, 26)];
  }

  // Two consecutive holidays (25-26 December, 1-2 January): a day that falls
  // on a weekend moves to the next weekday not already a holiday.
  function observedPair(year, monthIndex, day) {
    var taken = [];
    for (var i = 0; i < 2; i++) {
      var d = new Date(year, monthIndex, day + i);
      while (
        d.getDay() === 0 ||
        d.getDay() === 6 ||
        taken.some(function (t) { return t.getTime() === d.getTime(); })
      ) {
        d = addDays(d, 1);
      }
      taken.push(d);
    }
    return taken;
  }

  function stAndrewsDayObserved(year) {
    var d = new Date(year, 10, 30);
    if (d.getDay() === 6) return new Date(year, 11, 2);
    if (d.getDay() === 0) return new Date(year, 11, 1);
    return d;
  }

  // A single fixed-date holiday: on a weekend it moves to the next Monday.
  function nextMondayIfWeekend(year, monthIndex, day) {
    var d = new Date(year, monthIndex, day);
    if (d.getDay() === 6) return addDays(d, 2);
    if (d.getDay() === 0) return addDays(d, 1);
    return d;
  }

  function holidayCalendar() {
    var root = typeof document !== "undefined" ? document.documentElement : null;
    return (root && root.getAttribute("data-holidays")) || "england-wales";
  }

  function scottishBankHolidays(year) {
    var easter = easterSunday(year);
    return observedPair(year, 0, 1).concat([
      addDays(easter, -2),
      firstMondayOfMonth(year, 4),
      lastMondayOfMonth(year, 4),
      firstMondayOfMonth(year, 7),
      stAndrewsDayObserved(year),
    ], observedPair(year, 11, 25));
  }

  function bankHolidays(year, calendar) {
    calendar = calendar || holidayCalendar();
    if (calendar === "scotland") return scottishBankHolidays(year);
    var easter = easterSunday(year);
    var regional = calendar === "northern-ireland"
      ? [nextMondayIfWeekend(year, 2, 17), nextMondayIfWeekend(year, 6, 12)]
      : [];
    return regional.concat([
      newYearsDayObserved(year),
      addDays(easter, -2),
      addDays(easter, 1),
      firstMondayOfMonth(year, 4),
      lastMondayOfMonth(year, 4),
      lastMondayOfMonth(year, 7),
    ]).concat(christmasAndBoxingDayObserved(year));
  }

  function isSameDate(a, b) {
    return (
      a.getFullYear() === b.getFullYear() &&
      a.getMonth() === b.getMonth() &&
      a.getDate() === b.getDate()
    );
  }

  // ``calendar``: a room's own region, for pages that mix regions (shortlist);
  // the page's region when left out.
  function isBankHoliday(date, calendar) {
    var holidays = bankHolidays(date.getFullYear(), calendar);
    for (var i = 0; i < holidays.length; i++) {
      if (isSameDate(date, holidays[i])) return true;
    }
    return false;
  }

  var DAY_NAMES = [
    "sunday",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
  ];

  function parseDateInputValue(value) {
    var parts = value.split("-");
    if (parts.length !== 3) return null;
    return new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
  }

  // Which fee column applies on a date: 0 Mon–Thu, 1 Friday, 2 Saturday,
  // 3 Sunday or bank holiday.
  function feeColumnFor(date) {
    if (isBankHoliday(date) || date.getDay() === 0) return 3;
    if (date.getDay() === 6) return 2;
    if (date.getDay() === 5) return 1;
    return 0;
  }

  // Whether a room holds ceremonies on the date's day of the week.
  // room: {days, unclear, someWeeks (day tokens), calendar}. Returns a state:
  //   "yes", "no",
  //   "unknown"  the council does not say which days the room opens,
  //   "check"    it might: ``why`` says what to ask the council.
  // A day the council does not state is never reported as closed.
  function dayStatus(room, date) {
    var day = DAY_NAMES[date.getDay()];
    var days = room.days || [];
    var unclear = room.unclear || [];
    var someWeeks = room.someWeeks || [];
    if (!days.length && !unclear.length && !someWeeks.length) {
      return { state: "unknown", why: "The council does not say which days: ask when you book" };
    }
    if (isBankHoliday(date, room.calendar)) {
      var christmasDay = date.getMonth() === 11 && date.getDate() === 25;
      if (days.indexOf("bank_holiday") !== -1 && !christmasDay) return { state: "yes", why: "" };
      if (days.indexOf("no_bank_holiday") !== -1) return { state: "no", why: "Closed on bank holidays" };
      if (days.concat(unclear, someWeeks).indexOf(day) === -1 && days.indexOf("bank_holiday") === -1) {
        return { state: "no", why: "" };
      }
      return {
        state: "check",
        why: (christmasDay ? "Christmas Day" : "Bank holiday") + ": ask the council whether it holds ceremonies",
      };
    }
    if (unclear.indexOf(day) !== -1) {
      return { state: "check", why: "The council's page contradicts itself on this day" };
    }
    if (someWeeks.indexOf(day) !== -1) {
      return { state: "check", why: "Only some weeks: see the room's days" };
    }
    return { state: days.indexOf(day) !== -1 ? "yes" : "no", why: "" };
  }

  function isoOf(date) {
    var m = String(date.getMonth() + 1).padStart(2, "0");
    var d = String(date.getDate()).padStart(2, "0");
    return date.getFullYear() + "-" + m + "-" + d;
  }

  // The day token whose fees apply on a date: "bank_holiday" when the date is
  // one and the room publishes a bank-holiday fee, else the weekday.
  // Of options valid on a date: the latest fee year's, and any undated price.
  function inForce(valid) {
    var newest = valid.reduce(function (m, o) { return !o[7] && (o[2] || "") > m ? o[2] : m; }, "");
    return valid.filter(function (o) { return o[7] || (o[2] || "") === newest; });
  }

  function dayTokenFor(options, date, calendar) {
    if (isBankHoliday(date, calendar)) {
      for (var i = 0; i < options.length; i++) {
        if (options[i][0].indexOf("bank_holiday") !== -1) return "bank_holiday";
      }
    }
    return DAY_NAMES[date.getDay()];
  }

  // The fee for a date, from a room's options
  // ([days, amount, from, to, excludesHire, variant, certificate, undated]).
  // Same rule as the site build (londonrooms.fee_view): options for that day
  // valid on the date; a later fee year replaces an earlier one, but a price
  // the council does not date replaces nothing; cheapest wins.
  // Returns {status: "ok", amount, excludesHire, choices: [{amount, variant}]} | {status: "unpublished",
  // latest, latestTo} (fees for that day all end before the date, or start
  // after it) | {status: "none"} (no fee published for that day at all).
  function feeOn(options, date, calendar) {
    var token = dayTokenFor(options, date, calendar);
    var iso = isoOf(date);
    var forDay = options.filter(function (o) { return o[0].indexOf(token) !== -1; });
    if (!forDay.length) return { status: "none" };
    var valid = forDay.filter(function (o) {
      return (o[2] === null || o[2] <= iso) && (o[3] === null || iso <= o[3]);
    });
    if (!valid.length) {
      // The last fees that have ended, else the next to start; the cheapest.
      var ended = forDay.filter(function (o) { return o[3] !== null && o[3] < iso; });
      var latest = (ended.length ? ended : forDay).reduce(function (m, o) {
        var a = o[2] || "", b = m[2] || "";
        if (a === b) return o[1] < m[1] ? o : m;
        return (ended.length ? a > b : a < b) ? o : m;
      });
      return {
        status: "unpublished",
        latest: latest[1],
        latestTo: latest[3],
        latestFrom: latest[2],
        latestExcludesHire: !!latest[4],
      };
    }
    var current = inForce(valid);
    var best = current.reduce(function (m, o) { return o[1] < m[1] ? o : m; });
    // Every distinct price that day, cheapest first, with what sets it apart.
    var seen = {};
    var choices = current
      .slice()
      .sort(function (a, b) { return a[1] - b[1]; })
      .filter(function (o) {
        var key = o[1] + "|" + (o[5] || "") + "|" + (o[6] || "");
        if (seen[key]) return false;
        seen[key] = true;
        return true;
      })
      .map(function (o) {
        return { amount: o[1], variant: o[5] || null, excludesHire: !!o[4], certificate: o[6] == null ? null : o[6] };
      });
    return { status: "ok", amount: best[1], excludesHire: !!best[4], choices: choices };
  }

  // The cheapest option valid today (offers that name no day included), for a budget with no date picked, or null.
  function cheapestOptionToday(options) {
    var iso = isoOf(new Date());
    var best = null;
    options.forEach(function (o) {
      if ((o[2] === null || o[2] <= iso) && (o[3] === null || iso <= o[3]) && (best === null || o[1] < best[1])) {
        best = o;
      }
    });
    return best;
  }

  function cheapestToday(options) {
    var best = cheapestOptionToday(options);
    return best ? best[1] : null;
  }

  // The price that answers "what would this cost?", shared by the table and
  // the map: that date's fee (the last published one as a guide when the
  // date's fee year is not out yet), else the cheapest fee valid today.
  // Returns {amount, excludesHire, unpublished} or null when none is stated.
  function quoteFor(options, date, calendar) {
    if (date) {
      var on = feeOn(options, date, calendar);
      if (on.status === "ok") return { amount: on.amount, excludesHire: on.excludesHire, unpublished: false };
      if (on.status === "unpublished") {
        return { amount: on.latest, excludesHire: on.latestExcludesHire, unpublished: true };
      }
      return null;
    }
    var best = cheapestOptionToday(options);
    // An option that names no day is a special offer.
    return best ? { amount: best[1], excludesHire: !!best[4], unpublished: false, offer: !best[0].length } : null;
  }

  function formatPounds(value) {
    var fixed = Number(value).toFixed(2).replace(/\.00$/, "");
    var parts = fixed.split(".");
    parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return "£" + parts.join(".");
  }

  function niceDate(iso) {
    if (!iso) return "";
    var p = iso.split("-");
    var months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
    return Number(p[2]) + " " + months[Number(p[1]) - 1] + " " + p[0];
  }

  // --- Search shared between the table and the map, kept in the URL ---
  // ?date=YYYY-MM-DD&guests=N&budgetmin=N&budget=N&council=Name&hide=statutory,venue_hire
  function readSearch() {
    var params = new URLSearchParams(window.location.search);
    return {
      q: params.get("q") || "",
      date: params.get("date") || "",
      guests: params.get("guests") || "",
      budget: params.get("budget") || "",
      budgetMin: params.get("budgetmin") || "",
      council: params.get("council") || "",
      hide: (params.get("hide") || "").split(",").filter(Boolean),
      sort: params.get("sort") || "",
      // "Only rooms open that day" is on unless the URL says open=all.
      openOnly: params.get("open") !== "all",
    };
  }

  // A guests field as a number of people, or null; says when it is not one.
  function guestsFrom(input, error) {
    if (!input) return null;
    var n = Number(input.value);
    var typed = input.value !== "" || !!(input.validity && input.validity.badInput);
    var good = input.value !== "" && n >= 1 && Math.floor(n) === n;
    if (error) error.hidden = !typed || good;
    input.setAttribute("aria-invalid", typed && !good ? "true" : "false");
    return good ? n : null;
  }

  function writeSearch(state) {
    var params = new URLSearchParams();
    if (state.q) params.set("q", state.q);
    if (state.date) params.set("date", state.date);
    if (state.guests) params.set("guests", state.guests);
    if (state.budgetMin) params.set("budgetmin", state.budgetMin);
    if (state.budget) params.set("budget", state.budget);
    if (state.council) params.set("council", state.council);
    if (state.hide && state.hide.length) params.set("hide", state.hide.join(","));
    if (state.sort) params.set("sort", state.sort);
    if (state.openOnly === false) params.set("open", "all");
    var query = params.toString();
    carrySearch(query);
    // A shared shortlist's rooms, and the region a shared page was reached
    // from, stay in its own address only.
    var own = new URLSearchParams(window.location.search);
    ["rooms", "region"].forEach(function (key) { if (own.get(key)) params.set(key, own.get(key)); });
    query = params.toString();
    var url = window.location.pathname + (query ? "?" + query : "") + window.location.hash;
    window.history.replaceState(null, "", url);
  }

  // Carry the search to the other pages' links: "?date=..." on every
  // [data-keeps-search] link, before any #part.
  function carrySearch(query) {
    var links = document.querySelectorAll("a[data-keeps-search]");
    for (var i = 0; i < links.length; i++) {
      var parts = links[i].getAttribute("href").split("#");
      var base = parts[0].split("?")[0];
      // A link to a shared page also says which region it was followed from.
      var from = /[?&](region=[^&]*)/.exec(parts[0]);
      var all = [query, from && from[1]].filter(Boolean).join("&");
      links[i].setAttribute("href", base + (all ? "?" + all : "") + (parts[1] ? "#" + parts[1] : ""));
    }
  }

  // --- One search rule for the table and the map ---
  // room: {id, council, area, type, capacity (number|null), days, unclear, options}
  // q: {date (Date|null), guests, budgetMin, budget (max) (numbers|null), council ("", "area:X"
  // or a name), hide (room types unticked), openOnly,
  // names (ids of the rooms a typed name leaves, or null)}
  // Returns why the room is not shown (a SEARCH_REASONS key), or null.
  // Unpublished values never pass a set criterion.
  var SEARCH_REASONS = {
    "too-small": "too small for your guests",
    "no-capacity": "capacity not published",
    closed: "not open on that day of the week",
    "over-budget": "over your budget",
    "under-budget": "below your minimum budget",
    "no-fee": "no fee published for that day",
    "venue-hire": "need separate venue hire, not in the price",
    council:
      "outside the part of " +
      (document.documentElement.getAttribute("data-region") || "London") +
      " you chose",
    type: "kinds of ceremony you unticked",
  };

  function searchReason(room, q) {
    // Not in SEARCH_REASONS: "125 with other names" would tell nobody anything.
    if (q.names && !q.names[room.id]) return "name";
    if (q.council) {
      var inPlace = q.council.indexOf("area:") === 0
        ? room.area === q.council.slice(5)
        : room.council === q.council;
      if (!inPlace) return "council";
    }
    if (room.type && q.hide.indexOf(room.type) !== -1) return "type";
    if (q.guests !== null) {
      if (room.capacity === null) return "no-capacity";
      if (room.capacity < q.guests) return "too-small";
    }
    // Only rooms known to be closed: "not stated" and "check" stay in view, marked.
    if (q.date && q.openOnly && dayStatus(room, q.date).state === "no") return "closed";
    var min = q.budgetMin == null ? null : q.budgetMin;
    var max = q.budget == null ? null : q.budget;
    if (min !== null || max !== null) {
      var quote = quoteFor(room.options, q.date, room.calendar);
      if (!quote) return "no-fee";
      if (max !== null && quote.amount > max) return "over-budget";
      // The venue hire is not in the price, so the total is only known to be
      // at least that price: it passes a minimum it already reaches, and
      // cannot be checked against anything else.
      if (quote.excludesHire && (max !== null || quote.amount < min)) return "venue-hire";
      if (min !== null && quote.amount < min) return "under-budget";
    }
    return null;
  }

  function isSearching(q) {
    return !!q.names || q.guests !== null || q.budget != null || q.budgetMin != null || !!q.council || q.hide.length > 0 || !!(q.date && q.openOnly);
  }

  // "Not shown: 3 too small for your guests · 2 over your budget." (or "")
  function hiddenSummary(reasons, extra) {
    var parts = [];
    Object.keys(SEARCH_REASONS).forEach(function (key) {
      if (reasons[key]) parts.push(reasons[key] + " " + SEARCH_REASONS[key]);
    });
    (extra || []).forEach(function (text) { parts.push(text); });
    return parts.length ? "Not shown: " + parts.join(" \u00b7 ") + "." : "";
  }

  window.LondonRoomsDates = {
    searchReason: searchReason,
    isSearching: isSearching,
    hiddenSummary: hiddenSummary,
    SEARCH_REASONS: SEARCH_REASONS,
    feeOn: feeOn,
    cheapestToday: cheapestToday,
    quoteFor: quoteFor,
    formatPounds: formatPounds,
    niceDate: niceDate,
    readSearch: readSearch,
    writeSearch: writeSearch,
    guestsFrom: guestsFrom,
    isoOf: isoOf,
    carrySearch: carrySearch,
    DAY_NAMES: DAY_NAMES,
    isBankHoliday: isBankHoliday,
    parseDateInputValue: parseDateInputValue,
    feeColumnFor: feeColumnFor,
    dayStatus: dayStatus,
  };
})();
