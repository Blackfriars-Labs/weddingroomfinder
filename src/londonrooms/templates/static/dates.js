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

  function bankHolidays(year) {
    var calendar = holidayCalendar();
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

  function isBankHoliday(date) {
    var holidays = bankHolidays(date.getFullYear());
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

  // Whether a room holding ceremonies on `days` (tokens such as "saturday",
  // "bank_holiday") is open on the date.
  function openOn(days, date) {
    return (
      days.indexOf(DAY_NAMES[date.getDay()]) !== -1 ||
      (isBankHoliday(date) && days.indexOf("bank_holiday") !== -1)
    );
  }

  function isoOf(date) {
    var m = String(date.getMonth() + 1).padStart(2, "0");
    var d = String(date.getDate()).padStart(2, "0");
    return date.getFullYear() + "-" + m + "-" + d;
  }

  // The day token whose fees apply on a date: "bank_holiday" when the date is
  // one and the room publishes a bank-holiday fee, else the weekday.
  function dayTokenFor(options, date) {
    if (isBankHoliday(date)) {
      for (var i = 0; i < options.length; i++) {
        if (options[i][0].indexOf("bank_holiday") !== -1) return "bank_holiday";
      }
    }
    return DAY_NAMES[date.getDay()];
  }

  // The fee for a date, from a room's options ([days, amount, from, to, excludesHire, variant]).
  // Same rule as the site build (londonrooms.fee_view): options for that day
  // valid on the date; a later fee year replaces an earlier one; cheapest wins.
  // Returns {status: "ok", amount, excludesHire, choices: [{amount, variant}]} | {status: "unpublished",
  // latest, latestTo} (fees for that day all end before the date, or start
  // after it) | {status: "none"} (no fee published for that day at all).
  function feeOn(options, date) {
    var token = dayTokenFor(options, date);
    var iso = isoOf(date);
    var forDay = options.filter(function (o) { return o[0].indexOf(token) !== -1; });
    if (!forDay.length) return { status: "none" };
    var valid = forDay.filter(function (o) {
      return (o[2] === null || o[2] <= iso) && (o[3] === null || iso <= o[3]);
    });
    if (!valid.length) {
      var latest = forDay.slice().sort(function (a, b) {
        return String(b[2] || "") < String(a[2] || "") ? -1 : 1;
      })[0];
      return {
        status: "unpublished",
        latest: latest[1],
        latestTo: latest[3],
        latestFrom: latest[2],
        latestExcludesHire: !!latest[4],
      };
    }
    var newest = valid.reduce(function (m, o) { return (o[2] || "") > m ? (o[2] || "") : m; }, "");
    var current = valid.filter(function (o) { return (o[2] || "") === newest; });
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

  // The cheapest option valid today, for a budget with no date picked, or null.
  function cheapestOptionToday(options) {
    var iso = isoOf(new Date());
    var best = null;
    options.forEach(function (o) {
      if (o[0] && o[0].length && (o[2] === null || o[2] <= iso) && (o[3] === null || iso <= o[3]) && (best === null || o[1] < best[1])) {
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
  function quoteFor(options, date) {
    if (date) {
      var on = feeOn(options, date);
      if (on.status === "ok") return { amount: on.amount, excludesHire: on.excludesHire, unpublished: false };
      if (on.status === "unpublished") {
        return { amount: on.latest, excludesHire: on.latestExcludesHire, unpublished: true };
      }
      return null;
    }
    var best = cheapestOptionToday(options);
    return best ? { amount: best[1], excludesHire: !!best[4], unpublished: false } : null;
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

  function writeSearch(state) {
    var params = new URLSearchParams();
    if (state.date) params.set("date", state.date);
    if (state.guests) params.set("guests", state.guests);
    if (state.budgetMin) params.set("budgetmin", state.budgetMin);
    if (state.budget) params.set("budget", state.budget);
    if (state.council) params.set("council", state.council);
    if (state.hide && state.hide.length) params.set("hide", state.hide.join(","));
    if (state.sort) params.set("sort", state.sort);
    if (state.openOnly === false) params.set("open", "all");
    var query = params.toString();
    var url = window.location.pathname + (query ? "?" + query : "") + window.location.hash;
    window.history.replaceState(null, "", url);
    // Carry the search to the other page through the main navigation.
    var links = document.querySelectorAll("a[data-keeps-search]");
    for (var i = 0; i < links.length; i++) {
      var base = links[i].getAttribute("href").split("?")[0];
      links[i].setAttribute("href", base + (query ? "?" + query : ""));
    }
  }

  // --- One search rule for the table and the map ---
  // room: {council, area, type, capacity (number|null), days, unclear, options}
  // q: {date (Date|null), guests, budgetMin, budget (max) (numbers|null), council ("", "area:X"
  // or a name), hide (room types unticked), openOnly}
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
    if (q.date && q.openOnly && !openOn(room.days, q.date) &&
        room.unclear.indexOf(DAY_NAMES[q.date.getDay()]) === -1) return "closed";
    var min = q.budgetMin == null ? null : q.budgetMin;
    var max = q.budget == null ? null : q.budget;
    if (min !== null || max !== null) {
      var quote = quoteFor(room.options, q.date);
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
    return q.guests !== null || q.budget != null || q.budgetMin != null || !!q.council || q.hide.length > 0 || !!(q.date && q.openOnly);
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
    DAY_NAMES: DAY_NAMES,
    isBankHoliday: isBankHoliday,
    parseDateInputValue: parseDateInputValue,
    feeColumnFor: feeColumnFor,
    openOn: openOn,
  };
})();
