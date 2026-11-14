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

  function updateAvailability() {
    if (availableColumnIndex === -1) return;
    var day = daySelect ? daySelect.value : "";
    for (var r = 0; r < tbody.rows.length; r++) {
      var row = tbody.rows[r];
      var cell = row.cells[availableColumnIndex];
      if (!cell) continue;
      if (!day) {
        cell.textContent = "–";
        continue;
      }
      var days = (row.getAttribute("data-days") || "").split(",");
      cell.textContent = days.indexOf(day) !== -1 ? "Yes" : "No";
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
