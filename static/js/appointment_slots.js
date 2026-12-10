/* Appointment desk: live token board + date picker + booking summary.
   initAppointmentForm(form) is also called by the New Appointment popup
   whenever it swaps in fresh form HTML. */
(function () {
  function initAppointmentForm(form) {
  if (!form || form.dataset.slotsInit) return;
  form.dataset.slotsInit = "1";

  var dateInput = form.querySelector('input[name="date"]');
  var timeInput = form.querySelector('input[name="start_time"]');
  var durationInput = form.querySelector('input[name="duration_minutes"]');
  var feeInput = form.querySelector('input[name="appointment_fee"]');
  var patientSelect = form.querySelector('select[name="patient"]');
  var doctorSelect = form.querySelector('select[name="doctor"]');
  var board = form.querySelector("[data-appointment-board]");
  var slotsUrl = board ? board.dataset.slotsUrl : "";
  var appointmentId = board ? board.dataset.appointmentId : "";

  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function isoDate(d) {
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  }
  function todayDate() {
    var d = new Date();
    d.setHours(0, 0, 0, 0);
    return d;
  }
  function prettyDate(value) {
    if (!value) return "—";
    var p = value.split("-");
    return new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2])).toLocaleDateString("en-IN", {
      weekday: "short", day: "numeric", month: "short", year: "numeric"
    });
  }
  function prettyTime(value) {
    if (!value) return "—";
    var p = String(value).split(":");
    var h = Number(p[0]), m = pad(Number(p[1]));
    return ((h % 12) || 12) + ":" + m + " " + (h < 12 ? "AM" : "PM");
  }
  function selectedText(select) {
    if (!select || !select.value) return "—";
    var option = select.options[select.selectedIndex];
    return option ? option.textContent.trim() : "—";
  }
  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setText(selector, text) {
    var el = form.querySelector(selector);
    if (el) el.textContent = text;
  }
  function setSummary(key, text) {
    setText('[data-summary="' + key + '"]', text);
  }
  function refreshSummary() {
    setSummary("patient", selectedText(patientSelect));
    setSummary("doctor", selectedText(doctorSelect));
    setSummary("date", prettyDate(dateInput ? dateInput.value : ""));
    setSummary("time", prettyTime(timeInput ? timeInput.value : ""));
    setSummary("duration", durationInput && durationInput.value ? durationInput.value + " min" : "—");
    setSummary("fee", feeInput && feeInput.value !== "" ? "₹" + feeInput.value : "—");
  }

  function boardNextToken() {
    var el = board ? board.querySelector(".rw-board") : null;
    return (el && el.dataset.nextToken) || "";
  }

  function boardSelectedToken() {
    return (board && board.dataset.selectedToken) || boardNextToken();
  }

  function updateSelectedSlot(timeValue, token) {
    var minutes = durationInput && durationInput.value ? durationInput.value : "";
    var tokenText = token ? "Token #" + token : "Token assigned on save";
    setText("[data-appointment-selected-token]", tokenText);
    setText(
      "[data-appointment-selected-time]",
      (timeValue ? prettyTime(timeValue) : "Choose a slot from the board") +
        (minutes ? " · " + minutes + " min" : "")
    );
  }

  function markActive() {
    if (!dateInput) return;
    form.querySelectorAll("[data-day-offset]").forEach(function (chip) {
      var d = todayDate();
      d.setDate(d.getDate() + Number(chip.dataset.dayOffset));
      chip.classList.toggle("active", isoDate(d) === dateInput.value);
    });
  }

  function setDate(value) {
    if (!dateInput) return;
    dateInput.value = value;
    markActive();
    refreshSummary();
    refreshBoard();
  }

  function shiftDate(days) {
    if (!dateInput || !dateInput.value) return;
    var p = dateInput.value.split("-");
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]) + days);
    var min = todayDate();
    setDate(isoDate(d < min ? min : d));
  }

  async function refreshBoard() {
    if (!board || !slotsUrl) return;
    var params = new URLSearchParams({
      doctor: doctorSelect ? doctorSelect.value : "",
      date: dateInput ? dateInput.value : "",
      appointment: appointmentId || "",
      selected_time: timeInput ? timeInput.value : ""
    });
    board.classList.add("is-loading");
    try {
      var response = await fetch(slotsUrl + "?" + params.toString(), {
        headers: { Accept: "application/json" },
        credentials: "same-origin"
      });
      if (!response.ok) throw new Error("Could not load the token schedule.");
      var payload = await response.json();
      board.innerHTML = payload.html;
      board.dataset.selectedToken = payload.selected_token || "";

      if (payload.selected_time && timeInput) {
        timeInput.value = payload.selected_time;
        if (durationInput) durationInput.value = payload.slot_minutes || durationInput.value || 15;
      }
      var selectedRow = board.querySelector(".rw-slot.is-selected");
      if (selectedRow && timeInput) {
        timeInput.value = selectedRow.dataset.time || timeInput.value;
        if (durationInput) durationInput.value = selectedRow.dataset.duration || durationInput.value;
      }
      updateSelectedSlot(timeInput ? timeInput.value : "", payload.selected_token || boardNextToken());
      refreshSummary();
      if (selectedRow && selectedRow.scrollIntoView) {
        selectedRow.scrollIntoView({ block: "nearest" });
      }
    } catch (error) {
      board.innerHTML =
        '<div class="rw-board-empty"><strong>Could not load tokens</strong><span>' +
        escapeHtml(error.message) + "</span></div>";
    } finally {
      board.classList.remove("is-loading");
    }
  }

  function selectSlot(row) {
    if (!row || row.dataset.selectable !== "true") return;
    if (timeInput) timeInput.value = row.dataset.time || "";
    if (durationInput) durationInput.value = row.dataset.duration || "15";
    board.querySelectorAll("[data-rw-slot]").forEach(function (item) {
      item.classList.remove("is-selected");
      item.setAttribute("aria-selected", "false");
    });
    row.classList.add("is-selected");
    row.setAttribute("aria-selected", "true");
    updateSelectedSlot(row.dataset.time || "", boardSelectedToken());
    refreshSummary();
  }

  function initBoardSelection() {
    if (!board) return;
    var selectedRow = board.querySelector(".rw-slot.is-selected");
    if (selectedRow) {
      if (timeInput) timeInput.value = selectedRow.dataset.time || timeInput.value;
      if (durationInput) durationInput.value = selectedRow.dataset.duration || durationInput.value;
    }
    updateSelectedSlot(timeInput ? timeInput.value : "", boardSelectedToken());
    refreshSummary();
  }

  form.querySelectorAll("[data-day-step]").forEach(function (btn) {
    btn.addEventListener("click", function () { shiftDate(Number(btn.dataset.dayStep)); });
  });
  form.querySelectorAll("[data-day-offset]").forEach(function (chip) {
    chip.addEventListener("click", function () {
      var d = todayDate();
      d.setDate(d.getDate() + Number(chip.dataset.dayOffset));
      setDate(isoDate(d));
    });
  });

  if (board) {
    board.addEventListener("click", function (event) {
      var row = event.target.closest("[data-rw-slot]");
      if (row) selectSlot(row);
    });
    board.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" && event.key !== " ") return;
      var row = event.target.closest("[data-rw-slot]");
      if (!row) return;
      event.preventDefault();
      selectSlot(row);
    });
  }

  [dateInput, patientSelect, doctorSelect].forEach(function (el) {
    if (el) el.addEventListener("change", refreshSummary);
  });
  if (doctorSelect) doctorSelect.addEventListener("change", refreshBoard);
  if (dateInput) dateInput.addEventListener("change", function () { markActive(); refreshBoard(); });
  if (feeInput) feeInput.addEventListener("input", refreshSummary);

  markActive();
  initBoardSelection();
  }

  window.initAppointmentForm = initAppointmentForm;
  initAppointmentForm(document.querySelector(".rd-appointment-form"));
})();
