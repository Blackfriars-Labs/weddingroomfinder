/*
 * Room page: "Estimate your total". Adds up only what the council publishes:
 * the ceremony fee for the date (the council's own choices when there are
 * several), a certificate charge the council states separately, and two
 * notice fees (one each) at the amount the couple enters or picks. Anything
 * without a published price is left out and named, never estimated.
 */
(function () {
  "use strict";

  var Dates = window.LondonRoomsDates;
  // The search carries back to "All rooms".
  Array.prototype.forEach.call(document.querySelectorAll("a[data-keeps-search]"), function (a) {
    a.setAttribute("href", a.getAttribute("href").split("?")[0] + window.location.search);
  });
  var section = document.getElementById("estimate");
  if (!section || !Dates) return;

  var options;
  try { options = JSON.parse(section.getAttribute("data-options") || "[]"); } catch (e) { return; }
  if (!options.length) return;
  section.hidden = false;

  var dateInput = document.getElementById("est-date");
  var choicesBox = document.getElementById("est-choices");
  var choiceList = document.getElementById("est-choice-list");
  var noticeInput = document.getElementById("est-notice");
  var linesBox = document.getElementById("est-lines");
  var totalBox = document.getElementById("est-total");
  var missingBox = document.getElementById("est-missing");
  var chosenIndex = 0;
  var lastChoicesKey = "";

  function line(label, amount, note) {
    var wrap = document.createElement("div");
    var dt = document.createElement("dt");
    dt.textContent = label;
    if (note) {
      var small = document.createElement("span");
      small.className = "estimate-note";
      small.textContent = note;
      dt.appendChild(small);
    }
    var dd = document.createElement("dd");
    dd.textContent = Dates.formatPounds(amount);
    wrap.appendChild(dt);
    wrap.appendChild(dd);
    linesBox.appendChild(wrap);
  }

  function missing(text) {
    var li = document.createElement("li");
    li.textContent = text;
    missingBox.appendChild(li);
  }

  function renderChoices(choices) {
    var key = JSON.stringify(choices);
    if (key === lastChoicesKey) return;
    lastChoicesKey = key;
    chosenIndex = 0;
    choiceList.textContent = "";
    choicesBox.hidden = choices.length < 2;
    choices.forEach(function (choice, i) {
      var label = document.createElement("label");
      label.className = "estimate-choice";
      var radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "est-choice";
      radio.checked = i === 0;
      radio.addEventListener("change", function () { chosenIndex = i; update(); });
      label.appendChild(radio);
      label.appendChild(document.createTextNode(
        " " + Dates.formatPounds(choice.amount) + (choice.variant ? " \u2013 " + choice.variant : "")
      ));
      choiceList.appendChild(label);
    });
  }

  function update() {
    linesBox.textContent = "";
    missingBox.textContent = "";
    totalBox.textContent = "";
    var total = 0;
    var parts = 0;
    var date = dateInput.value ? Dates.parseDateInputValue(dateInput.value) : null;

    if (!date) {
      renderChoices([]);
      missing("Add your ceremony date to include the ceremony fee for that day.");
    } else {
      var on = Dates.feeOn(options, date);
      if (on.status === "ok") {
        renderChoices(on.choices);
        var choice = on.choices[chosenIndex] || on.choices[0];
        line("Ceremony", choice.amount, choice.variant || Dates.niceDate(dateInput.value));
        total += choice.amount;
        parts++;
        if (choice.certificate !== null && choice.certificate !== undefined) {
          line("Certificate on the day", choice.certificate, "as the council lists it with this fee");
          total += choice.certificate;
          parts++;
        }
        if (choice.excludesHire) missing("Venue hire: not in this price. Ask the venue.");
      } else if (on.status === "unpublished") {
        renderChoices([]);
        missing("The fee for " + Dates.niceDate(dateInput.value) + " is not published yet (last published: " +
          Dates.formatPounds(on.latest) + "). Check with the council.");
      } else {
        renderChoices([]);
        missing("The council publishes no fee for this room on that day of the week.");
      }
    }

    var notice = noticeInput.value === "" ? null : Number(noticeInput.value);
    if (notice !== null && !isNaN(notice) && notice >= 0) {
      line("Giving notice", notice * 2, "2 \u00d7 " + Dates.formatPounds(notice) + ", one each");
      total += notice * 2;
      parts++;
    } else {
      missing("Notice fees: enter your council's fee per person above.");
    }

    if (parts) {
      totalBox.innerHTML = "";
      totalBox.appendChild(document.createTextNode("Estimated total "));
      var strong = document.createElement("strong");
      strong.textContent = Dates.formatPounds(total);
      totalBox.appendChild(strong);
    }
  }

  Array.prototype.forEach.call(section.querySelectorAll(".estimate-pick"), function (button) {
    button.addEventListener("click", function () {
      noticeInput.value = button.getAttribute("data-amount");
      update();
    });
  });
  dateInput.addEventListener("input", update);
  dateInput.addEventListener("change", update);
  noticeInput.addEventListener("input", update);

  // The search carries over (?date=...), and back to "All rooms".
  var saved = Dates.readSearch();
  if (saved.date) dateInput.value = saved.date;
  update();
})();
