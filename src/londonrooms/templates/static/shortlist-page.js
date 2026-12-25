/*
 * Shortlist page: saved rooms side by side, one per column. A shared link
 * (?rooms=a,b,c) shows those rooms without touching the visitor's own list
 * until they choose to save them. Only stated values are shown.
 */
(function () {
  "use strict";

  var Dates = window.LondonRoomsDates;
  var List = window.LondonRoomsShortlist;
  var root = document.getElementById("shortlist-root");
  if (!root || !Dates || !List) return;
  var ROOT = root.getAttribute("data-root") || "..";

  // No prototype: a stray id such as "constructor" must not look like a room.
  var rooms = Object.create(null);
  try {
    JSON.parse(document.getElementById("shortlist-data").textContent).forEach(function (room) {
      rooms[room.room_id] = room;
    });
  } catch (e) { return; }

  var params = new URLSearchParams(window.location.search);
  function known(list) {
    return list.filter(function (id, i) { return rooms[id] && list.indexOf(id) === i; });
  }
  var linkedIds = (params.get("rooms") || "").split(",").filter(Boolean);
  var sharedIds = known(linkedIds);
  var shared = sharedIds.length > 0;
  // Forget saved rooms the site no longer lists, so the header's count is true.
  if (known(List.read()).length !== List.read().length) List.write(known(List.read()));

  var table = document.getElementById("shortlist-table");
  var head = document.getElementById("shortlist-head");
  var body = document.getElementById("shortlist-body");
  var empty = document.getElementById("shortlist-empty");
  var dateInput = document.getElementById("shortlist-date");
  var copyButton = document.getElementById("shortlist-copy");
  var copyStatus = document.getElementById("shortlist-copy-status");
  var sharedNote = document.getElementById("shortlist-shared");
  var goneNote = document.getElementById("shortlist-gone");
  var keepButton = document.getElementById("shortlist-keep");

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function ids() {
    if (shared) return sharedIds;
    return known(List.read());
  }

  function shareUrl(list) {
    var url = new URL(window.location.href);
    url.search = "";
    url.searchParams.set("rooms", list.join(","));
    if (dateInput.value) url.searchParams.set("date", dateInput.value);
    if (params.get("region")) url.searchParams.set("region", params.get("region"));
    return url.toString();
  }

  // One row: a heading cell and one cell per room, filled by fill(room, td).
  function row(label, list, fill) {
    var tr = el("tr");
    tr.appendChild(el("th", null, label)).setAttribute("scope", "row");
    list.forEach(function (id) {
      var td = el("td");
      fill(rooms[id], td);
      if (!td.childNodes.length) td.appendChild(el("span", "muted", "\u2013"));
      tr.appendChild(td);
    });
    body.appendChild(tr);
  }

  function dayCell(fee, td) {
    if (!fee || !fee.amount) return;
    var strong = el("strong");
    if (fee.several) strong.appendChild(el("span", "summary-from", "from "));
    strong.appendChild(document.createTextNode("\u00a3" + fee.amount));
    td.appendChild(strong);
    // The same warnings as the comparison table.
    if (fee.excludes_hire) td.appendChild(el("span", "shortlist-flag", "+ venue hire"));
    if (fee.stale) {
      td.appendChild(el("span", "shortlist-flag",
        fee.starts ? "starts " + fee.starts : "last published fee: may have changed"));
    }
    if (fee.conflict) td.appendChild(el("span", "shortlist-flag", "check day with the council"));
    (fee.lines || []).forEach(function (text) { td.appendChild(el("span", "shortlist-line", text)); });
    if (fee.note && fee.note !== "from") td.appendChild(el("span", "shortlist-line", fee.note));
    if (fee.changes_on) td.appendChild(el("span", "fee-change", "new fee from " + fee.changes_on));
  }

  function render() {
    var list = ids();
    head.textContent = "";
    body.textContent = "";
    head.appendChild(el("td"));
    table.hidden = !list.length;
    empty.hidden = list.length > 0;
    copyButton.hidden = !list.length;
    sharedNote.hidden = !shared;
    goneNote.hidden = !linkedIds.length || shared;
    if (!list.length) return;

    list.forEach(function (id) {
      var room = rooms[id];
      var th = el("th", "shortlist-room");
      th.setAttribute("scope", "col");
      if (room.image_url) {
        var img = el("img");
        img.src = room.image_url;
        img.alt = "";
        img.loading = "lazy";
        img.addEventListener("error", function () {
          if (room.placeholder_url && img.src.indexOf(room.placeholder_url.replace(/^(\.\.\/)+/, "")) === -1) img.src = room.placeholder_url;
          else img.remove();
        });
        th.appendChild(img);
      }
      th.appendChild(el("span", "shortlist-council", room.authority_name.replace(/^(London|Royal) Borough of /, "")));
      var a = el("a", "shortlist-name", room.room_name);
      a.href = ROOT + "/rooms/" + room.room_id + "/" + (dateInput.value ? "?date=" + dateInput.value : "");
      th.appendChild(a);
      if (!shared) {
        var remove = el("button", "shortlist-remove", "Remove");
        remove.type = "button";
        remove.setAttribute("aria-label", "Remove " + room.room_name);
        remove.addEventListener("click", function () {
          var at = ids().indexOf(id);
          List.toggle(id);
          // The table is drawn again: put focus on the next room's button.
          var buttons = head.querySelectorAll(".shortlist-remove");
          var next = buttons[Math.min(at, buttons.length - 1)] || empty.querySelector("a");
          if (next) next.focus();
        });
        th.appendChild(remove);
      }
      head.appendChild(th);
    });

    row("Type", list, function (room, td) {
      if (room.room_type) td.appendChild(el("span", "type-badge type-" + room.room_type, room.room_type_label));
    });
    row("Capacity", list, function (room, td) {
      if (room.capacity !== null) td.textContent = room.capacity + " " + room.capacity_unit;
    });
    var date = dateInput.value ? Dates.parseDateInputValue(dateInput.value) : null;
    if (date) {
      var dayName = Dates.niceDate(dateInput.value);
      row("On " + dayName, list, function (room, td) {
        var options = room.options || [];
        var on = Dates.feeOn(options, date, room.holidays);
        var day = Dates.dayStatus({
          days: room.available_days, unclear: room.unclear_days,
          someWeeks: room.some_weeks_days, calendar: room.holidays,
        }, date);
        if (day.state === "no") {
          td.appendChild(el("span", "shortlist-closed", day.why || "Not open that day of the week"));
          return;
        }
        if (on.status === "ok") {
          on.choices.forEach(function (c, i) {
            var line = el(i ? "span" : "strong", i ? "shortlist-line" : null,
              Dates.formatPounds(c.amount) + (c.variant ? " " + c.variant : "") + (c.excludesHire ? " + venue hire" : ""));
            td.appendChild(line);
          });
        } else if (on.status === "unpublished") {
          td.appendChild(el("span", "shortlist-line", "Fee for this date not published yet; " +
            (on.latestTo ? "last published " : "later price ") + Dates.formatPounds(on.latest) +
            (on.latestExcludesHire ? " + venue hire" : "")));
        }
        if (day.why) td.appendChild(el("span", "shortlist-flag", day.why));
      });
    }
    // Prices that name no day (a statutory ceremony) have no day row to sit in.
    if (list.some(function (id) { return rooms[id].any_day_price; })) {
      row("Price", list, function (room, td) {
        if (room.any_day_price) td.appendChild(el("strong", null, room.any_day_price));
      });
    }
    ["Mon\u2013Thu", "Friday", "Saturday", "Sun / bank holiday"].forEach(function (label, i) {
      row(label, list, function (room, td) { dayCell((room.day_fees || [])[i], td); });
    });
    row("Address", list, function (room, td) {
      if (room.address) td.textContent = room.address;
      else if (room.postcode) td.textContent = room.postcode;
    });
    row("Check a date", list, function (room, td) {
      var a = el("a", null, "Check your date");
      a.href = ROOT + "/rooms/" + room.room_id + "/" + (dateInput.value ? "?date=" + dateInput.value : "") + "#calendar";
      td.appendChild(a);
    });
  }

  copyButton.addEventListener("click", function () {
    var url = shareUrl(ids());
    var done = function () { copyStatus.textContent = "Link copied. Anyone with it sees these rooms."; };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(done, function () { copyStatus.textContent = url; });
    } else {
      copyStatus.textContent = url;
    }
  });
  keepButton.addEventListener("click", function () {
    var mine = List.read();
    sharedIds.forEach(function (id) { if (mine.indexOf(id) === -1) mine.push(id); });
    List.write(mine);
    shared = false;
    linkedIds = [];
    var kept = new URLSearchParams();
    if (dateInput.value) kept.set("date", dateInput.value);
    if (params.get("region")) kept.set("region", params.get("region"));
    window.history.replaceState(null, "", window.location.pathname + (kept.toString() ? "?" + kept : ""));
    render();
    copyButton.focus();
  });
  // The date goes in the address (so a reload keeps it) and to the other pages.
  function onDate() {
    render();
    var search = Dates.readSearch();
    search.date = dateInput.value;
    Dates.writeSearch(search);
  }
  dateInput.addEventListener("change", onDate);
  dateInput.addEventListener("input", onDate);
  document.addEventListener("shortlist-change", function () { if (!shared) render(); });

  var saved = Dates.readSearch();
  if (saved.date) dateInput.value = saved.date;
  render();
})();
