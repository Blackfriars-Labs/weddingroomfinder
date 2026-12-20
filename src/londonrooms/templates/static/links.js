// Every link to another website opens in a new tab. Links inside this site
// (including when the site is opened from disk) keep opening in place.
(function () {
  "use strict";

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
