(function () {
  "use strict";

  var container = document.getElementById("room-map");
  var dataEl = document.getElementById("map-data");
  if (!container || !dataEl || typeof L === "undefined") return;

  var sites = JSON.parse(dataEl.textContent || "[]");
  // Links to rooms/ and authorities/ start from the site root: one level up
  // from London's map/, or as the page says (a region's map sits deeper).
  var ROOT = container.getAttribute("data-root") || "..";

  // Quarter-step zooms let the first view fit the region snugly instead
  // of jumping out to a whole zoom level (Oxford to Canterbury).
  var map = L.map(container, { scrollWheelZoom: true, zoomControl: true, zoomSnap: 0.25, zoomDelta: 0.5 });
  // Standard OpenStreetMap tiles (free, attribution required). Colours are
  // muted in CSS (.leaflet-tile-pane) so the price pins stand out, and
  // inverted in dark mode. (CARTO's lighter basemap now needs an API key.)
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);

  // --- small DOM helpers (all data is set as text, never as HTML) ---

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function link(href, className, text) {
    var a = el("a", className, text);
    a.href = href;
    return a;
  }

  // The room's page, with the search in this page's address.
  function roomUrl(room) {
    return ROOT + "/rooms/" + room.room_id + "/" + window.location.search;
  }

  function money(amount) {
    return amount === null || amount === undefined ? null : "£" + amount;
  }

  var TYPE_DESCRIPTIONS = JSON.parse(
    (document.getElementById("room-type-descriptions") || { textContent: "{}" }).textContent
  );

  function stated(value) {
    return value !== null && value !== undefined && value !== "";
  }

  // --- ID card: only what the council states is shown ---

  function idCard(room, compact) {
    var card = el("article", "id-card" + (compact ? " is-compact" : ""));

    if (room.image_url) {
      var photo = el("div", "id-card-photo");
      var img = el("img");
      img.src = room.image_url;
      img.alt = "";
      // A council image that fails to load is dropped rather than shown broken.
      img.addEventListener("error", function () {
        if (room.placeholder_url && img.src.indexOf(room.placeholder_url.replace(/^(\.\.\/)+/, "")) === -1) img.src = room.placeholder_url;
        else photo.remove();
      });
      photo.appendChild(img);
      card.appendChild(photo);
    }

    var body = el("div", "id-card-body");
    if (!compact) {
      body.appendChild(
        link(ROOT + "/authorities/" + room.authority_id + "/", "id-card-authority", room.authority_name)
      );
      body.appendChild(link(roomUrl(room), "id-card-title", room.room_name));
    }
    if (room.room_type && !compact) {
      var badge = el("span", "type-badge type-" + room.room_type, room.room_type_label);
      badge.title = TYPE_DESCRIPTIONS[room.room_type] || "";
      body.appendChild(badge);
    }

    var facts = el("dl", "id-card-facts");
    function fact(list, label, value, className) {
      if (!stated(value)) return;
      var row = el("div", "id-card-fact" + (className ? " " + className : ""));
      row.appendChild(el("dt", null, label));
      row.appendChild(el("dd", null, value));
      list.appendChild(row);
    }
    fact(facts, "Capacity", room.capacity === null ? null : String(room.capacity));
    if (facts.childNodes.length) body.appendChild(facts);

    var statedFees = (room.day_fees || []).filter(function (fee) {
      return stated(fee.amount);
    });
    if (statedFees.length) {
      body.appendChild(el("p", "id-card-label", "Price per day"));
      var fees = el("div", "id-card-fees");
      statedFees.forEach(function (fee) {
        var cell = el("div", "id-card-fee");
        cell.appendChild(el("span", "id-card-fee-day", fee.label));
        cell.appendChild(
          el("span", "id-card-fee-amount", (fee.several ? "from " : "") + money(fee.amount))
        );
        if (fee.note && fee.note !== "from") cell.appendChild(el("span", "id-card-fee-note", fee.note));
        (fee.lines || []).forEach(function (text) {
          cell.appendChild(el("span", "id-card-fee-note", text));
        });
        if (fee.stale) {
          cell.appendChild(el("span", "id-card-fee-note",
            fee.starts ? "starts " + fee.starts : "last published fee: may have changed"));
        }
        if (fee.changes_on) cell.appendChild(el("span", "id-card-fee-note", "new fee from " + fee.changes_on));
        fees.appendChild(cell);
      });
      body.appendChild(fees);
    }

    if (!statedFees.length && room.any_day_price) {
      body.appendChild(el("p", "id-card-label", "Price"));
      body.appendChild(el("p", "id-card-address", room.any_day_price));
    }

    if (room.options && room.options.some(function (o) { return o[4]; })) {
      body.appendChild(el("p", "id-card-flag", "Fees cover the registrars only: venue hire is extra."));
    }

    if (stated(room.address)) {
      body.appendChild(el("p", "id-card-label", "Address"));
      body.appendChild(el("p", "id-card-address", room.address));
    }

    if (room.booking_url) {
      body.appendChild(link(room.booking_url, "id-card-check", "Check your date with the council"));
    }

    var footer = el("div", "id-card-footer");
    footer.appendChild(link(roomUrl(room), "id-card-more", "Room details →"));
    var where = el("span", "id-card-where");
    where.appendChild(document.createTextNode("Pinned at " + room.postcode + " · "));
    var basis = room.location_basis === "room_record" ? "postcode from council page" : "reviewed postcode";
    where.appendChild(link(room.location_source_url, null, basis));
    footer.appendChild(where);
    body.appendChild(footer);

    card.appendChild(body);
    return card;
  }

  // --- Search: date, guests, budget, kind of ceremony ---

  var Dates = window.LondonRoomsDates;
  var dateInput = document.getElementById("map-date");
  var guestsInput = document.getElementById("map-guests");
  var budgetInput = document.getElementById("map-budget");
  var budgetMinInput = document.getElementById("map-budget-min");
  var nameInput = document.getElementById("map-name");
  var nameFilter = nameInput
    ? window.LondonRoomsSearch.filterBox(nameInput, document.getElementById("map-name-note"), function () {
      onSearch();
      if (!nearPoint && !isSearching(currentSearch())) map.fitBounds(bounds, { padding: [24, 24], maxZoom: 14 });
    })
    : null;
  var typeBoxes = Array.prototype.slice.call(document.querySelectorAll("input[data-room-type]"));
  var resultEl = document.getElementById("map-result");
  var clearBtn = document.getElementById("map-clear");

  function numberFrom(input) {
    if (!input || input.value === "") return null;
    var n = Number(input.value);
    return isNaN(n) || n < 0 ? null : n;
  }

  var councilSelect = document.getElementById("map-council");
  var Near = window.LondonRoomsNear;
  var nearPoint = null;
  var nearMarker = null;

  var openOnlyBox = document.getElementById("map-open-only");
  // Every room, including those without a pin, for the counts.
  var unmappedRooms = [];
  try { unmappedRooms = JSON.parse(document.getElementById("map-unmapped").textContent); } catch (e) { unmappedRooms = []; }
  var allRooms = [];
  // A room offered at several offices has a pin at each but counts once.
  var counted = Object.create(null);
  sites.forEach(function (site) {
    site.rooms.forEach(function (room) {
      if (counted[room.room_id]) return;
      counted[room.room_id] = true;
      allRooms.push(room);
    });
  });
  allRooms = allRooms.concat(unmappedRooms);
  var hiddenEl = document.getElementById("map-hidden");

  // Same search as the comparison table (Dates.searchReason), so both pages
  // count the same rooms.
  function currentSearch() {
    var error = document.getElementById("map-date-error");
    if (error && dateInput) {
      var bad = !!(dateInput.validity && dateInput.validity.badInput);
      var past = !bad && !!dateInput.value && dateInput.value < Dates.isoOf(new Date());
      error.hidden = !(bad || past);
      error.textContent = past ? "This date has passed." : "Enter a full date (day, month and year).";
      dateInput.setAttribute("aria-invalid", bad || past ? "true" : "false");
    }
    return {
      names: nameFilter && nameFilter.ids(),
      council: councilSelect ? councilSelect.value : "",
      date: dateInput && dateInput.value ? Dates.parseDateInputValue(dateInput.value) : null,
      guests: Dates.guestsFrom(guestsInput, document.getElementById("map-guests-error")),
      budget: numberFrom(budgetInput),
      budgetMin: numberFrom(budgetMinInput),
      hide: typeBoxes
        .filter(function (box) { return !box.checked; })
        .map(function (box) { return box.getAttribute("data-room-type"); }),
      openOnly: !openOnlyBox || openOnlyBox.checked,
    };
  }

  function isSearching(q) {
    return Dates.isSearching(q);
  }

  // A map room as the shared search rule sees it.
  function asSearchRoom(room) {
    if (!room.__search) {
      room.__search = {
        id: room.room_id,
        council: room.authority_name,
        area: room.area,
        type: room.room_type,
        capacity: room.capacity,
        days: room.available_days || [],
        unclear: room.unclear_days || [],
        someWeeks: room.some_weeks_days || [],
        options: room.options || [],
      };
    }
    return room.__search;
  }

  // The fee that answers "what would this cost?": that day's fee when a date
  // is picked, else the cheapest stated day fee. Null when not published.
  // Same rule as the table: that date's fee (the last published one as a
  // guide when the date's fee year is not out yet), else the cheapest today.
  function relevantQuote(room, q) {
    return Dates.quoteFor(room.options || [], q.date);
  }

  function roomMatches(room, q) {
    return Dates.searchReason(asSearchRoom(room), q) === null;
  }

  var formatPounds = Dates.formatPounds;

  // A venue's pin price: the cheapest matching room that is not statutory,
  // or the cheapest statutory one when that is all there is.
  function pinPrice(rooms, q) {
    var priced = rooms
      .map(function (room) { return { room: room, quote: relevantQuote(room, q) }; })
      .filter(function (x) { return x.quote !== null; });
    var nonStatutory = priced.filter(function (x) { return x.room.room_type !== "statutory"; });
    var pool = nonStatutory.length ? nonStatutory : priced;
    if (!pool.length) return { value: null, statutory: false, excludesHire: false, unpublished: false };
    var best = pool.reduce(function (m, x) { return x.quote.amount < m.quote.amount ? x : m; });
    return {
      value: best.quote.amount,
      statutory: !nonStatutory.length,
      excludesHire: best.quote.excludesHire,
      // No fee for the date yet: the pin shows last year's, marked "last".
      unpublished: best.quote.unpublished,
    };
  }

  // --- Pop-up: a short list of the venue's rooms; a room expands its card ---

  function priceNote(room, q) {
    var quote = relevantQuote(room, q);
    if (!quote) return "";
    var hire = quote.excludesHire ? " + venue hire" : "";
    if (q.date) return formatPounds(quote.amount) + hire + (quote.unpublished ? " (last published)" : " on your date");
    var amounts = (room.options || []).map(function (o) { return o[1]; });
    var distinct = amounts.filter(function (a, i) { return amounts.indexOf(a) === i; });
    return (distinct.length > 1 ? "from " : "") + formatPounds(quote.amount) + (quote.offer ? " (limited offer)" : "") + hire;
  }

  function popupContent(entry, expandRoomId) {
    var q = currentSearch();
    var rooms = entry.rooms;
    var wrap = el("div", "id-card-stack");
    if (nearPoint) {
      var d = Near.km(nearPoint, entry.site);
      wrap.appendChild(el("p", "near-note", Near.formatKm(d) + " from " + nearPoint.label + ", as the crow flies"));
    }
    if (entry.site.rooms.length === 1) {
      wrap.appendChild(idCard(rooms[0], false));
      return wrap;
    }

    var first = rooms[0];
    var head = el("div", "venue-head");
    head.appendChild(
      link(ROOT + "/authorities/" + first.authority_id + "/", "id-card-authority", first.authority_name)
    );
    if (first.building) head.appendChild(el("p", "venue-title", first.building));
    head.appendChild(el("p", "venue-count", rooms.length + " room" + (rooms.length === 1 ? "" : "s") +
      (isSearching(q) ? " here " + (rooms.length === 1 ? "matches" : "match") + " your search" : " here") + ": choose one for details"));
    wrap.appendChild(head);

    var list = el("ul", "venue-rooms");
    rooms.forEach(function (room) {
      var item = el("li", "venue-room");
      var toggle = el("button", "venue-room-toggle");
      toggle.type = "button";
      toggle.setAttribute("aria-expanded", "false");
      if (room.image_url) {
        var thumb = el("img", "venue-room-thumb");
        thumb.src = room.image_url;
        thumb.alt = "";
        thumb.addEventListener("error", function () {
          if (room.placeholder_url && thumb.src.indexOf(room.placeholder_url.replace(/^(\.\.\/)+/, "")) === -1) thumb.src = room.placeholder_url;
          else thumb.remove();
        });
        toggle.appendChild(thumb);
      }
      var name = el("span", "venue-room-name", room.room_name);
      toggle.appendChild(name);
      var meta = el("span", "venue-room-meta");
      if (room.room_type) meta.appendChild(el("span", "type-badge type-" + room.room_type, room.room_type_label));
      if (room.capacity !== null) meta.appendChild(el("span", "venue-room-seats", room.capacity + " seats"));
      toggle.appendChild(meta);
      var price = priceNote(room, q);
      if (price) toggle.appendChild(el("span", "venue-room-price", price));
      item.appendChild(toggle);

      var detail = el("div", "venue-room-detail");
      detail.hidden = true;
      item.appendChild(detail);

      function setOpen(open) {
        if (open && !detail.childNodes.length) detail.appendChild(idCard(room, true));
        detail.hidden = !open;
        toggle.setAttribute("aria-expanded", open ? "true" : "false");
        item.classList.toggle("is-open", open);
      }
      toggle.addEventListener("click", function () {
        var opening = detail.hidden;
        // One room open at a time keeps the pop-up short.
        Array.prototype.forEach.call(list.querySelectorAll(".venue-room.is-open"), function (other) {
          if (other !== item) other.__setOpen(false);
        });
        setOpen(opening);
        // Re-measure the pop-up without rebuilding it (its content is cached).
        if (activePopup) activePopup.update();
      });
      item.__setOpen = setOpen;
      if (room.room_id === expandRoomId) setOpen(true);
      list.appendChild(item);
    });
    wrap.appendChild(list);

    var hidden = entry.site.rooms.length - rooms.length;
    if (hidden > 0) {
      wrap.appendChild(el("p", "venue-hidden", hidden + " more room" + (hidden === 1 ? "" : "s") +
        " here " + (hidden === 1 ? "does" : "do") + " not match your search."));
    }
    return wrap;
  }

  // --- Markers, grouped into clusters where venues overlap ---

  var layer = L.layerGroup().addTo(map);
  var activePopup = null;
  var CLUSTER_RADIUS = 120; // px: about one bubble wide, so bubbles do not overlap
  var CLUSTER_UNTIL_ZOOM = 15; // from this zoom every venue has its own pin

  function pinIcon(entry) {
    var price = entry.price;
    var pin = el(
      "div",
      "fee-pin" + (price.value === null ? " is-unknown" : "") + (price.statutory ? " is-statutory" : "")
    );
    // A venue with no stated fee gets a plain pin, without a price.
    if (price.value !== null) {
      pin.appendChild(el("span", "fee-pin-amount", (price.unpublished ? "last " : "") + formatPounds(price.value) + (price.excludesHire ? " + hire" : "")));
    }
    if (entry.rooms.length > 1) pin.appendChild(el("span", "fee-pin-count", String(entry.rooms.length)));
    return L.divIcon({ className: "fee-pin-wrap", html: pin.outerHTML, iconSize: null, iconAnchor: [0, 0] });
  }

  function clusterIcon(members) {
    var priced = members.filter(function (m) { return m.price.value !== null; });
    var bubble = el("div", "fee-cluster");
    bubble.appendChild(el("span", "fee-cluster-count", String(members.length)));
    if (priced.length) {
      var cheapest = priced.reduce(function (a, b) { return b.price.value < a.price.value ? b : a; }).price;
      bubble.appendChild(el("span", "fee-cluster-from",
        "from " + formatPounds(cheapest.value) + (cheapest.excludesHire ? " + hire" : "")));
    } else {
      bubble.appendChild(el("span", "fee-cluster-from", "venues"));
    }
    return L.divIcon({ className: "fee-pin-wrap", html: bubble.outerHTML, iconSize: null, iconAnchor: [0, 0] });
  }

  // Room for the card between the map's top edge and the pin.
  function popupMaxHeight() {
    return Math.max(200, container.clientHeight - 90);
  }

  function siteMarker(entry, expandRoomId) {
    var marker = L.marker([entry.site.lat, entry.site.lng], {
      icon: pinIcon(entry),
      title: entry.rooms.map(function (r) { return r.room_name; }).join(", "),
      alt: entry.rooms.map(function (r) { return r.room_name; }).join(", "),
      riseOnHover: true,
      keyboard: true,
    });
    // Build the content once per opening: Leaflet calls this again on
    // update(), and rebuilding would collapse the room that was just opened.
    var content = null;
    marker.bindPopup(function () {
      if (!content) content = popupContent(entry, marker.__expand);
      return content;
    }, {
      maxWidth: 340,
      minWidth: Math.min(300, container.clientWidth - 60),
      // Never taller than the map, so the card's top (photo, close button)
      // is never cut off; it scrolls inside instead.
      maxHeight: popupMaxHeight(),
      // Sit above the pin, not on it.
      offset: [0, -30],
      autoPanPaddingTopLeft: [16, 16],
      autoPanPaddingBottomRight: [16, 16],
      className: "id-card-popup",
    });
    marker.__expand = expandRoomId;
    marker.on("popupopen", function (e) {
      activePopup = e.popup;
      var box = e.popup.getElement();
      if (box) {
        box.setAttribute("role", "dialog");
        box.setAttribute("aria-label", entry.rooms.length === 1
          ? entry.rooms[0].room_name : entry.rooms[0].building || entry.rooms[0].authority_name);
        box.tabIndex = -1;
        // Opened from the keyboard: go to the card, instead of past every other pin.
        if (marker.getElement() === document.activeElement) box.focus({ preventScroll: true });
      }
      if (e.popup.options.maxHeight !== popupMaxHeight()) {
        e.popup.options.maxHeight = popupMaxHeight();
        e.popup.update();
      }
    });
    marker.on("popupclose", function (e) {
      // Focus inside the card would be lost with it: give it back to the pin.
      var box = e.popup.getElement();
      var pin = marker.getElement();
      if (box && pin && box.contains(document.activeElement)) pin.focus({ preventScroll: true });
      activePopup = null;
      marker.__expand = null;
      content = null;
    });
    return marker;
  }

  // Escape closes the open card from inside it too (Leaflet listens on the map only).
  container.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && activePopup) map.closePopup(activePopup);
  });

  var markersByRoom = {};

  function render() {
    var q = currentSearch();
    layer.clearLayers();
    markersByRoom = {};
    var entries = [];
    var shown = Object.create(null);
    sites.forEach(function (site) {
      var rooms = site.rooms.filter(function (room) { return roomMatches(room, q); });
      if (!rooms.length) return;
      rooms.forEach(function (room) { shown[room.room_id] = true; });
      entries.push({ site: site, rooms: rooms, price: pinPrice(rooms, q) });
    });

    // Cheapest first, so each cluster forms around its cheapest venue.
    entries.sort(function (a, b) {
      var av = a.price.value === null ? Infinity : a.price.value;
      var bv = b.price.value === null ? Infinity : b.price.value;
      return av - bv;
    });
    var clustering = map.getZoom() < CLUSTER_UNTIL_ZOOM;
    var points = entries.map(function (e) { return map.latLngToLayerPoint([e.site.lat, e.site.lng]); });
    var used = entries.map(function () { return false; });
    var groups = [];
    for (var i = 0; i < entries.length; i++) {
      if (used[i]) continue;
      used[i] = true;
      var group = [entries[i]];
      if (clustering) {
        for (var j = i + 1; j < entries.length; j++) {
          if (!used[j] && points[i].distanceTo(points[j]) < CLUSTER_RADIUS) {
            used[j] = true;
            group.push(entries[j]);
          }
        }
      }
      groups.push(group);
    }

    // Draw the dearest first so the cheapest sit on top.
    groups.reverse().forEach(function (group) {
      if (group.length === 1) {
        var marker = siteMarker(group[0], null);
        group[0].rooms.forEach(function (room) { markersByRoom[room.room_id] = marker; });
        marker.addTo(layer);
        return;
      }
      var lat = 0;
      var lng = 0;
      group.forEach(function (m) { lat += m.site.lat; lng += m.site.lng; });
      var cluster = L.marker([lat / group.length, lng / group.length], {
        icon: clusterIcon(group),
        title: group.length + " venues: zoom in",
        riseOnHover: true,
        keyboard: true,
      });
      cluster.on("click", function () {
        // Always zoom in at least two levels, so a click never does nothing.
        var groupBounds = L.latLngBounds(group.map(function (m) { return [m.site.lat, m.site.lng]; }));
        var zoom = Math.max(map.getBoundsZoom(groupBounds.pad(0.4)), map.getZoom() + 2);
        map.setView(groupBounds.getCenter(), Math.min(zoom, CLUSTER_UNTIL_ZOOM));
      });
      cluster.addTo(layer);
    });

    var searching = isSearching(q);
    // Count every room, pinned or not, exactly as the table does.
    var reasons = {};
    var matching = 0;
    allRooms.forEach(function (room) {
      var reason = Dates.searchReason(asSearchRoom(room), q);
      if (reason) reasons[reason] = (reasons[reason] || 0) + 1;
      else matching++;
    });
    var offMap = matching - Object.keys(shown).length;
    if (resultEl) {
      resultEl.textContent = searching
        ? matching + " of " + allRooms.length + " rooms match" +
          (entries.length ? ", at " + entries.length + " venue" + (entries.length === 1 ? "" : "s") : "")
        : "";
    }
    if (hiddenEl) {
      var extra = offMap > 0
        ? [offMap + " matching room" + (offMap === 1 ? "" : "s") + " not on the map yet (listed below it)"]
        : [];
      hiddenEl.textContent = searching ? Dates.hiddenSummary(reasons, extra) : "";
    }
    if (clearBtn) clearBtn.hidden = !(searching || nearPoint);
    var placed = document.getElementById("map-placed");
    if (placed) placed.hidden = searching;
    return entries;
  }

  // After a search changes: redraw, show the matching venues, remember the search.
  // Show the postcode and the three nearest matching venues around it.
  function fitNear(entries) {
    var nearest = entries.slice().sort(function (a, b) {
      return Near.km(nearPoint, a.site) - Near.km(nearPoint, b.site);
    }).slice(0, 3);
    var points = [[nearPoint.lat, nearPoint.lng]].concat(nearest.map(function (e) { return [e.site.lat, e.site.lng]; }));
    map.fitBounds(points, { padding: [60, 60], maxZoom: 14 });
  }

  function setNear(point) {
    nearPoint = point;
    if (nearMarker) { nearMarker.remove(); nearMarker = null; }
    if (point) {
      var label = document.createElement("span");
      label.className = "near-pin";
      label.textContent = point.label;
      nearMarker = L.marker([point.lat, point.lng], {
        icon: L.divIcon({ className: "near-pin-wrap", html: label, iconSize: null }),
        interactive: false,
        keyboard: false,
        zIndexOffset: 1000,
      }).addTo(map);
    }
  }

  function onSearch() {
    var entries = render();
    var q = currentSearch();
    if (nearPoint && entries.length) {
      fitNear(entries);
    } else if (isSearching(q) && entries.length) {
      map.fitBounds(entries.map(function (e) { return [e.site.lat, e.site.lng]; }), {
        padding: [48, 48],
        maxZoom: 14,
      });
    }
    Dates.writeSearch({
      // The table's order is kept for the way back.
      sort: Dates.readSearch().sort,
      q: nameInput ? nameInput.value.trim() : "",
      date: dateInput ? dateInput.value : "",
      guests: guestsInput ? guestsInput.value : "",
      budget: budgetInput ? budgetInput.value : "",
      budgetMin: budgetMinInput ? budgetMinInput.value : "",
      council: councilSelect ? councilSelect.value : "",
      hide: typeBoxes
        .filter(function (box) { return !box.checked; })
        .map(function (box) { return box.getAttribute("data-room-type"); }),
      openOnly: !openOnlyBox || openOnlyBox.checked,
    });
  }

  var bounds = sites.map(function (site) { return [site.lat, site.lng]; });
  if (bounds.length) {
    map.fitBounds(bounds, { padding: [24, 24], maxZoom: 14 });
  } else {
    // The region's centre, from the page (central London if it says nothing).
    var centre = (container.getAttribute("data-centre") || "51.5072,-0.1276,10")
      .split(",").map(Number);
    map.setView([centre[0], centre[1]], centre[2]);
  }
  // Start from the search in the URL (shared with the comparison table).
  (function () {
    var saved = Dates.readSearch();
    if (dateInput && saved.date) dateInput.value = saved.date;
    if (guestsInput && saved.guests) guestsInput.value = saved.guests;
    if (budgetInput && saved.budget) budgetInput.value = saved.budget;
    if (budgetMinInput && saved.budgetMin) budgetMinInput.value = saved.budgetMin;
    if (window.LondonRoomsBudget) window.LondonRoomsBudget.sync();
    if (councilSelect && saved.council) councilSelect.value = saved.council;
    if (openOnlyBox) openOnlyBox.checked = saved.openOnly;
    typeBoxes.forEach(function (box) {
      box.checked = saved.hide.indexOf(box.getAttribute("data-room-type")) === -1;
    });
  })();
  var near = Near.wire(document.getElementById("map-near"), function (point) {
    setNear(point);
    onSearch();
    if (!point) map.fitBounds(bounds, { padding: [24, 24], maxZoom: 14 });
  });
  if (near && near.point) setNear(near.point);
  // A link to one room ("#room=...") wins over a name typed earlier.
  var savedName = window.location.hash ? "" : Dates.readSearch().q;
  if (nameInput && savedName) nameInput.value = savedName;
  if (window.location.hash) render();
  else onSearch();
  if (nameFilter && savedName) nameFilter.set(savedName);
  map.on("zoomend", render);

  [dateInput, guestsInput, budgetInput, budgetMinInput].forEach(function (input) {
    if (input) input.addEventListener("input", onSearch);
    if (input) input.addEventListener("change", onSearch);
  });
  if (councilSelect) councilSelect.addEventListener("change", onSearch);
  if (openOnlyBox) openOnlyBox.addEventListener("change", onSearch);
  typeBoxes.forEach(function (box) { box.addEventListener("change", onSearch); });
  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      if (nameFilter) nameFilter.set("");
      [dateInput, guestsInput, budgetInput, budgetMinInput].forEach(function (input) { if (input) input.value = ""; });
      if (window.LondonRoomsBudget) window.LondonRoomsBudget.sync();
      if (councilSelect) councilSelect.value = "";
      if (openOnlyBox) openOnlyBox.checked = true;
      typeBoxes.forEach(function (box) { box.checked = true; });
      if (near) near.clear();
      setNear(null);
      onSearch();
      map.fitBounds(bounds, { padding: [24, 24], maxZoom: 14 });
      if (dateInput && document.activeElement === document.body) dateInput.focus({ preventScroll: true });
    });
  }

  // "View on map" from a room page: map/index.html#room=<room id>
  function openFromHash() {
    var match = /^#room=(.+)$/.exec(window.location.hash);
    if (!match) return;
    var roomId;
    try { roomId = decodeURIComponent(match[1]); } catch (e) { return; }
    var site = sites.filter(function (s) {
      return s.rooms.some(function (r) { return r.room_id === roomId; });
    })[0];
    if (!site) return;
    map.setView([site.lat, site.lng], CLUSTER_UNTIL_ZOOM, { animate: false });
    render();
    // The search hides the very room the link asked for: show it, not the search.
    if (!markersByRoom[roomId] && clearBtn) {
      clearBtn.click();
      map.setView([site.lat, site.lng], CLUSTER_UNTIL_ZOOM, { animate: false });
      render();
    }
    var marker = markersByRoom[roomId];
    if (marker) {
      marker.__expand = roomId;
      marker.openPopup();
    }
    container.scrollIntoView({ block: "center" });
  }
  openFromHash();
  window.addEventListener("hashchange", openFromHash);
})();
