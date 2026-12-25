/*
 * Room page: the two-year calendar of days and prices, and the form that asks
 * the council whether a date is free. The calendar shows the days the room
 * normally holds ceremonies, never which dates are free. The form is on the
 * page only when the council's email address is approved.
 */
(function () {
  "use strict";

  var Dates = window.LondonRoomsDates;
  var section = document.getElementById("calendar");
  if (!section || !Dates) return;

  function list(name) {
    return (section.getAttribute("data-" + name) || "").split(" ").filter(Boolean);
  }
  var options;
  try { options = JSON.parse(section.getAttribute("data-options") || "[]"); } catch (e) { return; }
  var room = { days: list("days"), unclear: list("unclear"), someWeeks: list("some-weeks") };
  var noticeDays = Number(section.getAttribute("data-notice-days"));

  var grid = document.getElementById("cal-months");
  var jump = document.getElementById("cal-jump");
  var prev = document.getElementById("cal-prev");
  var next = document.getElementById("cal-next");
  var picked = document.getElementById("cal-picked");
  var pickedDate = document.getElementById("cal-picked-date");
  var pickedText = document.getElementById("cal-picked-text");
  var ask = document.getElementById("cal-ask");
  var form = document.getElementById("enquiry-form");

  var MONTHS = 25; // this month and the 24 after it: a full two years ahead
  var now = new Date();
  var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  var last = new Date(today.getFullYear() + 2, today.getMonth(), today.getDate());
  var offset = 0;
  var chosen = null;

  function monthAt(i) { return new Date(today.getFullYear(), today.getMonth() + i, 1); }
  function monthName(d) { return d.toLocaleDateString("en-GB", { month: "long", year: "numeric" }); }
  function longDate(d) {
    return d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  }
  function shown() { return window.matchMedia("(min-width: 761px)").matches ? 3 : 1; }
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  // What the page knows about one date: open or not, and its price.
  function about(date) {
    var status = Dates.dayStatus(room, date);
    var fee = Dates.feeOn(options, date);
    var price = null;
    if (fee.status === "ok") price = { amount: fee.amount, guide: false, several: fee.choices.length > 1, hire: fee.excludesHire };
    else if (fee.status === "unpublished") price = { amount: fee.latest, guide: true, several: false, hire: fee.latestExcludesHire };
    return { state: status.state, why: status.why, price: price };
  }

  function dayCell(date) {
    var info = about(date);
    var out = date < today || date > last;
    if (out || info.state === "no") {
      var closed = el("span", "cal-day is-closed", String(date.getDate()));
      closed.setAttribute("aria-hidden", "true");
      return closed;
    }
    var button = el("button", "cal-day is-" + info.state, String(date.getDate()));
    button.type = "button";
    button.setAttribute("data-date", Dates.isoOf(date));
    button.setAttribute("aria-pressed", chosen && Dates.isoOf(chosen) === Dates.isoOf(date) ? "true" : "false");
    var label = longDate(date);
    if (info.price) {
      button.appendChild(el(
        "span", "cal-price" + (info.price.guide ? " is-guide" : ""),
        (info.price.guide ? "~" : "") + Dates.formatPounds(Math.round(info.price.amount))
      ));
      label += ", " + (info.price.guide ? "guide price " : info.price.several ? "from " : "") + Dates.formatPounds(info.price.amount);
    }
    if (info.state === "check") label += ", check with the council";
    button.setAttribute("aria-label", label);
    return button;
  }

  function monthTable(first) {
    var box = el("div", "cal-month");
    box.appendChild(el("h3", "cal-month-name", monthName(first)));
    var days = el("div", "cal-days");
    ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].forEach(function (name) {
      var head = el("span", "cal-weekday", name);
      head.setAttribute("aria-hidden", "true");
      days.appendChild(head);
    });
    for (var blank = (first.getDay() + 6) % 7; blank > 0; blank--) days.appendChild(el("span"));
    var count = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate();
    for (var d = 1; d <= count; d++) {
      days.appendChild(dayCell(new Date(first.getFullYear(), first.getMonth(), d)));
    }
    box.appendChild(days);
    return box;
  }

  function render() {
    var size = shown();
    offset = Math.max(0, Math.min(offset, MONTHS - size));
    grid.textContent = "";
    for (var i = 0; i < size; i++) grid.appendChild(monthTable(monthAt(offset + i)));
    jump.value = String(offset);
    prev.disabled = offset === 0;
    next.disabled = offset >= MONTHS - size;
  }

  function choose(date) {
    chosen = date;
    Array.prototype.forEach.call(grid.querySelectorAll("button.cal-day"), function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-date") === Dates.isoOf(date) ? "true" : "false");
    });
    var info = about(date);
    var parts = [];
    if (info.price) {
      parts.push(info.price.guide
        ? "Guide price " + Dates.formatPounds(info.price.amount) + ": the fee for this date is not published yet."
        : (info.price.several ? "From " : "") + Dates.formatPounds(info.price.amount) + (info.price.hire ? ", plus venue hire." : "."));
    } else {
      parts.push("No price published for this day.");
    }
    if (info.why) parts.push(info.why + ".");
    if (noticeDays && (date - today) / 86400000 < noticeDays) {
      parts.push("This is very soon: notice of marriage must be given at least " + noticeDays + " days before.");
    }
    pickedDate.textContent = longDate(date);
    pickedText.textContent = parts.join(" ");
    picked.hidden = false;
    // The cost estimate below follows the date picked here.
    var estimate = document.getElementById("est-date");
    if (estimate) {
      estimate.value = Dates.isoOf(date);
      estimate.dispatchEvent(new Event("change"));
    }
    if (form) {
      fillMessage();
      showSent();
    }
  }

  for (var m = 0; m < MONTHS; m++) {
    var option = el("option", "", monthName(monthAt(m)));
    option.value = String(m);
    jump.appendChild(option);
  }
  jump.addEventListener("change", function () { offset = Number(jump.value); render(); });
  prev.addEventListener("click", function () { offset -= shown(); render(); });
  next.addEventListener("click", function () { offset += shown(); render(); });
  grid.addEventListener("click", function (event) {
    var button = event.target.closest("button[data-date]");
    if (button) choose(Dates.parseDateInputValue(button.getAttribute("data-date")));
  });
  var wide = shown();
  window.addEventListener("resize", function () { if (shown() !== wide) { wide = shown(); render(); } });

  // --- The form: "ask the council if this date is free" ---
  var message, email, status, send, written = "";
  var sentBox = document.getElementById("enquiry-sent");
  var sentDate = ""; // the date last asked about: its form stays closed, so it is not sent twice

  /** The date just asked about shows "Success!"; any other date can still be asked about. */
  function showSent() {
    var isSent = sentDate === Dates.isoOf(chosen);
    if (isSent) form.hidden = true;
    ask.hidden = isSent;
    sentBox.hidden = !isSent;
  }

  function fillMessage() {
    // Never overwrite words the couple typed themselves.
    if (message.value && message.value !== written) return;
    var guests = Dates.readSearch().guests;
    written =
      "Hello,\n\nWe would like to marry in " + form.getAttribute("data-room") + " on " + longDate(chosen) +
      (guests ? ", with about " + guests + " guests" : "") +
      ".\n\nIs this date free, and at what times? Please also tell us the total cost and how to book.\n\nThank you";
    message.value = written;
  }

  // The robot check (Cloudflare Turnstile). It gives the page a pass that works
  // once; the server asks Cloudflare whether the pass is real.
  var pass = "", widget = null, checkState = "";
  var CHECK_FAILED = "The check that you are not a robot could not load. Please turn off any blocker for this page and " +
    "reload it, or contact the council directly.";

  var CHECK_FIRST = "Please complete the check that you are not a robot, then send again.";

  function loadCheck() {
    if (checkState === "loading" || checkState === "ready") return;
    checkState = "loading";
    var script = document.createElement("script");
    script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    script.async = true;
    script.onload = function () {
      checkState = "ready";
      widget = window.turnstile.render("#enquiry-check", {
        sitekey: form.getAttribute("data-turnstile"),
        action: "enquiry",
        theme: "light",
        size: "flexible",
        callback: function (token) { pass = token; checkState = "ready"; if (status.textContent === CHECK_FAILED || status.textContent === CHECK_FIRST) say(""); },
        "expired-callback": function () { pass = ""; },
        "error-callback": function () { pass = ""; checkState = "failed"; say(CHECK_FAILED, true); return true; },
      });
    };
    script.onerror = function () { script.remove(); checkState = "failed"; say(CHECK_FAILED, true); };
    document.head.appendChild(script);
  }

  function newPass() {
    pass = "";
    if (widget !== null) window.turnstile.reset(widget);
  }

  function say(text, isError) {
    status.textContent = text;
    status.classList.toggle("is-error", !!isError);
  }

  if (form) {
    message = document.getElementById("enquiry-message");
    email = document.getElementById("enquiry-email");
    status = document.getElementById("enquiry-status");
    send = form.querySelector("button[type=submit]");
    ask.addEventListener("click", function () {
      form.hidden = false;
      loadCheck();
      if (!pass && checkState === "ready") newPass(); // the last one was used
      form.scrollIntoView({ block: "nearest" });
      email.focus({ preventScroll: true });
    });
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (send.getAttribute("aria-disabled") === "true") return; // already sending
      if (!email.value.trim() || !email.checkValidity()) {
        say("Please enter your email address, so the council's reply can reach you.", true);
        email.focus();
        return;
      }
      if (!message.value.trim()) {
        say("Please write a message.", true);
        message.focus();
        return;
      }
      if (!pass) {
        if (checkState === "failed") { say(CHECK_FAILED, true); if (widget === null) loadCheck(); }
        else say(CHECK_FIRST, true);
        return;
      }
      send.setAttribute("aria-disabled", "true");
      say("Sending…");
      var date = Dates.isoOf(chosen);
      var address = email.value.trim();
      fetch(form.action, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          room: form.getAttribute("data-room-id"),
          date: date,
          email: address,
          message: message.value.trim(),
          website: form.elements.website.value,
          check: pass,
        }),
      })
        .then(function (response) {
          return response.json().catch(function () { return {}; }).then(function (reply) {
            if (!response.ok || !reply.ok) throw new Error(reply.error || "");
            var done = "Sent to " + form.getAttribute("data-council") + ". They will reply to " + address +
              (reply.ref ? " (reference " + reply.ref + ")" : "") +
              ". Your date is not booked until the council confirms it.";
            pass = ""; // each pass works once
            sentDate = date;
            document.getElementById("enquiry-sent-text").textContent = done;
            // Another date was picked while this one was being sent: its form stays open.
            if (date !== Dates.isoOf(chosen)) { say(done); newPass(); return; }
            say("");
            message.value = ""; // written afresh for the next date
            showSent();
            sentBox.focus({ preventScroll: true });
            sentBox.scrollIntoView({ block: "nearest" });
          });
        })
        .catch(function (error) {
          // The server's own words when it gave a reason; not a browser error.
          var known = error && !(error instanceof TypeError) && error.message;
          say(known || "Sorry, your message could not be sent. Please try again in a few minutes.", true);
          newPass(); // each pass works once
        })
        .then(function () { send.removeAttribute("aria-disabled"); });
    });
  }

  section.hidden = false;
  var asked = Dates.readSearch().date;
  var start = asked ? Dates.parseDateInputValue(asked) : null;
  if (start && start >= today && start <= last) {
    offset = (start.getFullYear() - today.getFullYear()) * 12 + start.getMonth() - today.getMonth();
    render();
    choose(start);
  } else {
    render();
  }
  // Hidden until now, so the browser could not go to it itself.
  if (window.location.hash === "#calendar") section.scrollIntoView();
})();
