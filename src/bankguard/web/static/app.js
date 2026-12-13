// Progressive enhancement only: every page works without this file.
"use strict";
document.addEventListener("submit", function (event) {
  var form = event.target;
  var message = form.getAttribute("data-busy");
  if (!message) return;
  var button = form.querySelector("button[type=submit]");
  var status = form.querySelector(".busy");
  if (status) status.textContent = message;
  if (button) { setTimeout(function () { button.disabled = true; }, 0); }
});
