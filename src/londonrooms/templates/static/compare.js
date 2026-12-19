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

  function rowOpenOn(row, date) {
    return Dates.openOn((row.getAttribute("data-days") || "").split(","), date);
  }

  function rowUnclearOn(row, date) {
    var unclear = (row.getAttribute("data-unclear") || "").split(",");
    return unclear.indexOf(DAY_NAMES[date.getDay()]) !== -1;
  }

  // The chosen date, or null. A half-typed date shows an error, not a silent "no date".
  function chosenDate() {
    if (!daySelect) return null;
    var error = document.getElementById("date-error");
    var bad = daySelect.validity && daySelect.validity.badInput;
    if (error) error.hidden = !bad;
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
  function updateAvailability() {
    if (availableColumnIndex === -1) return;
    var date = chosenDate();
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
      var unclear = rowUnclearOn(row, date);
      var open = rowOpenOn(row, date);
      var state = unclear ? "check" : open ? "yes" : "no";
      line(cell, "avail-state", unclear ? "Check" : open ? "Yes" : "No");
      var fee = Dates.feeOn(rowOptions(row), date);
      var sortValue = "";
      if (open || unclear) {
        if (fee.status === "ok") {
          line(cell, "avail-fee", Dates.formatPounds(fee.amount) + (fee.excludesHire ? " + venue hire" : ""));
          sortValue = String(fee.amount);
        } else if (fee.status === "unpublished") {
          line(cell, "avail-warn", "Fee for this date not published yet");
          line(cell, "avail-guide", "Last published: " + Dates.formatPounds(fee.latest));
          sortValue = String(fee.latest);
        }
        if (unclear) line(cell, "avail-warn", "The council's page contradicts itself on this day");
        var bookingUrl = cell.getAttribute("data-booking-url");
        if (bookingUrl) {
          var check = document.createElement("a");
          check.href = bookingUrl;
          check.className = "check-date";
          check.textContent = "Check your date";
          cell.appendChild(check);
        }
      }
      cell.setAttribute("data-avail", state);
      cell.setAttribute("data-value", unclear ? "Check" : open ? "Yes" : "No");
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
    if (columnKind(cell.cellIndex) === "date") return isoToDay(raw);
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

  function hiddenTypes() {
    return typeBoxes
      .filter(function (box) { return !box.checked; })
      .map(function (box) { return box.getAttribute("data-room-type"); });
  }

  function quickSearch() {
    return {
      date: chosenDate(),
      guests: numberFrom(guestsInput),
      budget: numberFrom(budgetInput),
      council: councilSelect ? councilSelect.value : "",
      hide: hiddenTypes(),
      openOnly: !!(openOnly && openOnly.checked),
    };
  }

  // Why a row is hidden by the quick search, or null when it is shown.
  // Unpublished values never pass a set criterion.
  function quickReason(row, q) {
    if (q.council && row.getAttribute("data-council") !== q.council) return "council";
    var type = row.getAttribute("data-room-type");
    if (type && q.hide.indexOf(type) !== -1) return "type";
    if (q.guests !== null) {
      var cap = row.getAttribute("data-capacity");
      if (cap === "") return "no-capacity";
      if (Number(cap) < q.guests) return "too-small";
    }
    if (q.date && q.openOnly && !rowOpenOn(row, q.date) && !rowUnclearOn(row, q.date)) return "closed";
    if (q.budget !== null) {
      var fee;
      if (q.date) {
        var on = Dates.feeOn(rowOptions(row), q.date);
        // A fee not yet published for the date uses the last published one as a guide.
        fee = on.status === "ok" ? on.amount : on.status === "unpublished" ? on.latest : null;
      } else {
        fee = Dates.cheapestToday(rowOptions(row));
      }
      if (fee === null || fee === undefined) return "no-fee";
      if (fee > q.budget) return "over-budget";
    }
    return null;
  }

  var REASON_TEXT = {
    "too-small": "too small for your guests",
    "no-capacity": "capacity not published",
    closed: "not open on that day of the week",
    "over-budget": "over your budget",
    "no-fee": "no fee published for that day",
    council: "in other councils",
    type: "kinds of ceremony you unticked",
  };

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
      headers[h].classList.toggle("filtered", Object.prototype.hasOwnProperty.call(columnFilters, h));
    }

    var searching =
      q.guests !== null || q.budget !== null || !!q.council || q.hide.length > 0 ||
      (q.date && q.openOnly) || Object.keys(columnFilters).length > 0;
    if (quickResult) {
      quickResult.textContent = searching ? shown + " of " + tbody.rows.length + " rooms match" : "";
    }
    if (quickHidden) {
      var parts = [];
      Object.keys(REASON_TEXT).forEach(function (key) {
        if (reasons[key]) parts.push(reasons[key] + " " + REASON_TEXT[key]);
      });
      if (reasons.column) parts.push(reasons.column + " by a column filter");
      quickHidden.textContent = searching && parts.length ? "Not shown: " + parts.join(" · ") + "." : "";
    }
    if (quickClear) quickClear.hidden = !(searching || q.date);
    Dates.writeSearch({
      date: daySelect ? daySelect.value : "",
      guests: guestsInput ? guestsInput.value : "",
      budget: budgetInput ? budgetInput.value : "",
      council: q.council,
      hide: q.hide,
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
    var isNumeric = columnKind(index) !== "text";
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
  }

  var openMenu = null;

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || !openMenu) return;
    var th = openMenu.parentNode;
    closeMenu();
    if (th && th.focus) th.focus();
  });

  function closeMenu() {
    if (openMenu) {
      openMenu.remove();
      openMenu = null;
    }
  }

  document.addEventListener("click", function () {
    closeMenu();
  });

  function buildMenu(th, colIndex) {
    var kind = columnKind(colIndex);
    var sortLabels = {
      number: ["Sort Smallest to Largest", "Sort Largest to Smallest"],
      date: ["Sort Earliest to Latest", "Sort Latest to Earliest"],
      text: ["Sort A to Z", "Sort Z to A"],
    }[kind] || ["Sort A to Z", "Sort Z to A"];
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

  headers.forEach(function (th, index) {
    if (th.getAttribute("data-col") === "picture") return;
    th.classList.add("sortable");
    // Keyboard: Tab to a heading, Enter / Space / Down arrow opens its menu,
    // Escape closes it and returns focus to the heading.
    th.tabIndex = 0;
    th.setAttribute("aria-haspopup", "dialog");
    th.setAttribute("aria-label", th.textContent.trim() + ": sort or filter");
    th.addEventListener("keydown", function (event) {
      if (event.target !== th) return;
      if (event.key === "Enter" || event.key === " " || event.key === "ArrowDown") {
        event.preventDefault();
        th.click();
        var first = openMenu && openMenu.querySelector("button, input, select");
        if (first) first.focus();
      }
    });
    th.addEventListener("click", function (event) {
      var alreadyOpen = openMenu && th.contains(openMenu);
      closeMenu();
      if (alreadyOpen) return;
      var menu = buildMenu(th, index);
      th.appendChild(menu);
      openMenu = menu;
      event.stopPropagation();
    });
  });

  // --- Quick search wiring ---
  function refresh() {
    updateAvailability();
    applyAllFilters();
  }
  [guestsInput, budgetInput].forEach(function (input) {
    if (input) input.addEventListener("input", applyAllFilters);
  });
  if (daySelect) {
    daySelect.addEventListener("change", refresh);
    daySelect.addEventListener("input", refresh);
    daySelect.addEventListener("blur", refresh);
  }
  if (councilSelect) councilSelect.addEventListener("change", applyAllFilters);
  if (openOnly) openOnly.addEventListener("change", applyAllFilters);
  typeBoxes.forEach(function (box) { box.addEventListener("change", applyAllFilters); });
  if (quickClear) {
    quickClear.addEventListener("click", function () {
      if (daySelect) daySelect.value = "";
      if (guestsInput) guestsInput.value = "";
      if (budgetInput) budgetInput.value = "";
      if (councilSelect) councilSelect.value = "";
      typeBoxes.forEach(function (box) { box.checked = true; });
      columnFilters = {};
      refresh();
    });
  }

  // Start from the search in the URL (shared with the map page).
  (function () {
    var saved = Dates.readSearch();
    if (daySelect && saved.date) daySelect.value = saved.date;
    if (guestsInput && saved.guests) guestsInput.value = saved.guests;
    if (budgetInput && saved.budget) budgetInput.value = saved.budget;
    if (councilSelect && saved.council) councilSelect.value = saved.council;
    typeBoxes.forEach(function (box) {
      box.checked = saved.hide.indexOf(box.getAttribute("data-room-type")) === -1;
    });
    refresh();
  })();
})();
