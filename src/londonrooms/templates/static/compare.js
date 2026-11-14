(function () {
  "use strict";

  var table = document.querySelector("table.compare");
  if (!table || !table.tHead || !table.tBodies.length) return;

  var tbody = table.tBodies[0];
  var headerRow = table.tHead.rows[0];
  var filterRow = table.tHead.rows[1];
  var daySelect = document.getElementById("day-select");

  var availableColumnIndex = -1;
  for (var i = 0; i < headerRow.cells.length; i++) {
    if (headerRow.cells[i].getAttribute("data-col") === "available") {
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
      var available = days.indexOf(dayToken) !== -1 || (bankHoliday && days.indexOf("bank_holiday") !== -1);
      cell.textContent = available ? "Yes" : "No";
    }
  }

  if (daySelect) {
    daySelect.addEventListener("change", updateAvailability);
    updateAvailability();
  }

  function applyFilters() {
    if (!filterRow) return;
    var filters = [];
    for (var i = 0; i < filterRow.cells.length; i++) {
      var input = filterRow.cells[i].querySelector("input");
      filters.push(input ? input.value.trim().toLowerCase() : "");
    }
    for (var r = 0; r < tbody.rows.length; r++) {
      var row = tbody.rows[r];
      var visible = true;
      for (var c = 0; c < filters.length; c++) {
        if (!filters[c]) continue;
        var cell = row.cells[c];
        var text = cell ? cell.textContent.toLowerCase() : "";
        if (text.indexOf(filters[c]) === -1) {
          visible = false;
          break;
        }
      }
      row.style.display = visible ? "" : "none";
    }
  }

  if (filterRow) {
    for (var f = 0; f < filterRow.cells.length; f++) {
      var filterInput = filterRow.cells[f].querySelector("input");
      if (filterInput) filterInput.addEventListener("input", applyFilters);
    }
  }

  var sortState = { index: -1, ascending: true };

  function cellSortValue(cell) {
    if (!cell) return "";
    if (cell.hasAttribute("data-sort")) {
      var raw = cell.getAttribute("data-sort");
      if (raw === "") return null;
      var num = parseFloat(raw);
      return isNaN(num) ? raw.toLowerCase() : num;
    }
    return cell.textContent.trim().toLowerCase();
  }

  function sortBy(index) {
    var ascending = sortState.index === index ? !sortState.ascending : true;
    sortState = { index: index, ascending: ascending };
    var rows = Array.prototype.slice.call(tbody.rows);
    rows.sort(function (a, b) {
      var av = cellSortValue(a.cells[index]);
      var bv = cellSortValue(b.cells[index]);
      if (av === null) return bv === null ? 0 : 1;
      if (bv === null) return -1;
      if (av < bv) return ascending ? -1 : 1;
      if (av > bv) return ascending ? 1 : -1;
      return 0;
    });
    for (var r = 0; r < rows.length; r++) {
      tbody.appendChild(rows[r]);
    }
    for (var h = 0; h < headerRow.cells.length; h++) {
      headerRow.cells[h].classList.remove("sort-asc", "sort-desc");
    }
    headerRow.cells[index].classList.add(ascending ? "sort-asc" : "sort-desc");
  }

  for (var s = 0; s < headerRow.cells.length; s++) {
    (function (index) {
      var th = headerRow.cells[index];
      th.classList.add("sortable");
      th.addEventListener("click", function () {
        sortBy(index);
      });
    })(s);
  }
})();
