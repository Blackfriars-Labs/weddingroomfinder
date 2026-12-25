// Council photos are shown straight from council websites. Some councils
// block that (for example behind a bot challenge), so a photo that fails to
// load is replaced by the site's illustrated placeholder (or removed when
// the page names none) rather than shown as a broken image. Loaded in <head>, so
// it also catches photos that fail before the page has finished loading.
(function () {
  "use strict";

  function hide(img) {
    if (img.getAttribute("data-council-photo") === null || img.__hidden) return;
    img.__hidden = true;
    // Swap in the site's illustrated placeholder when the page names one.
    var placeholder = img.getAttribute("data-placeholder");
    if (placeholder) {
      img.removeAttribute("data-council-photo");
      img.classList.add("is-placeholder");
      img.src = placeholder;
      var frame = img.closest(".room-photo-frame");
      if (frame) {
        frame.classList.add("is-placeholder");
        img.alt = "Illustration of a ceremony room";
        var caption = frame.querySelector("figcaption");
        if (caption) caption.textContent = "Illustration: the photo of this room could not be loaded";
      }
      return;
    }
    var tableLink = img.closest(".picture-cell");
    var roomFrame = img.closest(".room-photo-frame");
    var card = img.closest(".room-card");
    if (roomFrame) {
      var layout = roomFrame.closest(".room-layout");
      roomFrame.remove();
      if (layout) layout.classList.add("no-photo");
    } else if (tableLink) {
      tableLink.textContent = ""; // leave the cell empty: nothing to show
    } else if (card) {
      // Same plain placeholder as a room whose council publishes no photo.
      var mark = document.createElement("span");
      mark.className = "room-card-placeholder";
      mark.setAttribute("aria-hidden", "true");
      img.replaceWith(mark);
    } else {
      img.remove();
    }
  }

  // Image errors do not bubble, but a capturing listener still sees them.
  document.addEventListener(
    "error",
    function (event) {
      if (event.target && event.target.tagName === "IMG") hide(event.target);
    },
    true
  );

  // Photos that had already failed before this listener ran.
  document.addEventListener("DOMContentLoaded", function () {
    var imgs = document.querySelectorAll("img[data-council-photo]");
    for (var i = 0; i < imgs.length; i++) {
      if (imgs[i].complete && imgs[i].naturalWidth === 0 && imgs[i].getAttribute("src")) hide(imgs[i]);
    }
  });
})();
