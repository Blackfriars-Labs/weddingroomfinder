/*
 * "Where" search, shared by the home page and the map.
 *
 * - matchesWhere: "" (the whole region), "area:East" or one council's name.
 * - lookup: a UK postcode (or just its first half, e.g. "SW11") to a point.
 *   Only what the visitor types is sent, to postcodes.io (free, open data,
 *   no key); nothing else. The point is kept for this browser tab only
 *   (sessionStorage), never put in the URL.
 * - km: straight-line distance, so it says "as the crow flies".
 */
(function () {
  "use strict";

  var FULL = /^([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})$/;
  var OUTWARD = /^[A-Z]{1,2}\d[A-Z\d]?$/;
  var KEY = "londonrooms.near";

  function normalise(text) {
    var t = String(text || "").toUpperCase().replace(/\s+/g, " ").trim();
    var m = FULL.exec(t.replace(/\s/g, ""));
    if (m) return { kind: "full", text: m[1] + " " + m[2] };
    if (OUTWARD.test(t)) return { kind: "outward", text: t };
    return null;
  }

  function lookup(text) {
    var pc = normalise(text);
    if (!pc) return Promise.reject(new Error("format"));
    var url = "https://api.postcodes.io/" +
      (pc.kind === "full" ? "postcodes/" : "outcodes/") + encodeURIComponent(pc.text);
    // Give up after 10 seconds instead of "Looking up..." for ever.
    var stop = new AbortController();
    var timer = window.setTimeout(function () { stop.abort(); }, 10000);
    return fetch(url, { credentials: "omit", referrerPolicy: "no-referrer", signal: stop.signal })
      .then(function (response) {
        if (response.status === 404) throw new Error("unknown");
        if (!response.ok) throw new Error("service");
        return response.json();
      }, function () { throw new Error("service"); })
      .then(function (data) {
        window.clearTimeout(timer);
        var r = data && data.result;
        if (!r || typeof r.latitude !== "number" || typeof r.longitude !== "number") throw new Error("unknown");
        return { label: pc.text, lat: r.latitude, lng: r.longitude };
      });
  }

  function save(point) {
    try {
      if (point) window.sessionStorage.setItem(KEY, JSON.stringify(point));
      else window.sessionStorage.removeItem(KEY);
    } catch (e) { /* storage off: the point is simply not remembered */ }
  }

  function saved() {
    try {
      var p = JSON.parse(window.sessionStorage.getItem(KEY) || "null");
      return p && typeof p.lat === "number" && typeof p.lng === "number" ? p : null;
    } catch (e) { return null; }
  }

  function km(a, b) {
    var rad = Math.PI / 180;
    var dLat = (b.lat - a.lat) * rad;
    var dLng = (b.lng - a.lng) * rad;
    var h = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
      Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLng / 2) * Math.sin(dLng / 2);
    return 6371 * 2 * Math.asin(Math.sqrt(h));
  }

  function formatKm(n) {
    return (n < 10 ? n.toFixed(1) : String(Math.round(n))) + " km";
  }

  function matchesWhere(where, council, area) {
    if (!where) return true;
    if (where.indexOf("area:") === 0) return area === where.slice(5);
    return council === where;
  }

  var MESSAGES = {
    format: "Enter a UK postcode, e.g. SW11 1JA or SW11.",
    unknown: "That postcode was not found.",
    service: "Could not look up the postcode just now. Try again later.",
  };

  // Wire a postcode field, its Go button and status line.
  //   onPoint(point or null) is called when a point is found or cleared.
  function wire(input, onPoint) {
    if (!input) return null;
    var status = document.getElementById(input.id + "-status");
    var go = document.querySelector('[data-near-for="' + input.id + '"]');
    var note = "Sent to postcodes.io to find it; not stored.";
    // Counts lookups, so a slow answer to an earlier one is ignored.
    var latest = 0;
    function say(text, isError) {
      input.setAttribute("aria-invalid", isError ? "true" : "false");
      if (!status) return;
      status.textContent = text;
      status.classList.toggle("is-error", !!isError);
    }
    // A failed lookup clears the last postcode's distances: they are not this one's.
    function fail(text) {
      save(null);
      say(text, true);
      onPoint(null);
    }
    function run() {
      var value = input.value.trim();
      var mine = ++latest;
      if (!value) { save(null); say(""); onPoint(null); return; }
      if (!normalise(value)) { fail(MESSAGES.format); return; }
      say("Looking up\u2026");
      lookup(value).then(function (point) {
        if (mine !== latest) return;
        save(point);
        input.value = point.label;
        say("Distances from " + point.label + ", as the crow flies.");
        onPoint(point);
      }, function (error) {
        if (mine === latest) fail(MESSAGES[error.message] || MESSAGES.service);
      });
    }
    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") { event.preventDefault(); run(); }
    });
    input.addEventListener("focus", function () {
      if (!input.value && status && !status.textContent) say(note);
    });
    input.addEventListener("blur", function () {
      if (status && status.textContent === note) say("");
    });
    if (go) go.addEventListener("click", run);
    var point = saved();
    if (point) {
      input.value = point.label;
      say("Distances from " + point.label + ", as the crow flies.");
    }
    return {
      point: point,
      clear: function () { latest++; input.value = ""; save(null); say(""); },
    };
  }

  window.LondonRoomsNear = {
    lookup: lookup, km: km, formatKm: formatKm, matchesWhere: matchesWhere,
    wire: wire, saved: saved, normalise: normalise,
  };
})();

/* "only" next to a kind-of-ceremony chip: tick that kind, untick the others. */
document.addEventListener("click", function (event) {
  var button = event.target.closest && event.target.closest("[data-only]");
  if (!button) return;
  var chips = button.closest(".type-chips");
  if (!chips) return;
  var wanted = button.getAttribute("data-only");
  Array.prototype.forEach.call(chips.querySelectorAll("input[data-room-type]"), function (box) {
    var on = box.getAttribute("data-room-type") === wanted;
    if (box.checked !== on) {
      box.checked = on;
      box.dispatchEvent(new Event("change", { bubbles: true }));
    }
  });
});
