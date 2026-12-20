/*
 * Guided start (home page): four questions, one at a time, that fill in the
 * search below and show the results. Opens by itself on a first visit (no
 * search in the URL); "Help me choose" brings it back. Answers stay in this
 * browser; a postcode is looked up only through the search's own field.
 */
(function () {
  "use strict";

  var panel = document.getElementById("guided");
  var opener = document.getElementById("guided-open");
  if (!panel || !opener) return;
  var Near = window.LondonRoomsNear;
  var SEEN = "londonrooms.guided";

  var steps = Array.prototype.slice.call(panel.querySelectorAll(".guided-step"));
  var progress = document.getElementById("guided-progress");
  var back = document.getElementById("guided-back");
  var closeBtn = document.getElementById("guided-close");
  var dateInput = document.getElementById("guided-date");
  var postcodeInput = document.getElementById("guided-postcode");
  var postcodeGo = document.getElementById("guided-postcode-go");
  var postcodeStatus = document.getElementById("guided-postcode-status");
  var current = 0;
  var answers = { date: "", guests: "", where: "", postcode: "", budget: "" };

  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function iso(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  var today = new Date();
  dateInput.min = iso(today);
  dateInput.max = iso(new Date(today.getFullYear() + 2, today.getMonth(), today.getDate()));

  function show(index, focus) {
    current = index;
    steps.forEach(function (step, i) { step.hidden = i !== index; });
    progress.textContent = "Question " + (index + 1) + " of " + steps.length;
    back.hidden = index === 0;
    if (focus) {
      var q = steps[index].querySelector(".guided-q");
      if (q) q.focus();
    }
  }

  function setOpen(open) {
    panel.hidden = !open;
    opener.hidden = open;
    opener.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function remember() {
    try { window.localStorage.setItem(SEEN, "1"); } catch (e) { /* storage off */ }
  }

  function seen() {
    try { return window.localStorage.getItem(SEEN) === "1"; } catch (e) { return false; }
  }

  function setField(id, value, eventName) {
    var input = document.getElementById(id);
    if (!input) return;
    input.value = value;
    input.dispatchEvent(new Event(eventName, { bubbles: true }));
  }

  function finish() {
    remember();
    setField("day-select", answers.date, "change");
    setField("guests-input", answers.guests, "input");
    setField("budget-min-input", "", "input");
    setField("budget-input", answers.budget, "input");
    if (window.LondonRoomsBudget) window.LondonRoomsBudget.sync();
    setField("council-select", answers.where, "change");
    var sort = document.getElementById("sort-select");
    if (answers.postcode) {
      // The search's own postcode field looks it up and sorts nearest first.
      var near = document.getElementById("near-input");
      var go = document.querySelector('[data-near-for="near-input"]');
      if (near && go) { near.value = answers.postcode; go.click(); }
    } else if (sort) {
      sort.value = answers.date ? "available:asc" : "price:asc";
      sort.dispatchEvent(new Event("change", { bubbles: true }));
    }
    opener.textContent = "Start the questions again";
    setOpen(false);
    var results = document.getElementById("results");
    var panelTop = document.querySelector(".compare-panel");
    if (panelTop) panelTop.scrollIntoView({ behavior: "smooth", block: "start" });
    if (results) results.focus({ preventScroll: true });
  }

  function next() {
    if (current < steps.length - 1) show(current + 1, true);
    else finish();
  }

  panel.addEventListener("click", function (event) {
    var choice = event.target.closest(".guided-choice");
    if (!choice || choice === postcodeGo) return;
    var step = choice.closest(".guided-step").getAttribute("data-step");
    var value = choice.getAttribute("data-value") || "";
    if (step === "date") { answers.date = ""; dateInput.value = ""; }
    if (step === "guests") answers.guests = value;
    if (step === "where") { answers.where = value; answers.postcode = ""; }
    if (step === "budget") answers.budget = value;
    next();
  });

  // A full date moves on by itself; the browser keeps it to the allowed range.
  dateInput.addEventListener("change", function () {
    if (!dateInput.value || dateInput.value < dateInput.min || dateInput.value > dateInput.max) return;
    answers.date = dateInput.value;
    next();
  });

  function usePostcode() {
    var pc = Near && Near.normalise(postcodeInput.value);
    if (!pc) {
      postcodeStatus.textContent = "Enter a UK postcode, e.g. SW11 1JA or SW11.";
      postcodeStatus.classList.add("is-error");
      return;
    }
    postcodeStatus.textContent = "";
    answers.postcode = pc.text;
    answers.where = "";
    next();
  }
  postcodeGo.addEventListener("click", usePostcode);
  postcodeInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter") { event.preventDefault(); usePostcode(); }
  });

  back.addEventListener("click", function () { if (current > 0) show(current - 1, true); });
  closeBtn.addEventListener("click", function () {
    remember();
    setOpen(false);
    opener.focus();
  });
  opener.addEventListener("click", function () {
    show(0, false);
    setOpen(true);
    var q = steps[0].querySelector(".guided-q");
    if (q) q.focus();
  });

  show(0, false);
  // First visit, and not arriving with a search: open the questions.
  setOpen(!seen() && !window.location.search);
})();
