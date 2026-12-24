(function () {
  "use strict";

  // The Guides page: the topic and region buttons show only the matching
  // guide cards. Without this script every card shows.
  var list = document.getElementById("guide-cards");
  var none = document.getElementById("guide-cards-none");
  if (!list) return;
  var chosen = { topic: "", region: "" };

  function apply() {
    var shown = 0;
    Array.prototype.forEach.call(list.children, function (card) {
      var match = (!chosen.topic || card.getAttribute("data-topic") === chosen.topic) &&
        (!chosen.region || card.getAttribute("data-region") === chosen.region);
      card.hidden = !match;
      if (match) shown += 1;
    });
    if (none) none.hidden = shown > 0;
  }

  document.querySelectorAll(".guides-filter").forEach(function (group) {
    var key = group.getAttribute("data-filter");
    group.addEventListener("click", function (event) {
      var button = event.target.closest && event.target.closest("button");
      if (!button) return;
      chosen[key] = button.getAttribute("data-value");
      group.querySelectorAll("button").forEach(function (b) {
        b.setAttribute("aria-pressed", b === button ? "true" : "false");
      });
      apply();
    });
  });
})();
