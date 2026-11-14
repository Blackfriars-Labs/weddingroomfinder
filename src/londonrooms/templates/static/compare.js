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

  // --- England & Wales bank holidays (New Year's Day, Good Friday, Easter
  // Monday, early May, spring, summer bank holidays, Christmas, Boxing Day),
  // including the standard weekend substitute-day rules. Scotland/NI differ;
  // out of scope for a London dataset. ---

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

  function bankHolidays(year) {
    var easter = easterSunday(year);
    return [
      newYearsDayObserved(year),
      addDays(easter, -2),
      addDays(easter, 1),
      firstMondayOfMonth(year, 4),
      lastMondayOfMonth(year, 4),
      lastMondayOfMonth(year, 7),
    ].concat(christmasAndBoxingDayObserved(year));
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

  function updateAvailability() {
    if (availableColumnIndex === -1) return;
    var value = daySelect ? daySelect.value : "";
    var date = value ? parseDateInputValue(value) : null;
    var dayToken = date ? DAY_NAMES[date.getDay()] : null;
    var bankHoliday = date ? isBankHoliday(date) : false;
    for (var r = 0; r < tbody.rows.length; r++) {
      var row = tbody.rows[r];
      var cell = row.cells[availableColumnIndex];
      if (!cell) continue;
      if (!date) {
        cell.textContent = "–";
        continue;
      }
      var days = (row.getAttribute("data-days") || "").split(",");
      var available =
        days.indexOf(dayToken) !== -1 || (bankHoliday && days.indexOf("bank_holiday") !== -1);
      cell.textContent = available ? "Yes" : "No";
    }
  }

  if (daySelect) {
    daySelect.addEventListener("change", updateAvailability);
    updateAvailability();
  }

  // --- Excel-style per-column sort + filter ---

  function cellDisplayValue(cell) {
    return cell ? cell.textContent.trim() : "";
  }

  function cellSortValue(cell) {
    if (cell && cell.hasAttribute("data-sort")) {
      return cell.getAttribute("data-sort");
    }
    return cellDisplayValue(cell);
  }

  // column index -> Set of currently-allowed display values, or absent for "no filter"
  var columnFilters = {};

  function applyAllFilters() {
    for (var r = 0; r < tbody.rows.length; r++) {
      var row = tbody.rows[r];
      var visible = true;
      for (var colIndex in columnFilters) {
        if (!Object.prototype.hasOwnProperty.call(columnFilters, colIndex)) continue;
        var allowed = columnFilters[colIndex];
        if (!allowed.has(cellDisplayValue(row.cells[colIndex]))) {
          visible = false;
          break;
        }
      }
      row.style.display = visible ? "" : "none";
    }
    for (var h = 0; h < headers.length; h++) {
      headers[h].classList.toggle("filtered", Object.prototype.hasOwnProperty.call(columnFilters, h));
    }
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
        var an = a === "not stated" ? Infinity : parseFloat(a.replace(/,/g, ""));
        var bn = b === "not stated" ? Infinity : parseFloat(b.replace(/,/g, ""));
        return an - bn;
      }
      return a.localeCompare(b);
    });
    return values;
  }

  var sortState = { index: -1, ascending: true };

  function sortBy(index, ascending) {
    sortState = { index: index, ascending: ascending };
    var isNumber = headers[index].getAttribute("data-type") === "number";
    var rows = Array.prototype.slice.call(tbody.rows);
    rows.sort(function (a, b) {
      var av = cellSortValue(a.cells[index]);
      var bv = cellSortValue(b.cells[index]);
      if (isNumber) {
        var an = av === "" ? null : parseFloat(av);
        var bn = bv === "" ? null : parseFloat(bv);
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
    var isNumber = th.getAttribute("data-type") === "number";
    var menu = document.createElement("div");
    menu.className = "col-menu";
    menu.addEventListener("click", function (event) {
      event.stopPropagation();
    });

    var sortAsc = document.createElement("button");
    sortAsc.type = "button";
    sortAsc.className = "col-menu-item";
    sortAsc.textContent = isNumber ? "Sort Smallest to Largest" : "Sort A to Z";
    sortAsc.addEventListener("click", function () {
      sortBy(colIndex, true);
      closeMenu();
    });

    var sortDesc = document.createElement("button");
    sortDesc.type = "button";
    sortDesc.className = "col-menu-item";
    sortDesc.textContent = isNumber ? "Sort Largest to Smallest" : "Sort Z to A";
    sortDesc.addEventListener("click", function () {
      sortBy(colIndex, false);
      closeMenu();
    });

    var divider = document.createElement("hr");

    var search = document.createElement("input");
    search.type = "text";
    search.className = "col-menu-search";
    search.placeholder = "Search";

    var valuesBox = document.createElement("div");
    valuesBox.className = "col-menu-values";

    var allValues = uniqueValuesFor(colIndex);
    var currentlyAllowed = Object.prototype.hasOwnProperty.call(columnFilters, colIndex)
      ? columnFilters[colIndex]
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

    var actions = document.createElement("div");
    actions.className = "col-menu-actions";
    var okButton = document.createElement("button");
    okButton.type = "button";
    okButton.className = "col-menu-ok";
    okButton.textContent = "OK";
    okButton.addEventListener("click", function () {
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
        columnFilters[colIndex] = new Set(checked);
      }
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

    menu.appendChild(sortAsc);
    menu.appendChild(sortDesc);
    menu.appendChild(divider);
    menu.appendChild(search);
    menu.appendChild(selectAllLabel);
    menu.appendChild(valuesBox);
    menu.appendChild(actions);
    return menu;
  }

  headers.forEach(function (th, index) {
    if (th.getAttribute("data-col") === "picture") return;
    th.classList.add("sortable");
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
})();
