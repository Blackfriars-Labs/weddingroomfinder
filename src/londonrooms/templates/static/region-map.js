(function () {
  "use strict";

  // The UK region map on a region's home page: while the pointer is over
  // another region, "Go to:" names it (a link for regions on the site);
  // over the page's own region or off the map, only "You're looking at"
  // shows.
  var map = document.querySelector(".uk-map");
  var line = document.querySelector(".region-go-line");
  var slot = document.querySelector(".region-go");
  if (!map || !line || !slot) return;

  function restore() {
    line.hidden = true;
    slot.replaceChildren();
  }

  function show(path) {
    if (path.classList.contains("is-current")) return restore();
    line.hidden = false;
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
