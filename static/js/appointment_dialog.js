/* New Appointment popup dialog, modelled on the registration wizard.
   Openers ([data-appointment-open]) load the booking form fragment into a
   <dialog>; submits are AJAX so validation errors stay inside the popup,
   while a successful booking follows the redirect to the payment screen. */
(function () {
  var dialog = document.getElementById("appointmentDialog");
  if (!dialog) return;
  var body = dialog.querySelector("[data-appointment-dialog-body]");
  if (!body) return;

  function initWidgets() {
    var form = body.querySelector(".rd-appointment-form");
    if (!form) return;
    if (window.initAppointmentForm) window.initAppointmentForm(form);
    if (window.initPatientPicker) window.initPatientPicker(form);
    var first =
      form.querySelector(".ab-patient-search-input:not([hidden])") ||
      form.querySelector('select[name="patient"]') ||
      form.querySelector("input, select, textarea");
    if (first) first.focus();
  }

  function dialogUrl(url) {
    var parsed = new URL(url, window.location.href);
    parsed.searchParams.set("dialog", "1");
    return parsed.toString();
  }

  async function openDialog(url) {
    body.innerHTML = '<p class="ab-dialog-loading">Loading booking form…</p>';
    if (!dialog.open) dialog.showModal();
    try {
      var response = await fetch(dialogUrl(url), {
        headers: { Accept: "text/html", "X-Requested-With": "XMLHttpRequest" },
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("load failed");
      var html = await response.text();
      if (html.indexOf("<!DOCTYPE") !== -1) {
        /* Server sent a full page (dialog mode unavailable): just go there. */
        window.location.href = url;
        return;
      }
      body.innerHTML = html;
      initWidgets();
    } catch (error) {
      body.innerHTML =
        '<div class="ab-dialog-error">Could not load the booking form. ' +
        '<a href="' + url.replace(/"/g, "&quot;") + '">Open the full-page form</a>.</div>';
    }
  }

  document.addEventListener("click", function (event) {
    var opener = event.target.closest("[data-appointment-open]");
    if (opener) {
      event.preventDefault();
      openDialog(opener.href);
      return;
    }
    var closer = event.target.closest("[data-appointment-close]");
    if (closer && dialog.contains(event.target)) {
      if (closer.tagName === "A") event.preventDefault();
      if (dialog.open) dialog.close();
    }
  });

  dialog.addEventListener("click", function (event) {
    if (event.target === dialog) dialog.close();
  });

  body.addEventListener("submit", async function (event) {
    var form = event.target.closest(".rd-appointment-form");
    if (!form) return;
    event.preventDefault();
    var button = form.querySelector('button[type="submit"]');
    if (button) button.disabled = true;
    try {
      var response = await fetch(form.action || window.location.href, {
        method: "POST",
        body: new FormData(form),
        headers: { "X-Requested-With": "XMLHttpRequest" },
        credentials: "same-origin",
      });
      if (response.redirected) {
        window.location.href = response.url;
        return;
      }
      var html = await response.text();
      if (html.indexOf("<!DOCTYPE") !== -1) {
        window.location.href = response.url || form.action;
        return;
      }
      body.innerHTML = html;
      initWidgets();
    } catch (error) {
      if (button) button.disabled = false;
      var note = document.createElement("div");
      note.className = "ab-dialog-error";
      note.textContent = "Could not save the appointment. Check your connection and try again.";
      form.prepend(note);
    }
  });
})();
