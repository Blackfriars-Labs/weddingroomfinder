// Finding a council or a room by name. The box in the header, on every page,
// suggests pages to open. Where rooms are listed (home, map), a second box among
// the filters narrows that list as you type.
// The list of names (search-index.json) is fetched when a box is first used,
// and the matching runs here in the browser.
(function () {
  "use strict";

  var MAX_COUNCILS = 5, MAX_ROOMS = 8;
  // Ignored unless they are all that was typed.
  var SMALL_WORDS = ["a", "and", "at", "in", "of", "the"];
  // Dropped when the full wording finds nothing: "registry office leeds" means Leeds.
  var GENERAL_WORDS = ["register", "registrar", "registrars", "registration", "office", "council", "wedding", "weddings",
    "marriage", "ceremony", "venue", "venues", "room", "rooms", "town", "city", "hall"];
  // Different ways of writing the same word. Many people say "registry office".
  var SAME = { registry: "register", saint: "st", centre: "center" };

  function words(text) {
    return text.normalize("NFD").replace(/[\u0300-\u036f'\u2019]/g, "").toLowerCase()
      .replace(/&/g, " and ").split(/[^a-z0-9]+/).filter(Boolean)
      .map(function (word) { return Object.prototype.hasOwnProperty.call(SAME, word) ? SAME[word] : word; });
  }

  function startsWith(typed, word) { return word.lastIndexOf(typed, 0) === 0; }

  /** One letter wrong, missing, extra or swapped, compared with the start of a longer word. */
  function nearly(typed, word) {
    if (typed.length < 4) return startsWith(typed, word);
    var i = 0;
    while (i < typed.length && typed[i] === word[i]) i++;
    return startsWith(typed.slice(i + 1), word.slice(i + 1)) || startsWith(typed.slice(i), word.slice(i + 1)) ||
      startsWith(typed.slice(i + 1), word.slice(i)) ||
      (typed[i] === word[i + 1] && typed[i + 1] === word[i] && startsWith(typed.slice(i + 2), word.slice(i + 2)));
  }

  function prepare(index) {
    var regions = index.regions.map(function (r) { return { id: r[0], name: r[1], path: r[2] }; });
    return {
      regions: regions,
      councils: index.councils.map(function (c) {
        return { name: c[0], id: c[1], region: regions[c[2]], rooms: c[3], servedBy: c[4] || "", words: words(c[0]) };
      }),
      rooms: index.rooms.map(function (r) {
        var council = index.councils[r[2]];
        return { name: r[0], building: r[1], council: council[0], councilId: council[1], region: regions[council[2]], id: r[3],
          words: words(r[0]), buildingWords: words(r[1]), councilWords: words(council[0]) };
      }),
    };
  }

  function search(names, typed, same) {
    function has(list, word) { return list.some(function (one) { return same(word, one); }); }
    function all(list) { return typed.every(function (word) { return has(list, word); }); }
    function first(list) { return list.length && same(typed[0], list[0]) ? 0 : 1; }
    function best(items, score) {
      return items
        .map(function (item, at) { return { item: item, score: score(item), at: at }; })
        .filter(function (one) { return one.score !== null; })
        .sort(function (a, b) { return a.score - b.score || a.at - b.at; })
        .map(function (one) { return one.item; });
    }
    return {
      councils: best(names.councils, function (c) { return all(c.words) ? first(c.words) : null; }),
      // Best: the room's own name; then its building; then with its council's name.
      rooms: best(names.rooms, function (r) {
        if (all(r.words)) return first(r.words);
        if (all(r.words.concat(r.buildingWords))) return 2 + first(r.buildingWords);
        return all(r.words.concat(r.buildingWords, r.councilWords)) ? 4 : null;
      }),
    };
  }

  /** Councils and rooms matching what was typed; ``close`` when only after allowing a typing slip. */
  function find(names, text) {
    var typed = words(text);
    function without(list) {
      var left = typed.filter(function (word) { return list.indexOf(word) === -1; });
      return left.length ? left : typed;
    }
    typed = without(SMALL_WORDS);
    if (typed.join("").length < 2) return null;
    var telling = without(GENERAL_WORDS);
    var tries = [[typed, startsWith], [telling, startsWith], [typed, nearly], [telling, nearly]];
    for (var i = 0; i < tries.length; i++) {
      var found = search(names, tries[i][0], tries[i][1]);
      found.close = tries[i][1] === nearly;
      if (found.councils.length || found.rooms.length) return found;
    }
    return found;
  }

  /** The rooms a name filter leaves: {ids, elsewhere, close}, or null when too little is typed. */
  function roomsFor(names, text, regionId) {
    var found = find(names, text);
    if (!found) return null;
    var rooms = found.rooms.slice();
    // "City of London" has no room of its own: show those of the council that serves it.
    found.councils.forEach(function (council) {
      if (!council.servedBy) return;
      names.rooms.forEach(function (room) {
        if (room.councilId === council.id && rooms.indexOf(room) === -1) rooms.push(room);
      });
    });
    var ids = Object.create(null), elsewhere = [];
    rooms.forEach(function (room) { if (room.region.id === regionId) ids[room.id] = true; });
    names.regions.forEach(function (region) {
      var n = rooms.filter(function (room) { return room.region === region; }).length;
      if (n && region.id !== regionId) elsewhere.push({ region: region, rooms: n });
    });
    return { ids: ids, elsewhere: elsewhere, close: found.close, any: rooms.length > 0 };
  }

  var here = document.currentScript;
  var root = here ? new URL("../", here.src).href : "";
  var names = null, loading = null;

  function load() {
    if (!loading) {
      loading = fetch(root + "search-index.json")
        .then(function (response) {
          if (!response.ok) throw new Error(String(response.status));
          return response.json();
        })
        .then(function (index) { names = prepare(index); })
        .catch(function () { loading = null; }); // the next key press tries again
    }
    return loading;
  }

  function count(n, one) { return n + " " + one + (n === 1 ? "" : "s"); }

  /** Makes ``input`` a name filter: ``onChange`` runs as the visitor types. ``note`` says what the list cannot. */
  function filterBox(input, note, onChange) {
    var regionId = input.getAttribute("data-region-id");
    var last = null, failed = false;

    function tell() {
      note.textContent = "";
      var text = input.value.trim();
      if (failed) note.textContent = "The search by name could not load. Please check your connection and try again.";
      if (failed || !last) return;
      if (!last.any) { note.textContent = "No council or room found for \u201c" + text + "\u201d."; return; }
      if (last.close) note.appendChild(document.createTextNode("No exact match for \u201c" + text + "\u201d: showing the closest names. "));
      if (!last.elsewhere.length) return;
      note.appendChild(document.createTextNode((Object.keys(last.ids).length ? "Also " : "Found ")));
      last.elsewhere.forEach(function (one, i) {
        if (i) note.appendChild(document.createTextNode(i === last.elsewhere.length - 1 ? " and " : ", "));
        var link = document.createElement("a");
        var params = new URLSearchParams(window.location.search);
        // The council and order chosen here mean nothing in another region.
        ["council", "sort", "region"].forEach(function (key) { params.delete(key); });
        params.set("q", text);
        // The map leads to the other region's map.
        link.href = root + one.region.path + (input.hasAttribute("data-map") ? "map/" : "") + "?" + params;
        link.textContent = count(one.rooms, "room") + " in " + one.region.name;
        note.appendChild(link);
      });
      note.appendChild(document.createTextNode("."));
    }

    function update() {
      last = names && input.value.trim() ? roomsFor(names, input.value, regionId) : null;
      onChange(); // first: it writes the search in the address, which the links copy
      tell();
    }

    function changed() {
      failed = false;
      if (names || !input.value.trim()) { update(); return; }
      load().then(function () { failed = !names; update(); });
    }

    input.addEventListener("focus", load);
    input.addEventListener("input", changed);
    return {
      // Ids of the rooms to keep, or null for no filter.
      ids: function () { return last && last.ids; },
      set: function (text) { input.value = text; changed(); },
    };
  }

  window.LondonRoomsSearch = { prepare: prepare, find: find, roomsFor: roomsFor, filterBox: filterBox };

  // --- The box in the header, on every page ---
  var form = document.getElementById("site-search");
  if (!form) return;
  var input = document.getElementById("site-search-input");
  var list = document.getElementById("site-search-results");
  var status = document.getElementById("site-search-status");
  var options = [], active = -1;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  /** The date and guests already chosen go along to the page that opens. */
  function address(path) {
    var here = new URLSearchParams(window.location.search), kept = new URLSearchParams();
    ["date", "guests"].forEach(function (key) { if (here.get(key)) kept.set(key, here.get(key)); });
    return root + path + (kept.toString() ? "?" + kept : "");
  }

  function close() {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    highlight(-1);
  }

  function highlight(at) {
    if (options[active]) options[active].setAttribute("aria-selected", "false");
    active = at;
    if (options[active]) {
      options[active].setAttribute("aria-selected", "true");
      options[active].scrollIntoView({ block: "nearest" });
      input.setAttribute("aria-activedescendant", options[active].id);
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  function group(title, items, most, describe) {
    if (!items.length) return;
    var box = el("div", "search-group");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", title);
    var heading = el("p", "search-heading", title);
    heading.setAttribute("aria-hidden", "true");
    box.appendChild(heading);
    items.slice(0, most).forEach(function (item) {
      var parts = describe(item);
      var link = el("a", "search-option");
      link.href = address(parts.path);
      link.id = "search-option-" + options.length;
      link.tabIndex = -1;
      link.setAttribute("role", "option");
      link.setAttribute("aria-selected", "false");
      link.appendChild(el("span", "search-name", parts.name));
      link.appendChild(document.createTextNode(" "));
      link.appendChild(el("span", "search-detail", parts.detail));
      options.push(link);
      box.appendChild(link);
    });
    list.appendChild(box);
  }

  function note(text) {
    var line = el("p", "search-note", text);
    line.setAttribute("aria-hidden", "true"); // the status line says it aloud
    list.appendChild(line);
  }

  function show() {
    list.textContent = "";
    options = [];
    highlight(-1);
    var found = names && find(names, input.value);
    if (names && !found) { status.textContent = ""; close(); return; }
    var said;
    if (!names) {
      said = "The search could not load. Please check your connection and try again.";
      note(said);
    } else if (!found.councils.length && !found.rooms.length) {
      said = "No council or room found for \u201c" + input.value.trim() + "\u201d.";
      note(said);
    } else {
      said = count(found.councils.length, "council") + " and " + count(found.rooms.length, "room") + " found.";
      if (found.close) { said = "No exact match. Closest names: " + said; note("No exact match. Closest names:"); }
      group("Councils", found.councils, MAX_COUNCILS, function (c) {
        return { name: c.name, path: "authorities/" + c.id + "/",
          detail: c.servedBy ? "See " + c.servedBy + ", which runs its register office" : count(c.rooms, "room") + " \u00b7 " + c.region.name.replace(/^the /, "") };
      });
      group("Rooms", found.rooms, MAX_ROOMS, function (r) {
        return { name: r.name, path: "rooms/" + r.id + "/", detail: (r.building && r.building !== r.name ? r.building + " \u00b7 " : "") + r.council };
      });
      var more = Math.max(0, found.councils.length - MAX_COUNCILS) + Math.max(0, found.rooms.length - MAX_ROOMS);
      if (more) note(more + " more: add a word, such as the town, to narrow it down.");
    }
    status.textContent = said;
    list.hidden = false;
    list.scrollTop = 0;
    input.setAttribute("aria-expanded", "true");
  }

  function update() {
    if (names) { show(); return Promise.resolve(); }
    return load().then(function () { if (input.value.trim()) show(); });
  }

  input.addEventListener("focus", function () { load(); if (names && input.value.trim()) show(); });
  input.addEventListener("input", update);
  input.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !list.hidden) {
      event.preventDefault(); // the first Escape closes the list and keeps the words
      close();
    } else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && !event.altKey) {
      event.preventDefault();
      if (list.hidden) { update(); return; }
      if (!options.length) return;
      // Past either end, back to the box itself.
      var next = active + (event.key === "ArrowDown" ? 1 : -1);
      highlight(next < -1 ? options.length - 1 : next >= options.length ? -1 : next);
    }
  });
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (!input.value.trim()) { input.focus(); return; }
    update().then(function () {
      var chosen = options[active] || options[0];
      if (chosen) window.location.href = chosen.href;
    });
  });
  // Keep the keyboard in the box while a result is being clicked.
  list.addEventListener("mousedown", function (event) { event.preventDefault(); });
  document.addEventListener("click", function (event) { if (!form.contains(event.target)) close(); });
  form.addEventListener("focusout", function (event) { if (!form.contains(event.relatedTarget)) close(); });
})();
