/*
 * Shortlist: rooms the couple saves, kept in this browser (localStorage),
 * never sent anywhere. Any [data-save-room] button toggles a room; the
 * "Shortlist" link in the header shows the count.
 */
(function () {
  "use strict";

  var KEY = "londonrooms.shortlist";

  function read() {
    try {
      var ids = JSON.parse(window.localStorage.getItem(KEY) || "[]");
      return Array.isArray(ids) ? ids.filter(function (id) { return typeof id === "string"; }) : [];
    } catch (e) { return []; }
  }

  function write(ids) {
    try { window.localStorage.setItem(KEY, JSON.stringify(ids)); } catch (e) {
      announce("Your browser is blocking storage, so rooms cannot be saved.");
    }
    sync();
  }

  // A short message at the foot of the window, read out too.
  function announce(text) {
    var note = document.getElementById("shortlist-note");
    if (!note) {
      note = document.createElement("p");
      note.id = "shortlist-note";
      note.className = "page-note";
      note.setAttribute("role", "status");
      document.body.appendChild(note);
    }
    note.textContent = text;
    window.clearTimeout(note.__timer);
    note.__timer = window.setTimeout(function () { note.textContent = ""; }, 6000);
  }

  function has(id) { return read().indexOf(id) !== -1; }

  function toggle(id) {
    var ids = read();
    var at = ids.indexOf(id);
    if (at === -1) ids.push(id); else ids.splice(at, 1);
    write(ids);
  }

  function sync() {
    var ids = read();
    var count = document.getElementById("nav-shortlist-count");
    if (count) {
      count.hidden = !ids.length;
      count.textContent = ids.length ? String(ids.length) : "";
    }
    var buttons = document.querySelectorAll("[data-save-room]");
    for (var i = 0; i < buttons.length; i++) {
      var saved = ids.indexOf(buttons[i].getAttribute("data-save-room")) !== -1;
      buttons[i].setAttribute("aria-pressed", saved ? "true" : "false");
      var label = buttons[i].querySelector(".save-label");
      if (label) label.textContent = saved ? "Saved" : "Save";
    }
    document.dispatchEvent(new CustomEvent("shortlist-change", { detail: ids }));
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("[data-save-room]");
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    toggle(button.getAttribute("data-save-room"));
  });
  // Another tab changed the list.
  window.addEventListener("storage", function (event) { if (event.key === KEY) sync(); });

  window.LondonRoomsShortlist = { read: read, write: write, has: has, toggle: toggle, sync: sync };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", sync);
  else sync();
})();
