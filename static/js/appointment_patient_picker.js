/* Appointment form: type-ahead patient picker.
   Typing searches patients (name / UHID / phone) via the appointment desk
   search endpoint; picking a suggestion writes the pk into the real patient
   <select> (hidden once this picker is active) so form submission, validation
   and the booking summary all keep working exactly as before.
   Without JavaScript the plain <select> remains visible and usable. */
(function () {
  function initPatientPicker(scope) {
    var root = scope && scope.querySelectorAll ? scope : document;
    root.querySelectorAll("[data-patient-search]").forEach(initWrap);
  }
  window.initPatientPicker = initPatientPicker;

  function initWrap(wrap) {
  if (!wrap || wrap.dataset.pickerInit) return;
  wrap.dataset.pickerInit = "1";
  var input = wrap.querySelector(".ab-patient-search-input");
  var list = wrap.querySelector(".ab-patient-list");
  var select = wrap.querySelector('select[name="patient"]');
  var searchUrl = wrap.dataset ? wrap.dataset.searchUrl : "";
  if (!input || !list || !select || !searchUrl) return;

  var field = wrap.parentElement;
  var label = field ? field.querySelector("label") : null;

  wrap.classList.add("has-picker");
  input.hidden = false;
  if (label) label.setAttribute("for", input.id);

  var timer = null;
  var fetchSeq = 0;
  var results = [];
  var activeIndex = -1;
  var selectedLabel = "";

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function optionLabel() {
    if (!select.value) return "";
    var option = select.options[select.selectedIndex];
    return option ? option.textContent.trim() : "";
  }

  function fireChange() {
    select.dispatchEvent(new Event("change", { bubbles: true }));
  }

  /* Prefill (edit form, or ?patient= from the desk search / registration). */
  selectedLabel = optionLabel();
  if (selectedLabel) input.value = selectedLabel;

  function markActive() {
    list.querySelectorAll(".ab-patient-item").forEach(function (item, i) {
      var on = i === activeIndex;
      item.classList.toggle("is-active", on);
      item.setAttribute("aria-selected", on ? "true" : "false");
    });
    if (activeIndex >= 0) input.setAttribute("aria-activedescendant", "ab-patient-option-" + activeIndex);
    else input.removeAttribute("aria-activedescendant");
  }

  function closeList() {
    list.hidden = true;
    list.innerHTML = "";
    results = [];
    activeIndex = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  function render(rows) {
    results = rows;
    if (!rows.length) {
      list.innerHTML = '<li class="ab-patient-empty">No patient matches — try name, UHID or phone.</li>';
      activeIndex = -1;
    } else {
      list.innerHTML = rows.map(function (r, i) {
        var sub = [r.uhid, [r.age, r.gender].filter(Boolean).join(" · "), r.phone]
          .filter(Boolean)
          .join(" · ");
        return (
          '<li class="ab-patient-item" role="option" id="ab-patient-option-' + i +
          '" aria-selected="false" data-index="' + i + '">' +
          "<strong>" + escapeHtml(r.name) + "</strong>" +
          (sub ? "<small>" + escapeHtml(sub) + "</small>" : "") +
          "</li>"
        );
      }).join("");
      activeIndex = 0;
    }
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    markActive();
  }

  function selectPatient(item) {
    if (!item) return;
    if (!select.querySelector('option[value="' + item.pk + '"]')) {
      var created = document.createElement("option");
      created.value = item.pk;
      created.textContent = item.name + (item.phone ? " (" + item.phone + ")" : "");
      select.appendChild(created);
    }
    select.value = String(item.pk);
    selectedLabel = optionLabel() || item.name;
    input.value = selectedLabel;
    closeList();
    fireChange();
    input.focus();
  }

  async function fetchResults(query) {
    var seq = ++fetchSeq;
    if (query.length < 2) {
      closeList();
      return;
    }
    try {
      var response = await fetch(searchUrl + "?q=" + encodeURIComponent(query), {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("search failed");
      var payload = await response.json();
      if (seq !== fetchSeq || input.value.trim() !== query) return; /* stale */
      render(payload.results || []);
    } catch (error) {
      if (seq !== fetchSeq) return;
      list.innerHTML = '<li class="ab-patient-empty">Could not search patients. Try again.</li>';
      list.hidden = false;
    }
  }

  input.addEventListener("input", function () {
    var query = input.value.trim();
    if (selectedLabel && query !== selectedLabel) {
      /* Typed away from the chosen patient: clear the stale selection so the
         summary and submission can never point at the previous patient. */
      selectedLabel = "";
      if (select.value) {
        select.value = "";
        fireChange();
      }
    }
    clearTimeout(timer);
    timer = setTimeout(function () { fetchResults(query); }, 180);
  });

  input.addEventListener("focus", function () {
    var query = input.value.trim();
    if (query.length >= 2 && query !== selectedLabel) fetchResults(query);
  });

  input.addEventListener("keydown", function (event) {
    if (list.hidden) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!results.length) return;
      event.preventDefault();
      var delta = event.key === "ArrowDown" ? 1 : -1;
      activeIndex = (activeIndex + delta + results.length) % results.length;
      markActive();
    } else if (event.key === "Enter") {
      if (activeIndex >= 0 && results[activeIndex]) {
        event.preventDefault();
        selectPatient(results[activeIndex]);
      }
    } else if (event.key === "Escape") {
      closeList();
    }
  });

  list.addEventListener("pointerdown", function (event) {
    var item = event.target.closest(".ab-patient-item");
    if (!item) return;
    event.preventDefault();
    selectPatient(results[Number(item.dataset.index)]);
  });

  document.addEventListener("click", function (event) {
    if (!wrap.contains(event.target)) closeList();
  });
  }

  initPatientPicker(document);
})();
