(function () {
  "use strict";

  // The UK region map on a region's home page: while the pointer is over a
  // region, "Go to:" names it (a link for regions on the site); moving off
  // the map brings back the list of the site's other regions.
  var map = document.querySelector(".uk-map");
  var slot = document.querySelector(".region-go");
  if (!map || !slot) return;
  var original = Array.prototype.slice.call(slot.childNodes);

  function restore() {
    slot.replaceChildren.apply(slot, original);
  }

  function show(path) {
    if (path.classList.contains("is-current")) return restore();
    var name = path.getAttribute("data-name");
    var href = path.getAttribute("data-href");
    if (href) {
      var a = document.createElement("a");
      a.href = href;
      a.textContent = name;
      slot.replaceChildren(a);
    } else {
      slot.replaceChildren(document.createTextNode(name));
    }
  }

  map.addEventListener("pointerover", function (event) {
    var path = event.target.closest && event.target.closest(".uk-region");
    if (path) show(path);
  });
  map.addEventListener("pointerleave", restore);
  map.addEventListener("focusin", function (event) {
    var path = event.target.querySelector && event.target.querySelector(".uk-region");
    if (path) show(path);
  });
  map.addEventListener("focusout", restore);
})();
