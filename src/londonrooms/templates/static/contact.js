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

  function say(text, isError) {
    status.textContent = text;
    status.classList.toggle("is-error", !!isError);
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (!message.value.trim()) {
      say("Please write a message.", true);
      message.focus();
      return;
    }
    subject.value = "WeddingRoomFinder: " + topic.options[topic.selectedIndex].text;
    button.disabled = true;
    say("Sending…");
    fetch(form.action, { method: "POST", body: new FormData(form), headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("status " + response.status);
        form.reset();
        say("Thank you: your message has been sent.");
      })
      .catch(function () {
        say("Sorry, your message could not be sent. Please try again in a few minutes.", true);
      })
      .then(function () {
        button.disabled = false;
      });
  });
})();
