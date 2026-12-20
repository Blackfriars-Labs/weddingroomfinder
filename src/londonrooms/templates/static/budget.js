// Budget as a two-handle slider that is always on show. The chosen amounts
// go into two hidden inputs, with an "input" event, so the table and the map
// search as before. A handle at either end means "no limit".
(function () {
  "use strict";

  function pounds(n) {
    return "\u00a3" + String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  }

  var syncers = [];

  function wire(root) {
    var ceiling = Number(root.getAttribute("data-ceiling")) || 1000;
    var minBox = root.querySelector("[data-budget-min]");
    var maxBox = root.querySelector("[data-budget-max]");
    var slider = root.querySelector(".range-slider");
    var lo = root.querySelector('[data-slide="min"]');
    var hi = root.querySelector('[data-slide="max"]');
    var fill = root.querySelector(".range-fill");
    var readout = root.querySelector(".budget-readout");
    if (!minBox || !maxBox || !slider || !lo || !hi) return;

    // Most fees are under £1,000, so the scale is finer there: £50 steps to
    // £1,000, £100 to £2,000, then £250 up to the dearest fee.
    var stops = [];
    for (var v = 0; v < ceiling; v += v < 1000 ? 50 : v < 2000 ? 100 : 250) stops.push(v);
    stops.push(ceiling);
    var last = stops.length - 1;
    [lo, hi].forEach(function (input) {
      input.min = 0;
      input.max = last;
      input.step = 1;
    });

    function stopFor(amount) {
      var i = 0;
      while (i < last && stops[i + 1] <= amount) i++;
      return i;
    }

    function amount(box) {
      if (box.value === "") return null;
      var n = Number(box.value);
      return isNaN(n) || n < 0 ? null : n;
    }

    function paint() {
      var a = Number(lo.value);
      var b = Number(hi.value);
      if (fill) {
        fill.style.left = (a / last) * 100 + "%";
        fill.style.right = (100 - (b / last) * 100) + "%";
      }
      var min = amount(minBox);
      var max = amount(maxBox);
      if (readout) {
        readout.textContent = min === null && max === null ? "Any price"
          : min === null ? "Up to " + pounds(max)
          : max === null ? pounds(min) + " or more"
          : pounds(min) + " to " + pounds(max);
      }
      lo.setAttribute("aria-valuetext", a === 0 ? "No minimum" : pounds(stops[a]));
      hi.setAttribute("aria-valuetext", b === last ? "No maximum" : pounds(stops[b]));
    }

    // Hidden inputs -> handles (the URL, "Clear search", the guided start).
    function sync() {
      var min = amount(minBox);
      var max = amount(maxBox);
      lo.value = min === null ? 0 : stopFor(min);
      hi.value = max === null ? last : stopFor(max);
      paint();
    }

    function write(handle) {
      var i = Number(handle.value);
      if (handle === lo) minBox.value = i === 0 ? "" : String(stops[i]);
      else maxBox.value = i === last ? "" : String(stops[i]);
      paint();
      (handle === lo ? minBox : maxBox).dispatchEvent(new Event("input", { bubbles: true }));
    }

    // The handles never cross.
    lo.addEventListener("input", function () {
      if (Number(lo.value) > Number(hi.value)) lo.value = hi.value;
      write(lo);
    });
    hi.addEventListener("input", function () {
      if (Number(hi.value) < Number(lo.value)) hi.value = lo.value;
      write(hi);
    });

    // Lift the handle touched last, so two handles at one spot can be parted.
    function lift(handle) {
      lo.style.zIndex = handle === lo ? 3 : 2;
      hi.style.zIndex = handle === hi ? 3 : 2;
    }
    lo.addEventListener("pointerdown", function () { lift(lo); });
    hi.addEventListener("pointerdown", function () { lift(hi); });

    // A press on the bare track (the inputs only take presses on their
    // handles) moves the nearer handle there.
    slider.addEventListener("pointerdown", function (event) {
      if (event.target === lo || event.target === hi) return;
      var box = slider.getBoundingClientRect();
      var at = Math.round(Math.min(1, Math.max(0, (event.clientX - box.left) / box.width)) * last);
      var a = Number(lo.value);
      var b = Number(hi.value);
      var handle = Math.abs(at - a) < Math.abs(at - b) || (a === b && at < a) ? lo : hi;
      handle.value = at;
      lift(handle);
      handle.dispatchEvent(new Event("input", { bubbles: true }));
    });

    syncers.push(sync);
    sync();
  }

  function start() {
    var roots = document.querySelectorAll("[data-budget]");
    for (var i = 0; i < roots.length; i++) wire(roots[i]);
  }

  // Call after setting the hidden inputs from another script.
  window.LondonRoomsBudget = {
    sync: function () { syncers.forEach(function (fn) { fn(); }); },
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
