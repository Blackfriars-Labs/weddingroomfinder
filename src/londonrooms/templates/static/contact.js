// Contact form: fills in the topic and page from the link that opened it, checks
// the message, and sends it to the form service without leaving the page.
// Without JavaScript the form still posts normally.
(function () {
  "use strict";
  var form = document.getElementById("contact-form");
  if (!form) return;
  var topic = document.getElementById("contact-topic");
  var page = document.getElementById("contact-page");
  var message = document.getElementById("contact-message");
  var subject = form.querySelector("[data-contact-subject]");
  var status = document.getElementById("contact-status");
  var button = form.querySelector("button[type=submit]");

  var params = new URLSearchParams(window.location.search);
  if (params.get("topic") && topic.querySelector('option[value="' + CSS.escape(params.get("topic")) + '"]')) {
    topic.value = params.get("topic");
  }
  if (params.get("page")) page.value = params.get("page").slice(0, 300);

  var error = document.getElementById("contact-message-error");
  function messageError(show) {
    error.hidden = !show;
    message.setAttribute("aria-invalid", show ? "true" : "false");
  }
  var left = document.getElementById("contact-message-left");
  message.addEventListener("input", function () {
    if (message.value.trim()) messageError(false);
    var room = message.maxLength - message.value.length;
    left.textContent = room <= 300 ? room + " characters left." : "";
  });

  function say(text, isError) {
    status.textContent = text;
    status.classList.toggle("is-error", !!isError);
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (!message.value.trim()) {
      say("");
      messageError(true);
      message.focus();
      return;
    }
    if (button.getAttribute("aria-disabled") === "true") return; // already sending
    subject.value = "WeddingRoomFinder: " + topic.options[topic.selectedIndex].text;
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
        left.textContent = "";
        say("Thank you: your message has been sent.");
      })
      .catch(function () {
        say("Sorry, your message could not be sent. Please try again in a few minutes.", true);
      })
      .then(function () {
        button.removeAttribute("aria-disabled");
      });
  });
})();
