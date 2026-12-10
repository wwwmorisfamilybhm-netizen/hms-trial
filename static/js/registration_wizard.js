/* Registration wizard — compact MindBloom counter flow.
 *
 * The popup uses server-rendered step HTML and fetch() for transitions, so all
 * Django validation, billing and error rendering stays authoritative.
 */
(function () {
  "use strict";

  var wizard = document.getElementById("registrationWizard");
  var standalone = document.querySelector("[data-standalone-registration]");
  var root = wizard || standalone;
  if (!root) return;

  var cameraDialog = document.getElementById("rwCameraDialog");
  var wizardMode = Boolean(wizard);
  var state = {
    step: (wizard && wizard.querySelector(".rw-shell")?.dataset.step) || "register",
    loading: false,
    saved: false,
    cameraStream: null,
    capturedDataUrl: null,
    duplicateTimer: null
  };

  function stepBody() {
    return wizard ? document.getElementById("rwStepBody") : root;
  }

  function currentForm() {
    var body = stepBody();
    return body ? body.querySelector(".rw-step-form") : null;
  }

  function currentStepName() {
    var step = stepBody() && stepBody().querySelector(".rw-step");
    return step ? step.dataset.stepName : state.step;
  }

  function field(form, name) {
    return form ? form.querySelector('[name="' + name + '"]') : null;
  }

  function setText(selector, text) {
    var el = stepBody() && stepBody().querySelector(selector);
    if (el) el.textContent = text;
  }

  function money(value) {
    var number = Number(value || 0);
    if (!isFinite(number)) number = 0;
    return number.toFixed(2);
  }

  function prettyTime(value) {
    if (!value) return "—";
    var parts = String(value).split(":");
    var hour = Number(parts[0]);
    var minute = Number(parts[1] || 0);
    if (!isFinite(hour)) return value;
    var suffix = hour >= 12 ? "PM" : "AM";
    var display = hour % 12 || 12;
    return display + ":" + String(minute).padStart(2, "0") + " " + suffix;
  }

  function pad(value) {
    return value < 10 ? "0" + value : String(value);
  }

  function isoDate(date) {
    return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate());
  }

  /* ── Fetch helpers ───────────────────────────────────────────────────── */
  function wizardHeaders() {
    return {
      "X-Requested-With": "XMLHttpRequest",
      "X-Registration-Wizard": "1"
    };
  }

  async function postForm(form) {
    var data = new FormData(form);
    if (!data.has("wizard")) data.append("wizard", "1");
    var response = await fetch(form.action, {
      method: "POST",
      body: data,
      headers: wizardHeaders(),
      credentials: "same-origin"
    });
    var payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }
    if (!response.ok && !(payload && payload.html)) {
      throw new Error((payload && payload.error) || "The server could not save this step. Please try again.");
    }
    if (!payload) throw new Error("The server returned an unexpected response.");
    return payload;
  }

  async function getJSON(url) {
    var response = await fetch(url, {
      method: "GET",
      headers: wizardHeaders(),
      credentials: "same-origin"
    });
    var payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }
    if (!response.ok || !payload) {
      throw new Error((payload && payload.error) || "Could not load this step.");
    }
    return payload;
  }

  /* ── Step rendering ──────────────────────────────────────────────────── */
  function updateStepper(step) {
    if (!wizard) return;
    var order = ["register", "appointment", "payment"];
    var current = step === "success" ? 3 : order.indexOf(step);
    wizard.querySelectorAll(".rw-stepper li").forEach(function (item) {
      var index = order.indexOf(item.dataset.stepLabel);
      item.classList.toggle("is-current", step !== "success" && index === current);
      item.classList.toggle("is-done", step === "success" || index < current);
    });
  }

  function renderStep(payload) {
    var body = stepBody();
    if (!body || !payload.html) return;
    closeCamera();
    body.innerHTML = payload.html;
    state.step = payload.step || "register";
    if (wizard) {
      wizard.querySelector(".rw-shell").dataset.step = state.step;
      updateStepper(state.step);
      body.scrollTop = 0;
    }
    initStep(state.step);
    focusStep(state.step);
  }

  function focusStep(step) {
    setTimeout(function () {
      var body = stepBody();
      if (!body) return;
      if (step === "success") {
        var print = body.querySelector('a[target="_blank"]');
        if (print) print.focus();
        return;
      }
      var target = body.querySelector(".rw-step-head h2") || body;
      var first = body.querySelector(
        'input:not([type="hidden"]):not([disabled]), select, textarea, button.rw-btn'
      );
      if (first && typeof first.focus === "function") first.focus({ preventScroll: true });
      else if (target && typeof target.focus === "function") {
        target.setAttribute("tabindex", "-1");
        target.focus({ preventScroll: true });
      }
    }, 60);
  }

  function focusFirstError() {
    var body = stepBody();
    if (!body) return;
    var error = body.querySelector(".rw-error");
    if (!error) return;
    var wrapper = error.closest(".rw-field") || error.closest(".rw-card");
    var input = wrapper && wrapper.querySelector("input, select, textarea");
    if (input) input.focus({ preventScroll: false });
    if (error.scrollIntoView) error.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  function showFormError(form, message) {
    if (!form) return;
    var existing = form.querySelector("[data-rw-network-error]");
    if (existing) existing.remove();
    var alert = document.createElement("div");
    alert.className = "rw-alert rw-alert-error";
    alert.setAttribute("role", "alert");
    alert.dataset.rwNetworkError = "1";
    alert.textContent = message;
    form.insertBefore(alert, form.firstChild);
  }

  function setBusy(form, busy) {
    if (!form) return;
    var button = form.querySelector("[data-rw-submit]");
    if (!button) return;
    if (busy) {
      button.dataset.rwOriginal = button.innerHTML;
      button.dataset.rwWasDisabled = button.disabled ? "1" : "";
      button.disabled = true;
      button.textContent = "Saving…";
    } else if (button.dataset.rwOriginal) {
      button.innerHTML = button.dataset.rwOriginal;
      button.disabled = Boolean(button.dataset.rwWasDisabled);
      delete button.dataset.rwOriginal;
      delete button.dataset.rwWasDisabled;
    }
  }

  function formHasValues() {
    var form = currentForm();
    if (!form) return false;
    var inputs = form.querySelectorAll("input, select, textarea");
    for (var index = 0; index < inputs.length; index += 1) {
      var input = inputs[index];
      if (input.type === "hidden" || input.type === "submit" || input.name === "csrfmiddlewaretoken") continue;
      if (input.type === "checkbox" || input.type === "radio") {
        if (input.checked) return true;
      } else if (String(input.value || "").trim()) {
        return true;
      }
    }
    return false;
  }

  /* ── Open / close ────────────────────────────────────────────────────── */
  function openWizard() {
    if (!wizard || wizard.open) return;
    state.loading = false;
    if (state.step !== "register" || state.saved) {
      state.saved = false;
      refreshStart();
    }
    wizard.showModal();
    updateStepper(state.step);
    if (state.step === "register") initRegisterStep();
    focusStep(state.step);
  }

  function refreshDesk() {
    // A browser reload signs the desk user out (refresh-logout.js), so use a
    // fresh navigation URL instead. The extra query parameter is ignored by
    // the views and guarantees this is not treated as a reload.
    var url = new URL(window.location.href);
    url.searchParams.set("rw_done", String(Date.now()));
    url.hash = "";
    window.location.assign(url.toString());
  }

  function shouldConfirmClose() {
    if (state.step === "success") return false;
    if (state.step !== "register") return true;
    return formHasValues();
  }

  function closeWizard(force) {
    if (!wizard) return;
    closeCamera();
    if (!force && shouldConfirmClose()) {
      var message = state.step === "register"
        ? "Discard the details entered so far?"
        : "The patient is already registered, but the appointment/payment step is not finished. Close anyway?";
      if (!window.confirm(message)) return;
    }
    wizard.close();
    if (state.saved || state.step !== "register") {
      refreshDesk();
    } else {
      // Discard the abandoned draft and fetch a fresh UHID for the next open.
      setTimeout(refreshStart, 0);
    }
  }

  async function refreshStart() {
    if (!wizard) return;
    try {
      var payload = await getJSON(wizard.dataset.startUrl);
      renderStep(payload);
    } catch (error) {
      // Keep the pre-rendered form if refreshing fails.
    }
  }

  /* ── Registration step ───────────────────────────────────────────────── */
  function initRegisterStep() {
    var form = currentForm();
    if (!form) return;
    var dob = field(form, "date_of_birth");
    if (dob && dob.value) syncAgeFromDob(form);
    applyCategoryFee(form);
    updateTotals(form);
    updateSummary(form);
    updatePhotoStatus(form);
    var phone = field(form, "phone");
    var aadhar = field(form, "aadhar_no");
    if ((phone && phone.value.trim()) || (aadhar && aadhar.value.trim())) {
      scheduleDuplicateCheck(form, 0);
    }
  }

  function syncAgeFromDob(form) {
    var dob = field(form, "date_of_birth");
    var fields = [
      field(form, "age_years"),
      field(form, "age_months"),
      field(form, "age_days")
    ];
    if (!dob || !fields[0]) return;
    if (!dob.value) {
      fields.forEach(function (item) { item.readOnly = false; });
      return;
    }
    var birth = new Date(dob.value + "T00:00:00");
    var today = new Date();
    var years = today.getFullYear() - birth.getFullYear();
    var months = today.getMonth() - birth.getMonth();
    var days = today.getDate() - birth.getDate();
    if (days < 0) {
      months -= 1;
      var previousMonth = new Date(today.getFullYear(), today.getMonth(), 0);
      days += previousMonth.getDate();
    }
    if (months < 0) {
      years -= 1;
      months += 12;
    }
    [years, months, days].forEach(function (value, index) {
      fields[index].value = value;
      fields[index].readOnly = true;
    });
  }

  function syncDobFromAge(form) {
    var dob = field(form, "date_of_birth");
    var ages = [
      field(form, "age_years"),
      field(form, "age_months"),
      field(form, "age_days")
    ];
    if (!dob || !ages[0]) return;
    if (dob.value || ages.some(function (item) { return !item || item.value === ""; })) return;
    var years = Number(ages[0].value || 0);
    var months = Number(ages[1].value || 0);
    var days = Number(ages[2].value || 0);
    var today = new Date();
    var monthIndex = today.getFullYear() * 12 + today.getMonth() - years * 12 - months;
    var year = Math.floor(monthIndex / 12);
    var month = monthIndex % 12;
    var birth = new Date(year, month, Math.min(today.getDate(), new Date(year, month + 1, 0).getDate()));
    birth.setDate(birth.getDate() - days);
    dob.value = isoDate(birth);
  }

  function categoryFeeData() {
    var feesEl = document.getElementById("rw-category-fees");
    var defaultEl = document.getElementById("rw-default-fee");
    var fees = {};
    var fallback = null;
    try { fees = JSON.parse(feesEl ? feesEl.textContent : "{}") || {}; } catch (error) { fees = {}; }
    try { fallback = JSON.parse(defaultEl ? defaultEl.textContent : "null"); } catch (error) { fallback = null; }
    return { fees: fees, fallback: fallback };
  }

  function applyCategoryFee(form) {
    var category = field(form, "patient_category");
    var regFee = field(form, "reg_fee");
    if (!category || !regFee) return;
    var data = categoryFeeData();
    var categoryValue = Object.prototype.hasOwnProperty.call(data.fees, category.value)
      ? data.fees[category.value]
      : null;
    var value = categoryValue === null || categoryValue === undefined
      ? data.fallback
      : categoryValue;
    regFee.value = value === null || value === undefined ? "" : Number(value).toFixed(2);
    updateTotals(form);
  }

  function updateTotals(form) {
    var reg = Number((field(form, "reg_fee") || {}).value || 0);
    var con = Number((field(form, "con_fee") || {}).value || 0);
    var discount = Number((field(form, "discount") || {}).value || 0);
    var total = Math.max(reg + con - discount, 0);
    stepBody().querySelectorAll("[data-rw-total]").forEach(function (el) {
      el.textContent = money(total);
    });
  }

  function updateSummary(form) {
    if (!form) return;
    var first = field(form, "first_name");
    var second = field(form, "second_name");
    var last = field(form, "last_name");
    var category = field(form, "patient_category");
    var name = [first, second, last]
      .filter(Boolean)
      .map(function (input) { return input.value.trim(); })
      .filter(Boolean)
      .join(" ");
    setText('[data-rw-summary="name"]', name || "—");
    setText('[data-rw-summary="phone"]', (field(form, "phone") || {}).value || "—");
    setText('[data-rw-summary="category"]', category && category.selectedIndex >= 0
      ? category.options[category.selectedIndex].textContent.trim()
      : "—");
  }

  /* ── Photo + camera ──────────────────────────────────────────────────── */
  function updatePhotoStatus(form) {
    if (!form) return;
    var preview = form.querySelector("#rwPhotoPreview");
    var placeholder = form.querySelector("#rwPhotoPlaceholder");
    var status = form.querySelector("#rwPhotoStatus");
    var clear = form.querySelector("#rwPhotoClear");
    var value = preview ? (preview.getAttribute("src") || "") : "";
    var hasPhoto = Boolean(value) && value !== "data:,";
    if (preview) preview.style.display = hasPhoto ? "block" : "none";
    if (placeholder) placeholder.style.display = hasPhoto ? "none" : "grid";
    if (status) status.hidden = !hasPhoto;
    if (clear) clear.hidden = !hasPhoto;
  }

  function applyPhotoPreview(form, source, label) {
    if (!form) return;
    var preview = form.querySelector("#rwPhotoPreview");
    var placeholder = form.querySelector("#rwPhotoPlaceholder");
    var status = form.querySelector("#rwPhotoStatus");
    var clear = form.querySelector("#rwPhotoClear");
    if (preview) {
      preview.src = source;
      preview.style.display = "block";
    }
    if (placeholder) placeholder.style.display = "none";
    if (status) {
      status.hidden = false;
      status.textContent = label || "✓ Photo ready";
    }
    if (clear) clear.hidden = false;
  }

  function handlePhotoFile(input) {
    var form = input.closest(".rw-step-form");
    if (!form || !input.files || !input.files[0]) return;
    var file = input.files[0];
    var photoData = form.querySelector('[name="photo_data"]');
    if (photoData) photoData.value = "";
    var reader = new FileReader();
    reader.onload = function (event) {
      var name = file.name.length > 18 ? file.name.slice(0, 15) + "..." : file.name;
      applyPhotoPreview(form, event.target.result, "✓ File attached · " + name);
    };
    reader.readAsDataURL(file);
  }

  function clearPhoto(form) {
    if (!form) return;
    var preview = form.querySelector("#rwPhotoPreview");
    var placeholder = form.querySelector("#rwPhotoPlaceholder");
    var status = form.querySelector("#rwPhotoStatus");
    var clear = form.querySelector("#rwPhotoClear");
    var photoData = form.querySelector('[name="photo_data"]');
    var file = form.querySelector('input[name="photo"]');
    if (preview) {
      preview.removeAttribute("src");
      preview.style.display = "none";
    }
    if (placeholder) placeholder.style.display = "grid";
    if (status) status.hidden = true;
    if (clear) clear.hidden = true;
    if (photoData) photoData.value = "";
    if (file) file.value = "";
  }

  function resetCameraUI() {
    if (!cameraDialog) return;
    var video = cameraDialog.querySelector("#rwCameraVideo");
    var canvas = cameraDialog.querySelector("#rwCameraCanvas");
    var guide = cameraDialog.querySelector("[data-rw-camera-guide]");
    var error = cameraDialog.querySelector("[data-rw-camera-error]");
    var live = cameraDialog.querySelector("[data-rw-camera-live]");
    var captured = cameraDialog.querySelector("[data-rw-camera-captured]");
    if (video) { video.style.display = "block"; video.srcObject = null; }
    if (canvas) canvas.style.display = "none";
    if (guide) guide.style.display = "block";
    if (error) error.hidden = true;
    if (live) live.hidden = false;
    if (captured) captured.hidden = true;
    state.capturedDataUrl = null;
  }

  async function openCamera() {
    if (!cameraDialog) return;
    resetCameraUI();
    cameraDialog.showModal();
    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw new Error("Camera is not available in this browser.");
      }
      state.cameraStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" }
      });
      var video = cameraDialog.querySelector("#rwCameraVideo");
      if (video) video.srcObject = state.cameraStream;
    } catch (error) {
      var errorBox = cameraDialog.querySelector("[data-rw-camera-error]");
      var live = cameraDialog.querySelector("[data-rw-camera-live]");
      if (errorBox) errorBox.hidden = false;
      if (live) live.hidden = true;
    }
  }

  function closeCamera() {
    if (state.cameraStream) {
      state.cameraStream.getTracks().forEach(function (track) { track.stop(); });
      state.cameraStream = null;
    }
    if (cameraDialog && cameraDialog.open) cameraDialog.close();
  }

  function captureCamera() {
    if (!cameraDialog) return;
    var video = cameraDialog.querySelector("#rwCameraVideo");
    var canvas = cameraDialog.querySelector("#rwCameraCanvas");
    if (!video || !canvas) return;
    canvas.width = video.videoWidth || 640;
    canvas.height = video.videoHeight || 480;
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    state.capturedDataUrl = canvas.toDataURL("image/jpeg", 0.88);
    video.style.display = "none";
    canvas.style.display = "block";
    cameraDialog.querySelector("[data-rw-camera-guide]").style.display = "none";
    cameraDialog.querySelector("[data-rw-camera-live]").hidden = true;
    cameraDialog.querySelector("[data-rw-camera-captured]").hidden = false;
  }

  function retakeCamera() {
    if (!cameraDialog) return;
    var video = cameraDialog.querySelector("#rwCameraVideo");
    var canvas = cameraDialog.querySelector("#rwCameraCanvas");
    if (video) video.style.display = "block";
    if (canvas) canvas.style.display = "none";
    cameraDialog.querySelector("[data-rw-camera-guide]").style.display = "block";
    cameraDialog.querySelector("[data-rw-camera-live]").hidden = false;
    cameraDialog.querySelector("[data-rw-camera-captured]").hidden = true;
    state.capturedDataUrl = null;
  }

  function useCameraPhoto() {
    var form = currentForm();
    if (!form || !state.capturedDataUrl) {
      closeCamera();
      return;
    }
    applyPhotoPreview(form, state.capturedDataUrl, "✓ Camera photo captured");
    var photoData = form.querySelector('[name="photo_data"]');
    if (photoData) photoData.value = state.capturedDataUrl;
    var file = form.querySelector('input[name="photo"]');
    if (file) file.value = "";
    closeCamera();
  }

  /* ── Duplicate warning ───────────────────────────────────────────────── */
  function escapeHtml(value) {
    return String(value || "").replace(/[&<>"']/g, function (character) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[character];
    });
  }

  function renderDuplicateMatches(form, matches) {
    var banner = form.querySelector("#rwDuplicateWarning");
    var text = form.querySelector("#rwDuplicateText");
    var list = form.querySelector("#rwDuplicateMatches");
    if (!banner || !text || !list) return;
    list.innerHTML = "";
    if (!matches || !matches.length) {
      banner.hidden = true;
      return;
    }
    text.textContent = matches.length === 1
      ? "Check this patient before creating a duplicate record."
      : matches.length + " existing patients share these details.";
    var detailTemplate = form.dataset.patientDetailTemplate || "";
    var revisitTemplate = form.dataset.revisitTemplate || "";
    matches.forEach(function (match) {
      var row = document.createElement("div");
      row.className = "rw-duplicate-match";
      var label = document.createElement("span");
      label.textContent = match.full_name + " · UHID #" + (match.uhid || match.pk)
        + (match.phone ? " · " + match.phone : "");
      var revisit = document.createElement("button");
      revisit.type = "button";
      revisit.textContent = "Start revisit";
      revisit.dataset.rwRevisit = revisitTemplate.replace("/0/", "/" + match.pk + "/");
      var open = document.createElement("a");
      open.href = detailTemplate.replace("/0/", "/" + match.pk + "/");
      open.target = "_blank";
      open.rel = "noopener";
      open.textContent = "Open record";
      row.append(label, revisit, open);
      list.appendChild(row);
    });
    banner.hidden = false;
  }

  async function checkDuplicate(form) {
    if (!form) return;
    var phone = field(form, "phone");
    var aadhar = field(form, "aadhar_no");
    var phoneValue = phone ? phone.value.trim() : "";
    var aadharValue = aadhar ? aadhar.value.trim() : "";
    if (phoneValue.replace(/\D/g, "").length < 6 && aadharValue.length < 4) {
      renderDuplicateMatches(form, []);
      return;
    }
    var url = form.dataset.duplicateUrl;
    if (!url) return;
    try {
      var params = new URLSearchParams({ phone: phoneValue, aadhar_no: aadharValue });
      var response = await fetch(url + "?" + params.toString(), {
        headers: { "X-Requested-With": "XMLHttpRequest" },
        credentials: "same-origin"
      });
      if (!response.ok) return;
      var payload = await response.json();
      renderDuplicateMatches(form, payload.matches || []);
    } catch (error) {
      // A failed duplicate lookup must never block registration.
    }
  }

  function scheduleDuplicateCheck(form, delay) {
    clearTimeout(state.duplicateTimer);
    state.duplicateTimer = setTimeout(function () { checkDuplicate(form); }, delay === undefined ? 400 : delay);
  }

  /* ── Appointment + token board ───────────────────────────────────────── */
  function markDateChips(form) {
    var dateInput = field(form, "date");
    if (!dateInput || !dateInput.value) return;
    var today = new Date();
    today.setHours(0, 0, 0, 0);
    form.querySelectorAll("[data-rw-day-offset]").forEach(function (chip) {
      var target = new Date(today);
      target.setDate(target.getDate() + Number(chip.dataset.rwDayOffset));
      chip.classList.toggle("is-active", isoDate(target) === dateInput.value);
    });
  }

  function shiftDate(form, days) {
    var input = field(form, "date");
    if (!input) return;
    var base = input.value ? new Date(input.value + "T00:00:00") : new Date();
    base.setDate(base.getDate() + days);
    var today = new Date();
    today.setHours(0, 0, 0, 0);
    if (base < today) base = today;
    input.value = isoDate(base);
    markDateChips(form);
    refreshBoard(form);
  }

  function setAppointmentDate(form, offset) {
    var input = field(form, "date");
    if (!input) return;
    var target = new Date();
    target.setHours(0, 0, 0, 0);
    target.setDate(target.getDate() + Number(offset));
    input.value = isoDate(target);
    markDateChips(form);
    refreshBoard(form);
  }

  function updateAppointmentSummary(form) {
    var doctor = field(form, "doctor");
    if (!doctor) return;
  }

  function updateSelectedSlot(form, timeValue, token) {
    if (!form) return;
    var duration = field(form, "duration_minutes");
    var minutes = duration && duration.value ? duration.value : 15;
    var tokenText = token ? "Token #" + token : "Token assigned on save";
    setText("[data-rw-selected-token]", tokenText);
    setText("[data-rw-selected-time]", (timeValue ? prettyTime(timeValue) : "Choose a slot from the board") + " · " + minutes + " min");
    setText("[data-rw-footer-slot]", timeValue ? prettyTime(timeValue) : "—");
  }

  function boardNextToken(form) {
    var board = stepBody().querySelector("[data-rw-token-board] .rw-board");
    var value = board ? board.dataset.nextToken : "";
    return value || "";
  }

  function updateSelectedSlotFromForm(form) {
    var timeInput = field(form, "start_time");
    var value = timeInput ? timeInput.value : "";
    updateSelectedSlot(form, value, boardNextToken(form));
  }

  async function refreshBoard(form) {
    if (!form || !wizard) return;
    var board = stepBody().querySelector("[data-rw-token-board]");
    if (!board) return;
    var doctor = field(form, "doctor");
    var date = field(form, "date");
    var start = field(form, "start_time");
    var params = new URLSearchParams({
      appointment: form.dataset.appointmentId || "",
      doctor: doctor ? doctor.value : "",
      date: date ? date.value : "",
      selected_time: start ? start.value : ""
    });
    board.classList.add("is-loading");
    try {
      var payload = await getJSON(wizard.dataset.slotsUrl + "?" + params.toString());
      board.innerHTML = payload.html;
      var duration = field(form, "duration_minutes");
      if (payload.selected_time) {
        if (start) start.value = payload.selected_time;
        if (duration) duration.value = payload.slot_minutes || duration.value || 15;
        updateSelectedSlot(form, payload.selected_time, payload.next_token || "");
      } else {
        updateSelectedSlot(form, start ? start.value : "", payload.next_token || "");
      }
      var selected = board.querySelector(".rw-slot.is-selected");
      if (selected && selected.scrollIntoView) selected.scrollIntoView({ block: "nearest" });
    } catch (error) {
      board.innerHTML = '<div class="rw-board-empty"><strong>Could not load tokens</strong><span>' + escapeHtml(error.message) + "</span></div>";
    } finally {
      board.classList.remove("is-loading");
    }
  }

  function selectSlot(row) {
    var form = currentForm();
    if (!form || row.dataset.selectable !== "true") return;
    var start = field(form, "start_time");
    var duration = field(form, "duration_minutes");
    if (start) start.value = row.dataset.time || "";
    if (duration) duration.value = row.dataset.duration || "15";
    stepBody().querySelectorAll("[data-rw-slot]").forEach(function (item) {
      item.classList.remove("is-selected");
      item.setAttribute("aria-selected", "false");
    });
    row.classList.add("is-selected");
    row.setAttribute("aria-selected", "true");
    updateSelectedSlot(form, row.dataset.time || "", boardNextToken(form));
  }

  function initAppointmentStep() {
    var form = currentForm();
    if (!form) return;
    markDateChips(form);
    updateSelectedSlotFromForm(form);
    updateAppointmentSummary(form);
    var selected = stepBody().querySelector(".rw-slot.is-selected");
    if (selected && selected.scrollIntoView) selected.scrollIntoView({ block: "nearest" });
  }

  /* ── Payment step ────────────────────────────────────────────────────── */
  var methodDetails = {
    cash: ["Receipt or transaction reference", "Confirm the cash amount received before recording.", "Collect payment"],
    card: ["Card transaction / terminal reference", "Use the terminal reference when available.", "Collect card payment"],
    upi: ["UPI transaction ID", "Use the UPI transaction ID when available.", "Collect UPI payment"],
    credit: ["Approval or account reference", "This records the bill on credit; no cash is collected.", "Record on credit"],
    other: ["Payment reference", "Enter a reference if one was provided.", "Collect payment"]
  };

  function updatePaymentMethod(form) {
    if (!form) return;
    var selected = form.querySelector('input[name="payment_method"]:checked');
    var value = selected ? selected.value : "cash";
    var details = methodDetails[value] || methodDetails.other;
    var reference = form.querySelector("#rwPaymentReference");
    var help = form.querySelector("[data-rw-method-help]");
    var submit = form.querySelector("[data-rw-submit]");
    if (reference) reference.placeholder = details[0];
    if (help) help.textContent = details[1];
    if (submit && !submit.dataset.rwOriginal) {
      submit.innerHTML = details[2] + ' <span aria-hidden="true">→</span>';
    }
    form.querySelectorAll(".rw-method").forEach(function (label) {
      var input = label.querySelector("input");
      label.classList.toggle("is-checked", Boolean(input && input.checked));
    });
  }

  function initPaymentStep() {
    var form = currentForm();
    if (!form) return;
    updatePaymentMethod(form);
  }

  function initStep(step) {
    if (step === "register") initRegisterStep();
    else if (step === "appointment") initAppointmentStep();
    else if (step === "payment") initPaymentStep();
  }

  /* ── Submit ──────────────────────────────────────────────────────────── */
  root.addEventListener("submit", async function (event) {
    if (!wizardMode) return;
    var form = event.target.closest(".rw-step-form");
    if (!form) return;
    if (event.submitter && event.submitter.dataset.rwBypass === "1") return;
    event.preventDefault();
    if (state.loading) return;
    state.loading = true;
    setBusy(form, true);
    try {
      var payload = await postForm(form);
      if (payload.ok && form.dataset.step === "register") state.saved = true;
      renderStep(payload);
      if (!payload.ok) focusFirstError();
    } catch (error) {
      showFormError(form, error.message || "Could not save. Please try again.");
    } finally {
      state.loading = false;
      if (document.contains(form)) setBusy(form, false);
    }
  });

  /* ── Click delegation ────────────────────────────────────────────────── */
  document.addEventListener("click", function (event) {
    var open = event.target.closest("[data-rw-open]");
    if (open) {
      if (wizard) {
        event.preventDefault();
        openWizard();
      }
      return;
    }

    if (!root.contains(event.target) && !(cameraDialog && cameraDialog.contains(event.target))) return;

    var close = event.target.closest("[data-rw-close]");
    if (close) { closeWizard(false); return; }

    var upload = event.target.closest("[data-rw-photo-upload]");
    if (upload) {
      var form = currentForm();
      var file = form && form.querySelector('input[name="photo"]');
      if (file) file.click();
      return;
    }

    var clear = event.target.closest("[data-rw-photo-clear]");
    if (clear) { clearPhoto(currentForm()); return; }

    var cameraOpen = event.target.closest("[data-rw-camera-open]");
    if (cameraOpen) { openCamera(); return; }

    var cameraClose = event.target.closest("[data-rw-camera-close]");
    if (cameraClose) { closeCamera(); return; }

    var capture = event.target.closest("[data-rw-camera-capture]");
    if (capture) { captureCamera(); return; }

    var retake = event.target.closest("[data-rw-camera-retake]");
    if (retake) { retakeCamera(); return; }

    var use = event.target.closest("[data-rw-camera-use]");
    if (use) { useCameraPhoto(); return; }

    var revisit = event.target.closest("[data-rw-revisit]");
    if (revisit) {
      var source = currentForm();
      var token = source && source.querySelector('[name="csrfmiddlewaretoken"]');
      var revisitForm = document.createElement("form");
      revisitForm.method = "POST";
      revisitForm.action = revisit.dataset.rwRevisit;
      var tokenInput = document.createElement("input");
      tokenInput.type = "hidden";
      tokenInput.name = "csrfmiddlewaretoken";
      tokenInput.value = token ? token.value : "";
      revisitForm.appendChild(tokenInput);
      document.body.appendChild(revisitForm);
      revisitForm.submit();
      return;
    }

    var slot = event.target.closest("[data-rw-slot]");
    if (slot) { selectSlot(slot); return; }

    var dayStep = event.target.closest("[data-rw-day-step]");
    if (dayStep) {
      var dayForm = currentForm();
      if (dayForm) shiftDate(dayForm, Number(dayStep.dataset.rwDayStep));
      return;
    }

    var dayOffset = event.target.closest("[data-rw-day-offset]");
    if (dayOffset) {
      var offsetForm = currentForm();
      if (offsetForm) setAppointmentDate(offsetForm, Number(dayOffset.dataset.rwDayOffset));
      return;
    }

    var skip = event.target.closest("[data-rw-skip]");
    if (skip && wizard) {
      event.preventDefault();
      if (state.loading) return;
      state.loading = true;
      skip.setAttribute("aria-busy", "true");
      getJSON(skip.href).then(function (payload) {
        renderStep(payload);
      }).catch(function (error) {
        var form = currentForm();
        showFormError(form, error.message);
      }).finally(function () {
        state.loading = false;
        skip.removeAttribute("aria-busy");
      });
      return;
    }

    var restart = event.target.closest("[data-rw-restart]");
    if (restart) {
      state.saved = true;
      state.step = "register";
      refreshStart();
      updateStepper("register");
      return;
    }

    var done = event.target.closest("[data-rw-done]");
    if (done) {
      closeWizard(true);
      return;
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Enter" && event.key !== " ") return;
    var slot = event.target.closest("[data-rw-slot]");
    if (!slot || !root.contains(slot)) return;
    event.preventDefault();
    selectSlot(slot);
  });

  /* ── Change / input delegation ───────────────────────────────────────── */
  root.addEventListener("change", function (event) {
    var target = event.target;
    var form = target.closest(".rw-step-form");
    if (!form) return;

    if (target.matches('input[type="file"][name="photo"]')) {
      handlePhotoFile(target);
    } else if (target.name === "date_of_birth") {
      syncAgeFromDob(form);
      updateSummary(form);
    } else if (target.name === "patient_category") {
      applyCategoryFee(form);
      updateSummary(form);
    } else if (["reg_fee", "con_fee", "discount"].indexOf(target.name) >= 0) {
      updateTotals(form);
    } else if (target.name === "doctor" || target.name === "date") {
      if (target.name === "date") markDateChips(form);
      refreshBoard(form);
    } else if (target.name === "payment_method") {
      updatePaymentMethod(form);
    } else if (target.name === "gender" || target.name === "marital_status") {
      form.querySelectorAll(".rw-pill").forEach(function (pill) {
        var input = pill.querySelector("input");
        pill.classList.toggle("is-checked", Boolean(input && input.checked));
      });
    }
  });

  root.addEventListener("input", function (event) {
    var target = event.target;
    var form = target.closest(".rw-step-form");
    if (!form) return;

    if (["first_name", "second_name", "last_name", "phone", "patient_category"].indexOf(target.name) >= 0) {
      updateSummary(form);
    }
    if (["age_years", "age_months", "age_days"].indexOf(target.name) >= 0) {
      syncDobFromAge(form);
    }
    if (target.name === "phone" || target.name === "aadhar_no") {
      scheduleDuplicateCheck(form);
    }
    if (["reg_fee", "con_fee", "discount"].indexOf(target.name) >= 0) {
      updateTotals(form);
    }
  });

  root.addEventListener("reset", function (event) {
    var form = event.target.closest(".rw-step-form");
    if (!form) return;
    setTimeout(function () {
      clearPhoto(form);
      updateTotals(form);
      updateSummary(form);
      applyCategoryFee(form);
      form.querySelectorAll(".rw-pill").forEach(function (pill) {
        var input = pill.querySelector("input");
        pill.classList.toggle("is-checked", Boolean(input && input.checked));
      });
    }, 0);
  });

  /* ── Dialog / camera lifecycle ───────────────────────────────────────── */
  if (wizard) {
    wizard.addEventListener("cancel", function (event) {
      event.preventDefault();
      closeWizard(false);
    });
    wizard.addEventListener("click", function (event) {
      if (event.target === wizard) closeWizard(false);
    });
  }
  if (cameraDialog) {
    cameraDialog.addEventListener("cancel", function (event) {
      event.preventDefault();
      closeCamera();
    });
    cameraDialog.addEventListener("click", function (event) {
      if (event.target === cameraDialog) closeCamera();
    });
  }

  /* ── Boot ────────────────────────────────────────────────────────────── */
  function boot() {
    updateStepper(state.step);
    initStep(currentStepName());
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
