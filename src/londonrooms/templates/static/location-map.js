// The room page's "Where it is" map: the room's office (or offices) on
// OpenStreetMap, with zoom buttons. The page scrolls past it as usual;
// clicking the map lets the mouse wheel zoom it too.
(function () {
  "use strict";
  var container = document.getElementById("location-map");
  var data = document.getElementById("location-pins");
  if (!container || !data || typeof L === "undefined") return;
  var pins = JSON.parse(data.textContent);
  if (!pins.length) return;

  var map = L.map(container, { scrollWheelZoom: false, zoomControl: true, zoomSnap: 0.5 });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);

  var points = pins.map(function (pin) {
    var bubble = document.createElement("span");
    bubble.className = "fee-pin";
    bubble.textContent = pin.label; // text only, never HTML from the data
    L.marker([pin.lat, pin.lng], {
      icon: L.divIcon({ className: "fee-pin-wrap", html: bubble.outerHTML, iconSize: null, iconAnchor: [0, 0] }),
      title: pin.label,
      keyboard: false,
    }).addTo(map);
    return [pin.lat, pin.lng];
  });
  if (points.length === 1) map.setView(points[0], 16);
  else map.fitBounds(points, { padding: [60, 60], maxZoom: 16 });

  // Wheel zoom only once the visitor has chosen the map, so scrolling the page never gets caught.
  map.on("click focus", function () { map.scrollWheelZoom.enable(); });
  container.addEventListener("mouseleave", function () { map.scrollWheelZoom.disable(); });
})();
