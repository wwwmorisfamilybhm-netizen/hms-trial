(function () {
  document.querySelectorAll(".slot-assign-form").forEach(function (form) {
    var doctor = form.querySelector('select[name="doctor_id"]');
    var day = form.querySelector('input[name="slot_date"]');
    var slot = form.querySelector('select[name="slot_time"]');
    if (!doctor || !day || !slot) return;
    function loadSlots() {
      slot.innerHTML = '<option value="">Next free slot</option>';
      if (!doctor.value || !day.value) return;
      fetch(form.dataset.slotUrl + "?doctor_id=" + encodeURIComponent(doctor.value) + "&date=" + encodeURIComponent(day.value), { credentials: "same-origin" })
        .then(function (response) { return response.json(); })
        .then(function (data) {
          if (!data.ok) return;
          data.slots.forEach(function (time) {
            var option = document.createElement("option");
            option.value = time;
            option.textContent = time;
            slot.appendChild(option);
          });
        });
    }
    doctor.addEventListener("change", loadSlots);
    day.addEventListener("change", loadSlots);
    loadSlots();
  });
})();
