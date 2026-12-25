// "Write a review" on a room page: checks the form and sends it to the form
// service without leaving the page. Without JavaScript it still posts normally.
(function () {
  "use strict";
  var form = document.getElementById("review-form");
  if (!form) return;
  var month = document.getElementById("review-month");
  var year = document.getElementById("review-year");
  var text = document.getElementById("review-text");
  var status = document.getElementById("review-status");
  var button = form.querySelector("button[type=submit]");

  function say(words, isError) {
    status.textContent = words;
    status.classList.toggle("is-error", !!isError);
  }

  // The browser shows these beside the field, like its own messages.
  function check() {
    var now = new Date();
    var later = year.value && month.value &&
      Number(year.value) * 12 + Number(month.value) > now.getFullYear() * 12 + now.getMonth() + 1;
    month.setCustomValidity(later ? "This month has not happened yet." : "");
    var words = text.value.trim();
    text.setCustomValidity(
      words && words.length < 20 ? "Please write a little more: at least 20 characters."
        : /https?:|www\.|\S@\S+\.\S/i.test(words) ? "Please remove links and email addresses."
          : "");
  }
  form.addEventListener("input", check);
  form.addEventListener("change", check);

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (button.getAttribute("aria-disabled") === "true") return; // already sending
    button.setAttribute("aria-disabled", "true"); // stays focusable, unlike disabled
    say("Sending…");
    fetch(form.action, { method: "POST", body: new FormData(form), headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("status " + response.status);
        return response.json().catch(function () { return {}; });
      })
      .then(function (reply) {
        // The service can answer 200 and still say it refused the message.
        if (reply && reply.success === false) throw new Error("refused");
        form.reset();
        say("Thank you. We read every review before it appears, so yours will not show straight away.");
      })
      .catch(function () {
        say("Sorry, your review could not be sent. Please try again in a few minutes.", true);
      })
      .then(function () {
        button.removeAttribute("aria-disabled");
      });
  });
})();
