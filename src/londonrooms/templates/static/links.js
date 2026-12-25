// Every link to another website opens in a new tab. Links inside this site
// (including when the site is opened from disk) keep opening in place.
(function () {
  "use strict";

  var script = document.currentScript;

  function isExternal(a) {
    if (!a.href || a.protocol === "javascript:") return false;
    if (a.protocol !== "http:" && a.protocol !== "https:") return false;
    return a.origin !== window.location.origin;
  }

  function mark(a) {
    if (!isExternal(a)) return;
    a.target = "_blank";
    // noopener: the new tab cannot control this one; noreferrer: no referrer sent.
    a.rel = "noopener noreferrer";
  }

  function markAll(root) {
    var links = root.querySelectorAll("a[href]");
    for (var i = 0; i < links.length; i++) mark(links[i]);
  }

  markAll(document);

  // A search in the address (date, guests...) goes along to the pages that
  // use it, whichever page the visitor passes through. Pages with their own
  // search (home, map) keep these links up to date after this.
  var SEARCH_KEYS = ["q", "date", "guests", "budgetmin", "budget", "council", "hide", "sort", "open"];
  var here = new URLSearchParams(window.location.search);

  // One About, Contact, Privacy and Shortlist page serves every region. Reached
  // from a region ("?region=scotland"), its links lead back to that region.
  var region = here.get("region");
  var regions = (document.documentElement.getAttribute("data-other-regions") || "").split(" ");
  if (region && regions.indexOf(region) !== -1) {
    var root = new URL("../", script.src).href;
    Array.prototype.forEach.call(document.querySelectorAll("a[href]"), function (a) {
      if (a.getAttribute("href").charAt(0) === "#" || a.href.indexOf(root) !== 0) return;
      var url = new URL(a.href);
      var page = (url.origin + url.pathname).slice(root.length);
      if (["", "map/", "guides/", "guide/"].indexOf(page) !== -1) {
        a.setAttribute("href", root + region + "/" + page + url.search + url.hash);
      } else if (["about/", "contact/", "privacy/", "shortlist/"].indexOf(page) !== -1) {
        url.searchParams.set("region", region);
        a.setAttribute("href", url.href);
      }
    });
  }

  var kept = new URLSearchParams();
  SEARCH_KEYS.forEach(function (key) { if (here.get(key)) kept.set(key, here.get(key)); });
  if (kept.toString()) {
    Array.prototype.forEach.call(document.querySelectorAll("a[data-keeps-search]"), function (a) {
      var parts = a.getAttribute("href").split("#");
      var from = /[?&](region=[^&]*)/.exec(parts[0]);
      a.setAttribute("href", parts[0].split("?")[0] + "?" + kept + (from ? "&" + from[1] : "") + (parts[1] ? "#" + parts[1] : ""));
    });
  }

  // A table wider than its box scrolls sideways: say so, and let the keyboard in.
  if (window.ResizeObserver) {
    Array.prototype.forEach.call(document.querySelectorAll(".table-wrap, .shortlist-scroll"), function (box) {
      var hint = document.createElement("p");
      hint.className = "scroll-hint";
      hint.textContent = "Swipe sideways to see the whole table \u2192";
      hint.setAttribute("aria-hidden", "true");
      hint.hidden = true;
      box.parentNode.insertBefore(hint, box);
      var watch = new ResizeObserver(function () {
        var wide = box.scrollWidth > box.clientWidth + 2;
        hint.hidden = !wide;
        if (wide) box.tabIndex = 0;
      });
      watch.observe(box);
      if (box.querySelector("table")) watch.observe(box.querySelector("table"));
    });
  }

  // Links created later (map pop-ups, map attribution) are marked as they are
  // clicked, before the browser follows them.
  document.addEventListener(
    "click",
    function (event) {
      var a = event.target && event.target.closest ? event.target.closest("a[href]") : null;
      if (a) mark(a);
    },
    true
  );
})();
