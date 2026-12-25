(function () {
  "use strict";

  var table = document.querySelector("table.compare");
  if (!table || !table.tHead || !table.tBodies.length) return;

  var tbody = table.tBodies[0];
  var headerRow = table.tHead.rows[0];
  var headers = Array.prototype.slice.call(headerRow.cells);
  var daySelect = document.getElementById("day-select");

  var availableColumnIndex = -1;
  for (var i = 0; i < headers.length; i++) {
    if (headers[i].getAttribute("data-col") === "available") {
      availableColumnIndex = i;
      break;
    }
  }

  // The built order (by council), to go back to it from "Sort by".
  for (var o = 0; o < tbody.rows.length; o++) tbody.rows[o].__order = o;
  // Column names, before menus or arrows are added to the headings.
  headers.forEach(function (th) { th.__label = th.textContent.trim(); });

  var Dates = window.LondonRoomsDates;
  var isBankHoliday = Dates.isBankHoliday;
  var parseDateInputValue = Dates.parseDateInputValue;
  var DAY_NAMES = Dates.DAY_NAMES;

  function rowOptions(row) {
    if (!row.__options) {
      try {
        row.__options = JSON.parse(row.getAttribute("data-options") || "[]");
      } catch (e) {
        row.__options = [];
      }
    }
    return row.__options;
  }

  // The chosen date, or null. A half-typed date shows an error, not a silent "no date".
  function chosenDate() {
    if (!daySelect) return null;
    var error = document.getElementById("date-error");
    var bad = daySelect.validity && daySelect.validity.badInput;
    var past = !bad && daySelect.value && daySelect.value < Dates.isoOf(new Date());
    if (error) {
      error.hidden = !(bad || past);
      error.textContent = past ? "This date has passed." : "Enter a full date (day, month and year).";
    }
    daySelect.setAttribute("aria-invalid", bad || past ? "true" : "false");
    return daySelect.value ? parseDateInputValue(daySelect.value) : null;
  }

  function line(cell, className, text) {
    var span = document.createElement("span");
    span.className = className;
    span.textContent = text;
    cell.appendChild(span);
    return span;
  }

  // "On your date": open or not on that weekday, the fee for that date, and a
  // link to check the date itself with the council.
  var dayColumns = headers.filter(function (th) { return th.hasAttribute("data-day-col"); });
  var nudge = document.getElementById("quick-nudge");

  // Tint the day column that applies to the date (Mon–Thu, Fri, Sat, Sun /
  // bank holiday), show "On your date" only once there is a date.
  function markChosenDay(date) {
    var chosen = date ? String(Dates.feeColumnFor(date)) : null;
    table.classList.toggle("no-date", !date);
    if (sortSelect) {
      var onDate = sortSelect.querySelector('option[value="available:asc"]');
      if (onDate) onDate.disabled = !date;
      if (!date && sortSelect.value === "available:asc") sortSelect.value = "";
    }
    // With a date chosen, says where that day's prices are; otherwise empty (hidden).
    if (nudge) {
      nudge.textContent = date
        ? "Prices for " + Dates.niceDate(daySelect.value) + " are under \u201cOn your date\u201d; " +
          (isBankHoliday(date)
            ? "it is a bank holiday, and the tinted column is Sundays and bank holidays at today's prices."
            : "the tinted column is that day of the week at today's prices.")
        : "";
    }
    dayColumns.forEach(function (th) {
      th.classList.toggle("is-chosen-day", th.getAttribute("data-day-col") === chosen);
    });
    var cells = tbody.querySelectorAll("td[data-day-col]");
    for (var c = 0; c < cells.length; c++) {
      cells[c].classList.toggle("is-chosen-day", cells[c].getAttribute("data-day-col") === chosen);
    }
  }

  // What the date field holds now, half-typed dates included.
  var drawnDate = null;
  function dateState() {
    if (!daySelect) return "";
    return daySelect.value + "|" + !!(daySelect.validity && daySelect.validity.badInput);
  }

  var STATE_WORDS = { yes: "Yes", no: "No", check: "Check", unknown: "Days not stated" };

  function updateAvailability() {
    if (availableColumnIndex === -1) return;
    var date = chosenDate();
    // "On your date" is hidden without a date: so is any filter set on it.
    if (!date) delete columnFilters[availableColumnIndex];
    drawnDate = dateState();
    markChosenDay(date);
    for (var r = 0; r < tbody.rows.length; r++) {
      var row = tbody.rows[r];
      var cell = row.cells[availableColumnIndex];
      if (!cell) continue;
      cell.textContent = "";
      if (!date) {
        cell.textContent = "–";
        cell.removeAttribute("data-avail");
        cell.removeAttribute("data-value");
        cell.removeAttribute("data-sort");
        continue;
      }
      var day = Dates.dayStatus(rowRoom(row), date);
      var word = STATE_WORDS[day.state];
      line(cell, "avail-state", word);
      var fee = Dates.feeOn(rowOptions(row), date);
      var sortValue = "";
      if (day.state !== "no") {
        if (fee.status === "ok") {
          var several = fee.choices.some(function (c) { return c.amount !== fee.amount; });
          line(cell, "avail-fee", (several ? "from " : "") + Dates.formatPounds(fee.amount) +
            (fee.excludesHire ? " + venue hire" : ""));
          // Several prices that day (by time or kind of ceremony): list them
          // in the council's words; one price with a time limit: show it.
          fee.choices.forEach(function (choice) {
            if (several || fee.choices.length > 1) {
              line(cell, "avail-guide", Dates.formatPounds(choice.amount) + (choice.variant ? " " + choice.variant : ""));
            } else if (choice.variant) {
              line(cell, "avail-guide", choice.variant);
            }
          });
          sortValue = String(fee.amount);
        } else if (fee.status === "unpublished") {
          line(cell, "avail-warn", "Fee for this date not published yet");
          line(cell, "avail-guide", (fee.latestTo ? "Last published: " : "Later price: ") + Dates.formatPounds(fee.latest) +
            (fee.latestExcludesHire ? " + venue hire" : ""));
          sortValue = String(fee.latest);
        }
        if (day.why) line(cell, "avail-warn", day.why);
        // To the calendar on the room's page, where the council can be asked.
        var check = document.createElement("a");
        check.href = row.querySelector(".cell-room a").getAttribute("href").split("#")[0] + "#calendar";
        check.setAttribute("data-keeps-search", "");
        check.className = "check-date";
        check.textContent = "Check your date";
        cell.appendChild(check);
      }
      cell.setAttribute("data-avail", day.state);
      cell.setAttribute("data-value", word);
      cell.setAttribute("data-sort", sortValue);
    }
  }

  // --- Excel-style per-column sort + filter ---

  // A cell may name its filter value (data-value) when its text has extras
  // such as a link.
  function cellDisplayValue(cell) {
    if (cell && cell.hasAttribute("data-value")) return cell.getAttribute("data-value");
    return cell ? cell.textContent.trim() : "";
  }

  function cellSortValue(cell) {
    if (cell && cell.hasAttribute("data-sort")) {
      return cell.getAttribute("data-sort");
    }
    return cellDisplayValue(cell);
  }

  var MS_PER_DAY = 86400000;

  function columnKind(colIndex) {
    return headers[colIndex].getAttribute("data-type") || "text";
  }

  // How a column sorts: "On your date" filters by Yes / No / Check but sorts
  // by its fee (data-sort-type="number").
  function sortKind(colIndex) {
    return headers[colIndex].getAttribute("data-sort-type") || columnKind(colIndex);
  }

  // Whole days since 1970-01-01 (UTC) for a YYYY-MM-DD string, so dates can be
  // compared, sorted and slid exactly like numbers.
  function isoToDay(text) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
    if (!m) return null;
    return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / MS_PER_DAY;
  }

  function dayToIso(day) {
    return new Date(day * MS_PER_DAY).toISOString().slice(0, 10);
  }

  // A cell's value as a number, from its data-sort attribute (a day count for
  // date columns); null when the council does not state it (data-sort is
  // empty), never 0.
  function cellNumber(cell) {
    var raw = cell ? cell.getAttribute("data-sort") : null;
    if (raw === null || raw === "") return null;
    if (sortKind(cell.cellIndex) === "date") return isoToDay(raw);
    var n = parseFloat(raw);
    return isNaN(n) ? null : n;
  }

  // column index -> filter, or absent for "no filter". A filter is either
  //   { type: "values", values: Set of allowed display values }  (text columns)
  //   { type: "range", min, max, includeBlank }                  (number columns)
  var columnFilters = {};

  function rowPassesFilter(row, colIndex, filter) {
    var cell = row.cells[colIndex];
    if (filter.type === "range") {
      var n = cellNumber(cell);
      if (n === null) return filter.includeBlank;
      return n >= filter.min && n <= filter.max;
    }
    return filter.values.has(cellDisplayValue(cell));
  }

  // --- Quick search: date, guests, budget, council, kind of ceremony ---

  var guestsInput = document.getElementById("guests-input");
  var budgetInput = document.getElementById("budget-input");
  var budgetMinInput = document.getElementById("budget-min-input");
  var nameInput = document.getElementById("name-input");
  var nameFilter = nameInput
    ? window.LondonRoomsSearch.filterBox(nameInput, document.getElementById("name-note"), applyAllFilters)
    : null;
  var councilSelect = document.getElementById("council-select");
  var openOnly = document.getElementById("open-only");
  var quickResult = document.getElementById("quick-result");
  var quickHidden = document.getElementById("quick-hidden");
  var quickClear = document.getElementById("quick-clear");
  var typeBoxes = Array.prototype.slice.call(document.querySelectorAll(".type-chips input[data-room-type]"));

  function numberFrom(input) {
    if (!input || input.value === "") return null;
    var n = Number(input.value);
    return isNaN(n) || n < 0 ? null : n;
  }

  // Guests: a whole number from 1; anything else is said, not silently ignored.
  function chosenGuests() {
    return Dates.guestsFrom(guestsInput, document.getElementById("guests-error"));
  }

  function hiddenTypes() {
    return typeBoxes
      .filter(function (box) { return !box.checked; })
      .map(function (box) { return box.getAttribute("data-room-type"); });
  }

  function quickSearch() {
    return {
      names: nameFilter && nameFilter.ids(),
      date: chosenDate(),
      guests: chosenGuests(),
      budget: numberFrom(budgetInput),
      budgetMin: numberFrom(budgetMinInput),
      council: councilSelect ? councilSelect.value : "",
      hide: hiddenTypes(),
      openOnly: !!(openOnly && openOnly.checked),
    };
  }

  // A row as the shared search rule (Dates.searchReason) sees it; the map
  // uses the same rule, so both pages count the same rooms.
  function rowRoom(row) {
    if (!row.__room) {
      var cap = row.getAttribute("data-capacity");
      row.__room = {
        id: row.querySelector("[data-save-room]").getAttribute("data-save-room"),
        council: row.getAttribute("data-council"),
        area: row.getAttribute("data-area"),
        type: row.getAttribute("data-room-type") || null,
        capacity: cap === "" || cap === null ? null : Number(cap),
        days: (row.getAttribute("data-days") || "").split(",").filter(Boolean),
        unclear: (row.getAttribute("data-unclear") || "").split(",").filter(Boolean),
        someWeeks: (row.getAttribute("data-some-weeks") || "").split(",").filter(Boolean),
        options: rowOptions(row),
      };
    }
    return row.__room;
  }

  function quickReason(row, q) {
    return Dates.searchReason(rowRoom(row), q);
  }

  function applyAllFilters() {
    var q = quickSearch();
    var shown = 0;
    var reasons = {};
    for (var r = 0; r < tbody.rows.length; r++) {
      var row = tbody.rows[r];
      var reason = quickReason(row, q);
      var visible = reason === null;
      if (reason) reasons[reason] = (reasons[reason] || 0) + 1;
      if (visible) {
        for (var colIndex in columnFilters) {
          if (!Object.prototype.hasOwnProperty.call(columnFilters, colIndex)) continue;
          if (!rowPassesFilter(row, colIndex, columnFilters[colIndex])) {
            visible = false;
            reasons.column = (reasons.column || 0) + 1;
            break;
          }
        }
      }
      row.style.display = visible ? "" : "none";
      if (visible) shown++;
    }
    for (var h = 0; h < headers.length; h++) {
      var filtered = Object.prototype.hasOwnProperty.call(columnFilters, h);
      headers[h].classList.toggle("filtered", filtered);
      describeHeader(h);
    }

    var searching = Dates.isSearching(q) || Object.keys(columnFilters).length > 0;
    if (quickResult) {
      quickResult.textContent = searching ? shown + " of " + tbody.rows.length + " rooms match" : "";
    }
    if (quickHidden) {
      var extra = reasons.column ? [reasons.column + " by a column filter (this page only)"] : [];
      quickHidden.textContent = searching ? Dates.hiddenSummary(reasons, extra) : "";
    }
    if (quickClear) quickClear.hidden = !(searching || q.date || table.classList.contains("has-near"));
    renderActiveFilters();
    updateMoreFilters(q);
    persistSearch(q);
  }

  // The search, and the order when it is one of "Sort by"'s choices, go in
  // the URL so a link or the back button brings the same view.
  function persistSearch(q) {
    q = q || quickSearch();
    var sort = sortSelect ? sortSelect.value : "";
    if (sort === "custom" || sort === "distance:asc") sort = "";
    Dates.writeSearch({
      q: nameInput ? nameInput.value.trim() : "",
      date: daySelect ? daySelect.value : "",
      guests: guestsInput ? guestsInput.value : "",
      budget: budgetInput ? budgetInput.value : "",
      budgetMin: budgetMinInput ? budgetMinInput.value : "",
      council: q.council,
      hide: q.hide,
      sort: sort,
      openOnly: q.openOnly,
    });
  }

  // --- Column filters, shown as removable chips (on phones they are the
  // only sign that a column filter is on) ---

  var activeFiltersEl = document.getElementById("active-filters");

  function describeFilter(colIndex, filter) {
    var th = headers[colIndex];
    var name = th.__label;
    if (filter.type === "range") {
      var isDate = columnKind(colIndex) === "date";
      var isMoney = th.getAttribute("data-unit") === "gbp";
      var fmt = function (n) {
        if (isDate) return Dates.niceDate(dayToIso(n));
        if (th.getAttribute("data-unit") === "km") return Near.formatKm(n);
        return isMoney ? Dates.formatPounds(n) : String(n);
      };
      var range = filter.min <= filter.lo ? "up to " + fmt(filter.max)
        : filter.max >= filter.hi ? fmt(filter.min) + " or more"
          : fmt(filter.min) + " to " + fmt(filter.max);
      return name + ": " + range + (filter.includeBlank ? "" : ", stated only");
    }
    var values = Array.from(filter.values).map(function (v) { return v === "" ? "(blank)" : v; });
    if (!values.length) return name + ": none";
    return name + ": " + (values.length <= 2 ? values.join(", ") : values.length + " chosen");
  }

  function renderActiveFilters() {
    if (!activeFiltersEl) return;
    activeFiltersEl.textContent = "";
    var keys = Object.keys(columnFilters);
    keys.forEach(function (key) {
      var colIndex = Number(key);
      var text = describeFilter(colIndex, columnFilters[key]);
      var chip = document.createElement("button");
      chip.type = "button";
      chip.className = "filter-chip";
      chip.setAttribute("aria-label", "Remove filter " + text);
      chip.appendChild(document.createTextNode(text));
      var x = document.createElement("span");
      x.className = "filter-chip-x";
      x.setAttribute("aria-hidden", "true");
      x.textContent = "×";
      chip.appendChild(x);
      chip.addEventListener("click", function () {
        delete columnFilters[colIndex];
        applyAllFilters();
        var next = activeFiltersEl.querySelector(".filter-chip");
        if (next) next.focus();
        else if (headers[colIndex].__button && headers[colIndex].offsetParent) headers[colIndex].__button.focus();
        else if (sortSelect) sortSelect.focus();
      });
      activeFiltersEl.appendChild(chip);
    });
    activeFiltersEl.hidden = keys.length === 0;
  }

  // --- Phones: council, "open that day" and kinds of ceremony fold under
  // "More filters"; the button counts the ones in use ---

  var toolbarEl = document.querySelector(".toolbar");
  var moreFilters = document.getElementById("more-filters");

  function updateMoreFilters(q) {
    if (!moreFilters) return;
    var used = (q.council ? 1 : 0) + (q.openOnly ? 0 : 1) + (q.hide.length ? 1 : 0);
    var open = toolbarEl.classList.contains("more-open");
    moreFilters.textContent = (open ? "Fewer filters" : "More filters") + (used ? " (" + used + " on)" : "");
  }

  if (moreFilters && toolbarEl) {
    moreFilters.addEventListener("click", function () {
      var open = !toolbarEl.classList.contains("more-open");
      toolbarEl.classList.toggle("more-open", open);
      moreFilters.setAttribute("aria-expanded", open ? "true" : "false");
      updateMoreFilters(quickSearch());
    });
  }

  function uniqueValuesFor(colIndex) {
    var values = [];
    var seen = {};
    for (var r = 0; r < tbody.rows.length; r++) {
      var text = cellDisplayValue(tbody.rows[r].cells[colIndex]);
      if (!Object.prototype.hasOwnProperty.call(seen, text)) {
        seen[text] = true;
        values.push(text);
      }
    }
    var isNumber = headers[colIndex].getAttribute("data-type") === "number";
    values.sort(function (a, b) {
      if (isNumber) {
        var an = a === "" ? Infinity : parseFloat(a.replace(/,/g, ""));
        var bn = b === "" ? Infinity : parseFloat(b.replace(/,/g, ""));
        return an - bn;
      }
      return a.localeCompare(b);
    });
    return values;
  }

  var sortState = { index: -1, ascending: true };

  function sortBy(index, ascending) {
    sortState = { index: index, ascending: ascending };
    var isNumeric = sortKind(index) !== "text";
    var rows = Array.prototype.slice.call(tbody.rows);
    rows.sort(function (a, b) {
      var av = cellSortValue(a.cells[index]);
      var bv = cellSortValue(b.cells[index]);
      if (isNumeric) {
        // Rows with no stated value always sink to the bottom.
        var an = cellNumber(a.cells[index]);
        var bn = cellNumber(b.cells[index]);
        if (an === null) return bn === null ? 0 : 1;
        if (bn === null) return -1;
        return ascending ? an - bn : bn - an;
      }
      av = String(av).toLowerCase();
      bv = String(bv).toLowerCase();
      if (av < bv) return ascending ? -1 : 1;
      if (av > bv) return ascending ? 1 : -1;
      return 0;
    });
    for (var r = 0; r < rows.length; r++) tbody.appendChild(rows[r]);
    for (var h = 0; h < headers.length; h++) {
      headers[h].classList.remove("sort-asc", "sort-desc");
    }
    headers[index].classList.add(ascending ? "sort-asc" : "sort-desc");
    headers.forEach(function (_, h) { describeHeader(h); });
    syncSortSelect();
  }

  // aria-sort on the sorted heading; "filtered" read out with the button.
  function describeHeader(h) {
    var th = headers[h];
    if (!th.__button) return;
    if (sortState.index === h) th.setAttribute("aria-sort", sortState.ascending ? "ascending" : "descending");
    else th.removeAttribute("aria-sort");
    var state = th.__button.querySelector(".th-state");
    if (state) state.textContent = th.classList.contains("filtered") ? " (filtered)" : "";
  }

  // Back to the built order (by council).
  function sortByCouncil() {
    sortState = { index: -1, ascending: true };
    var rows = Array.prototype.slice.call(tbody.rows);
    rows.sort(function (a, b) { return a.__order - b.__order; });
    for (var r = 0; r < rows.length; r++) tbody.appendChild(rows[r]);
    for (var h = 0; h < headers.length; h++) headers[h].classList.remove("sort-asc", "sort-desc");
    headers.forEach(function (_, i) { describeHeader(i); });
    syncSortSelect();
  }

  // --- "Sort by" (phones have no column headings to click) ---

  var sortSelect = document.getElementById("sort-select");
  // Set once the search in the URL has been read, so it is not overwritten first.
  var restored = false;

  function columnForKey(key) {
    for (var h = 0; h < headers.length; h++) {
      var th = headers[h];
      if (key === "available" && th.getAttribute("data-col") === "available") return h;
      if (key === "capacity" && th.getAttribute("data-col") === "capacity") return h;
      if (key === "price" && th.getAttribute("data-col") === "summary") return h;
      if (key === "distance" && th.getAttribute("data-col") === "distance") return h;
      if (key === "day" + th.getAttribute("data-day-col")) return h;
    }
    return -1;
  }

  function syncSortSelect() {
    if (!sortSelect) return;
    syncSortValue();
    if (restored) persistSearch();
  }

  function syncSortValue() {
    if (sortState.index === -1) { sortSelect.value = ""; return; }
    var wanted = null;
    Array.prototype.forEach.call(sortSelect.options, function (option) {
      var parts = option.value.split(":");
      if (parts.length === 2 && columnForKey(parts[0]) === sortState.index &&
          (parts[1] === "asc") === sortState.ascending) {
        wanted = option.value;
      }
    });
    sortSelect.value = wanted || "custom";
  }

  if (sortSelect) {
    sortSelect.addEventListener("change", function () {
      var parts = sortSelect.value.split(":");
      var index = parts.length === 2 ? columnForKey(parts[0]) : -1;
      if (index === -1) sortByCouncil();
      else sortBy(index, parts[1] === "asc");
    });
  }

  var openMenu = null;
  // With few rows left the results box is shorter than a menu: it grows while one is open.
  var tableScroll = document.getElementById("results") || table;

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || !openMenu) return;
    var th = openMenu.parentNode;
    closeMenu();
    if (th && th.__button) th.__button.focus();
  });

  function closeMenu() {
    tableScroll.classList.remove("has-menu");
    if (openMenu) {
      var th = openMenu.parentNode;
      // Focus inside the menu would be lost with it: give it back to the heading.
      var hadFocus = openMenu.contains(document.activeElement);
      if (th && th.__button) th.__button.setAttribute("aria-expanded", "false");
      openMenu.remove();
      openMenu = null;
      if (hadFocus && th && th.__button) th.__button.focus();
    }
  }

  document.addEventListener("click", function () {
    closeMenu();
  });
  // Tabbing out of an open menu closes it.
  document.addEventListener("focusin", function (event) {
    if (openMenu && !openMenu.parentNode.contains(event.target)) closeMenu();
  });

  function buildMenu(th, colIndex) {
    var kind = columnKind(colIndex);
    var unit = th.getAttribute("data-unit");
    var sortLabels = unit === "gbp" ? ["Cheapest first", "Most expensive first"]
      : unit === "km" ? ["Nearest first", "Furthest first"]
      : {
        number: ["Sort Smallest to Largest", "Sort Largest to Smallest"],
        date: ["Sort Earliest to Latest", "Sort Latest to Earliest"],
        text: ["Sort A to Z", "Sort Z to A"],
      }[sortKind(colIndex)] || ["Sort A to Z", "Sort Z to A"];
    var menu = document.createElement("div");
    menu.className = "col-menu";
    menu.addEventListener("click", function (event) {
      event.stopPropagation();
    });

    var sortAsc = document.createElement("button");
    sortAsc.type = "button";
    sortAsc.className = "col-menu-item";
    sortAsc.textContent = sortLabels[0];
    sortAsc.addEventListener("click", function () {
      sortBy(colIndex, true);
      closeMenu();
    });

    var sortDesc = document.createElement("button");
    sortDesc.type = "button";
    sortDesc.className = "col-menu-item";
    sortDesc.textContent = sortLabels[1];
    sortDesc.addEventListener("click", function () {
      sortBy(colIndex, false);
      closeMenu();
    });

    var divider = document.createElement("hr");

    menu.appendChild(sortAsc);
    menu.appendChild(sortDesc);
    menu.appendChild(divider);
    if (kind === "number" || kind === "date") {
      buildRangeFilter(menu, th, colIndex);
    } else {
      buildValuesFilter(menu, colIndex);
    }
    return menu;
  }

  function menuActions(onOk) {
    var actions = document.createElement("div");
    actions.className = "col-menu-actions";
    var okButton = document.createElement("button");
    okButton.type = "button";
    okButton.className = "col-menu-ok";
    okButton.textContent = "OK";
    okButton.addEventListener("click", function () {
      onOk();
      applyAllFilters();
      closeMenu();
    });
    var cancelButton = document.createElement("button");
    cancelButton.type = "button";
    cancelButton.className = "col-menu-cancel";
    cancelButton.textContent = "Cancel";
    cancelButton.addEventListener("click", closeMenu);
    actions.appendChild(okButton);
    actions.appendChild(cancelButton);
    return actions;
  }

  // --- Number and date columns: a two-handle min/max slider ---

  function buildRangeFilter(menu, th, colIndex) {
    var isMoney = th.getAttribute("data-unit") === "gbp";
    var isDate = columnKind(colIndex) === "date";
    var numbers = [];
    var blankCount = 0;
    for (var r = 0; r < tbody.rows.length; r++) {
      var n = cellNumber(tbody.rows[r].cells[colIndex]);
      if (n === null) blankCount++;
      else numbers.push(n);
    }

    if (!numbers.length) {
      var none = document.createElement("p");
      none.className = "col-menu-note";
      none.textContent = "No stated values to filter on.";
      menu.appendChild(none);
      return;
    }

    // Whole-number bounds that always contain every stated value, so the
    // untouched slider never hides a row (e.g. £506.50 sits inside 506–507).
    var lo = Math.floor(Math.min.apply(null, numbers));
    var hi = Math.ceil(Math.max.apply(null, numbers));
    if (hi === lo) hi = lo + 1;

    var current = columnFilters[colIndex];
    var startMin = current ? current.min : lo;
    var startMax = current ? current.max : hi;
    var startBlank = current ? current.includeBlank : true;

    function format(value) {
      if (isDate) {
        return new Date(value * MS_PER_DAY).toLocaleDateString("en-GB", {
          day: "numeric",
          month: "short",
          year: "numeric",
          timeZone: "UTC",
        });
      }
      return isMoney ? "£" + Number(value).toLocaleString("en-GB") : String(value);
    }

    // The typed boxes: date pickers for dates, number fields otherwise.
    function toBox(value) {
      return isDate ? dayToIso(value) : value;
    }
    function fromBox(text) {
      return isDate ? isoToDay(text) : parseFloat(text);
    }

    var heading = document.createElement("p");
    heading.className = "col-menu-heading";
    heading.textContent = "Filter by range";

    var readout = document.createElement("p");
    readout.className = "range-readout";

    var slider = document.createElement("div");
    slider.className = "range-slider";
    var track = document.createElement("div");
    track.className = "range-track";
    var fill = document.createElement("div");
    fill.className = "range-fill";
    track.appendChild(fill);

    function makeRange(value, label) {
      var input = document.createElement("input");
      input.type = "range";
      input.min = lo;
      input.max = hi;
      input.step = 1;
      input.value = value;
      input.setAttribute("aria-label", label);
      return input;
    }
    var minRange = makeRange(startMin, "Minimum");
    var maxRange = makeRange(startMax, "Maximum");
    slider.appendChild(track);
    slider.appendChild(minRange);
    slider.appendChild(maxRange);

    var scale = document.createElement("div");
    scale.className = "range-scale";
    var scaleLo = document.createElement("span");
    scaleLo.textContent = format(lo);
    var scaleHi = document.createElement("span");
    scaleHi.textContent = format(hi);
    scale.appendChild(scaleLo);
    scale.appendChild(scaleHi);

    function makeBox(labelText, value) {
      var label = document.createElement("label");
      label.className = "range-box";
      var span = document.createElement("span");
      span.textContent = labelText;
      var input = document.createElement("input");
      input.type = isDate ? "date" : "number";
      input.min = toBox(lo);
      input.max = toBox(hi);
      if (!isDate) input.step = "any";
      input.value = toBox(value);
      label.appendChild(span);
      label.appendChild(input);
      return { label: label, input: input };
    }
    var minBox = makeBox(isDate ? "From" : isMoney ? "Min (£)" : "Min", startMin);
    var maxBox = makeBox(isDate ? "To" : isMoney ? "Max (£)" : "Max", startMax);
    var boxes = document.createElement("div");
    boxes.className = "range-boxes";
    boxes.appendChild(minBox.label);
    boxes.appendChild(maxBox.label);

    var state = { min: startMin, max: startMax };

    function render() {
      var span = hi - lo;
      var left = ((Math.max(state.min, lo) - lo) / span) * 100;
      var right = ((Math.min(state.max, hi) - lo) / span) * 100;
      fill.style.left = left + "%";
      fill.style.width = Math.max(right - left, 0) + "%";
      var count = 0;
      for (var i = 0; i < numbers.length; i++) {
        if (numbers[i] >= state.min && numbers[i] <= state.max) count++;
      }
      readout.textContent =
        format(state.min) + " – " + format(state.max) + " · " + count + " of " + numbers.length + " rooms";
      // Keep the handle the user last moved on top, so two handles parked
      // at the same end can still be pulled apart.
      minRange.style.zIndex = state.min >= hi - (hi - lo) * 0.02 ? 3 : 2;
    }

    minRange.addEventListener("input", function () {
      state.min = Math.min(Number(minRange.value), state.max);
      minRange.value = state.min;
      minBox.input.value = toBox(state.min);
      render();
    });
    maxRange.addEventListener("input", function () {
      state.max = Math.max(Number(maxRange.value), state.min);
      maxRange.value = state.max;
      maxBox.input.value = toBox(state.max);
      render();
    });
    minBox.input.addEventListener("input", function () {
      var v = fromBox(minBox.input.value);
      if (v === null || isNaN(v)) return;
      state.min = Math.min(Math.max(v, lo), state.max);
      minRange.value = state.min;
      render();
    });
    maxBox.input.addEventListener("input", function () {
      var v = fromBox(maxBox.input.value);
      if (v === null || isNaN(v)) return;
      state.max = Math.max(Math.min(v, hi), state.min);
      maxRange.value = state.max;
      render();
    });

    var blankLabel = document.createElement("label");
    blankLabel.className = "col-menu-value range-blank";
    var blankCheckbox = document.createElement("input");
    blankCheckbox.type = "checkbox";
    blankCheckbox.checked = startBlank;
    blankLabel.appendChild(blankCheckbox);
    blankLabel.appendChild(
      document.createTextNode(" Include rooms with no published value (" + blankCount + ")")
    );

    var reset = document.createElement("button");
    reset.type = "button";
    reset.className = "col-menu-item range-reset";
    reset.textContent = "Clear filter";
    reset.addEventListener("click", function () {
      delete columnFilters[colIndex];
      applyAllFilters();
      closeMenu();
    });

    menu.appendChild(heading);
    menu.appendChild(readout);
    menu.appendChild(slider);
    menu.appendChild(scale);
    menu.appendChild(boxes);
    if (blankCount) menu.appendChild(blankLabel);
    if (current) menu.appendChild(reset);
    menu.appendChild(
      menuActions(function () {
        var includeBlank = blankCheckbox.checked;
        if (state.min <= lo && state.max >= hi && includeBlank) {
          delete columnFilters[colIndex];
        } else {
          columnFilters[colIndex] = {
            type: "range",
            min: state.min,
            max: state.max,
            lo: lo,
            hi: hi,
            includeBlank: includeBlank,
          };
        }
      })
    );
    render();
  }

  // --- Text columns: Excel-style value checklist ---

  function buildValuesFilter(menu, colIndex) {
    var search = document.createElement("input");
    search.type = "text";
    search.className = "col-menu-search";
    search.placeholder = "Search";
    search.setAttribute("aria-label", "Search the values");

    var valuesBox = document.createElement("div");
    valuesBox.className = "col-menu-values";

    var allValues = uniqueValuesFor(colIndex);
    var currentlyAllowed = Object.prototype.hasOwnProperty.call(columnFilters, colIndex)
      ? columnFilters[colIndex].values
      : null;

    var selectAllLabel = document.createElement("label");
    selectAllLabel.className = "col-menu-select-all";
    var selectAllCheckbox = document.createElement("input");
    selectAllCheckbox.type = "checkbox";
    selectAllCheckbox.checked = true;
    selectAllLabel.appendChild(selectAllCheckbox);
    selectAllLabel.appendChild(document.createTextNode(" (Select All)"));

    var items = [];
    allValues.forEach(function (value) {
      var label = document.createElement("label");
      label.className = "col-menu-value";
      var checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = value === "" ? "(blank)" : value;
      checkbox.checked = currentlyAllowed ? currentlyAllowed.has(value) : true;
      label.appendChild(checkbox);
      label.appendChild(document.createTextNode(" " + (value === "" ? "(blank)" : value)));
      valuesBox.appendChild(label);
      items.push({ value: value, checkbox: checkbox, label: label });
      if (!checkbox.checked) selectAllCheckbox.checked = false;
    });

    selectAllCheckbox.addEventListener("change", function () {
      items.forEach(function (item) {
        if (item.label.style.display !== "none") item.checkbox.checked = selectAllCheckbox.checked;
      });
    });

    search.addEventListener("input", function () {
      var term = search.value.toLowerCase();
      items.forEach(function (item) {
        item.label.style.display = item.value.toLowerCase().indexOf(term) === -1 ? "none" : "";
      });
    });

    menu.appendChild(search);
    menu.appendChild(selectAllLabel);
    menu.appendChild(valuesBox);
    menu.appendChild(
      menuActions(function () {
        var checked = items
          .filter(function (item) {
            return item.checkbox.checked;
          })
          .map(function (item) {
            return item.value;
          });
        if (checked.length === allValues.length) {
          delete columnFilters[colIndex];
        } else {
          columnFilters[colIndex] = { type: "values", values: new Set(checked) };
        }
      })
    );
  }

  // Each sortable heading holds a real button (keyboard and screen readers
  // know what to do with it); the heading itself carries aria-sort.
  headers.forEach(function (th, index) {
    if (th.getAttribute("data-col") === "picture") return;
    th.classList.add("sortable");
    var button = document.createElement("button");
    button.type = "button";
    button.className = "th-button";
    button.setAttribute("aria-haspopup", "dialog");
    button.setAttribute("aria-expanded", "false");
    while (th.firstChild) button.appendChild(th.firstChild);
    var state = document.createElement("span");
    state.className = "visually-hidden th-state";
    button.appendChild(state);
    th.appendChild(button);
    th.__button = button;

    function open() {
      var menu = buildMenu(th, index);
      menu.setAttribute("role", "dialog");
      menu.setAttribute("aria-label", "Sort or filter " + th.__label);
      th.appendChild(menu);
      tableScroll.classList.add("has-menu");
      openMenu = menu;
      button.setAttribute("aria-expanded", "true");
    }
    // Enter / Space open the menu (as a click); Down arrow too. Escape closes
    // it and returns focus to the button.
    button.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        if (!(openMenu && th.contains(openMenu))) { closeMenu(); open(); }
        var first = openMenu && openMenu.querySelector("button, input, select");
        if (first) first.focus();
      }
    });
    button.addEventListener("click", function (event) {
      var alreadyOpen = openMenu && th.contains(openMenu);
      closeMenu();
      event.stopPropagation();
      if (alreadyOpen) return;
      open();
      // From the keyboard (detail 0), move into the menu straight away.
      if (event.detail === 0) {
        var first = openMenu.querySelector("button, input, select");
        if (first) first.focus();
      }
    });
  });

  // --- Quick search wiring ---
  function refresh() {
    updateAvailability();
    // The date changes "On your date" fees: keep the chosen order true.
    if (sortState.index !== -1) sortBy(sortState.index, sortState.ascending);
    applyAllFilters();
  }
  [guestsInput, budgetInput, budgetMinInput].forEach(function (input) {
    if (input) input.addEventListener("input", applyAllFilters);
  });
  if (daySelect) {
    daySelect.addEventListener("change", refresh);
    daySelect.addEventListener("input", refresh);
    // Leaving the field catches a half-typed date. Nothing changed: leave the
    // rows alone, or the click that left the field would miss its target.
    daySelect.addEventListener("blur", function () { if (dateState() !== drawnDate) refresh(); });
  }
  if (councilSelect) councilSelect.addEventListener("change", applyAllFilters);
  if (openOnly) openOnly.addEventListener("change", applyAllFilters);
  typeBoxes.forEach(function (box) { box.addEventListener("change", applyAllFilters); });
  if (quickClear) {
    quickClear.addEventListener("click", function () {
      if (nameFilter) nameFilter.set("");
      if (daySelect) daySelect.value = "";
      if (guestsInput) guestsInput.value = "";
      if (budgetInput) budgetInput.value = "";
      if (budgetMinInput) budgetMinInput.value = "";
      if (window.LondonRoomsBudget) window.LondonRoomsBudget.sync();
      if (councilSelect) councilSelect.value = "";
      if (openOnly) openOnly.checked = true;
      typeBoxes.forEach(function (box) { box.checked = true; });
      columnFilters = {};
      if (sortSelect && sortState.index === availableColumnIndex) sortByCouncil();
      if (near) { near.clear(); setNear(null); }
      refresh();
      // The button hides itself: keep the keyboard's place in the search.
      if (daySelect) daySelect.focus();
    });
  }

  // --- Near a postcode: distances, "Nearest first" ---
  var Near = window.LondonRoomsNear;
  var distanceCol = columnForKey("distance");

  function setNear(point) {
    table.classList.toggle("has-near", !!point);
    for (var r = 0; r < tbody.rows.length; r++) {
      var row = tbody.rows[r];
      var cell = distanceCol === -1 ? null : row.cells[distanceCol];
      var badge = row.querySelector(".summary-distance");
      var lat = parseFloat(row.getAttribute("data-lat"));
      var lng = parseFloat(row.getAttribute("data-lng"));
      var known = point && !isNaN(lat) && !isNaN(lng);
      var d = known ? Near.km(point, { lat: lat, lng: lng }) : null;
      // A room offered at several offices is as near as its nearest office.
      var others = known ? (row.getAttribute("data-other-points") || "").split(";") : [];
      for (var o = 0; o < others.length; o++) {
        var ll = others[o].split(",");
        var od = ll.length === 2 ? Near.km(point, { lat: parseFloat(ll[0]), lng: parseFloat(ll[1]) }) : NaN;
        if (!isNaN(od) && od < d) d = od;
      }
      if (cell) {
        cell.setAttribute("data-sort", d === null ? "" : d.toFixed(2));
        cell.textContent = d === null ? "\u2013" : Near.formatKm(d);
      }
      if (badge) {
        badge.hidden = !point;
        badge.textContent = !point ? "" : d === null ? "distance unknown" : Near.formatKm(d) + " away";
      }
    }
    var option = sortSelect && sortSelect.querySelector('option[value="distance:asc"]');
    if (option) option.disabled = !point;
    if (point && distanceCol !== -1) sortBy(distanceCol, true);
    else if (!point && sortState.index === distanceCol) sortByCouncil();
  }

  var near = Near.wire(document.getElementById("near-input"), function (point) {
    setNear(point);
    applyAllFilters();
  });
  if (near && near.point) setNear(near.point);

  // --- Cards or table (wider screens; phones always show cards) ---
  var panel = document.querySelector(".compare-panel");
  var viewButtons = Array.prototype.slice.call(document.querySelectorAll(".view-switch [data-view]"));
  var VIEW_KEY = "londonrooms.view";

  function setView(view, remember) {
    if (!panel) return;
    panel.classList.toggle("view-cards", view === "cards");
    viewButtons.forEach(function (button) {
      button.setAttribute("aria-pressed", button.getAttribute("data-view") === view ? "true" : "false");
    });
    if (remember) {
      try { window.localStorage.setItem(VIEW_KEY, view); } catch (e) { /* private mode: not remembered */ }
    }
  }
  viewButtons.forEach(function (button) {
    button.addEventListener("click", function () { setView(button.getAttribute("data-view"), true); });
  });
  (function () {
    var saved = null;
    try { saved = window.localStorage.getItem(VIEW_KEY); } catch (e) { saved = null; }
    setView(saved === "table" ? "table" : "cards", false);
  })();

  // Start from the search in the URL (shared with the map page).
  (function () {
    var saved = Dates.readSearch();
    if (daySelect && saved.date) daySelect.value = saved.date;
    if (guestsInput && saved.guests) guestsInput.value = saved.guests;
    if (budgetInput && saved.budget) budgetInput.value = saved.budget;
    if (budgetMinInput && saved.budgetMin) budgetMinInput.value = saved.budgetMin;
    if (window.LondonRoomsBudget) window.LondonRoomsBudget.sync();
    if (councilSelect && saved.council) councilSelect.value = saved.council;
    if (openOnly) openOnly.checked = saved.openOnly;
    typeBoxes.forEach(function (box) {
      box.checked = saved.hide.indexOf(box.getAttribute("data-room-type")) === -1;
    });
    if (sortSelect && saved.sort && sortSelect.querySelector('option[value="' + saved.sort.replace(/[^a-z0-9:]/gi, "") + '"]')) {
      var parts = saved.sort.split(":");
      var index = columnForKey(parts[0]);
      if (index !== -1) sortBy(index, parts[1] === "asc");
    }
    if (nameInput && saved.q) nameInput.value = saved.q;
    restored = true;
    refresh();
    if (nameFilter && saved.q) nameFilter.set(saved.q); // filters once the names arrive
  })();
})();
