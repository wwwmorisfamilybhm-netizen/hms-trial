document.querySelectorAll("[data-match]").forEach(function (select) {
  const row = select.closest("[data-rx]");
  const remaining = Number(row.dataset.remaining);
  function updateStock() {
    const value = select.selectedOptions[0]?.dataset.stock;
    row.querySelector("[data-available]").textContent = value ?? "—";
    row.querySelector("[data-quantity]").max = Math.min(9999, remaining, value ?? remaining);
    row.querySelector("[data-shortage]").textContent = value !== undefined && Number(value) < remaining
      ? "Only " + value + " units available for this balance." : "";
  }
  select.addEventListener("change", updateStock);
  updateStock();
});

const preview = document.getElementById("stockPreview");
if (preview) {
  const form = preview.closest("form");
  const packs = document.getElementById("packSizes");
  const data = JSON.parse((packs || document.getElementById("batchBalances")).textContent);
  function updatePreview() {
    if (packs) {
      const size = data[form.elements.medicine.value];
      const count = form.elements.packs.valueAsNumber;
      preview.textContent = size && Number.isInteger(count) && count > 0
        ? count + " packs × " + size + " units = " + (count * size) + " dispensing units"
        : "Choose a medicine and enter the number of packs.";
    } else {
      const batch = data[form.elements.batch.value];
      preview.textContent = batch
        ? "On hand " + batch.on_hand + " · Reserved " + batch.reserved + " · Available " + batch.available
        : "Choose a batch to view its balances.";
    }
  }
  form.addEventListener("input", updatePreview);
  form.addEventListener("change", updatePreview);
  updatePreview();
}

document.querySelectorAll("[data-import-row]").forEach(function (row) {
  const output = row.querySelector("[data-conversion]");
  function value(field) {
    return row.querySelector('[name$="-' + field + '"]')?.value || "";
  }
  function updateConversion() {
    const quantity = Number(value("quantity"));
    const pack = Number(value("pack_size"));
    const cost = value("purchase_cost");
    const price = value("selling_price");
    if (quantity > 0 && pack > 0 && value("quantity_basis") && value("price_basis") && cost !== "" && price !== "") {
      const units = quantity * (value("quantity_basis") === "packs" ? pack : 1);
      const divisor = value("price_basis") === "packs" ? pack : 1;
      output.textContent = units + " dispensing units · Purchase ₹" + (Number(cost) / divisor).toFixed(2)
        + " per unit · Selling ₹" + (Number(price) / divisor).toFixed(2) + " per unit";
    } else {
      output.textContent = "Enter quantity, pack size, prices and their units to preview this receipt.";
    }
  }
  row.addEventListener("input", updateConversion);
  row.addEventListener("change", updateConversion);
  updateConversion();
});

// POS: keep the payable total and tendered amount in step with the bill discount.
(function () {
  "use strict";
  var form = document.querySelector("[data-pos-checkout]");
  if (!form) { return; }
  var subtotal = Number(form.dataset.subtotal || 0);
  var lineDiscount = Number(form.dataset.lineDiscount || 0);
  var tax = Number(form.dataset.tax || 0);
  var maxPercent = Number(form.dataset.maxDiscount || 0);
  var discount = form.querySelector("[data-pos-discount]");
  var totalOut = form.querySelector("[data-pos-total]");
  var amount = form.querySelector("[data-pos-amount]");
  var method = form.querySelector("[data-pos-method]");
  var creditNote = form.querySelector("[data-pos-credit-note]");
  var discountNote = form.querySelector("[data-pos-discount-note]");
  var lastTotal = Number(form.dataset.total || 0);
  var amountAuto = true;

  function money(value) { return "₹" + value.toFixed(2); }

  function recalc() {
    var entered = discount ? Math.max(Number(discount.value) || 0, 0) : 0;
    var limit = subtotal * maxPercent / 100;
    var overLimit = entered > limit + 0.004;
    var total = Math.max(subtotal - lineDiscount - entered + tax, 0);
    if (totalOut) { totalOut.textContent = money(total); }
    if (amount && amountAuto) { amount.value = total.toFixed(2); }
    if (amount) { amount.min = method && method.value === "credit" ? "0" : total.toFixed(2); }
    if (discount) { discount.setAttribute("aria-invalid", overLimit ? "true" : "false"); }
    if (discountNote) {
      discountNote.textContent = overLimit
        ? "Discount exceeds the " + maxPercent + "% cap; reduce it before finalising."
        : "Maximum bill discount is " + maxPercent + "% of the subtotal.";
      discountNote.style.color = overLimit ? "#a01b44" : "";
    }
    if (creditNote) { creditNote.hidden = !method || method.value !== "credit"; }
    lastTotal = total;
  }

  if (discount) { discount.addEventListener("input", recalc); }
  if (method) { method.addEventListener("change", recalc); }
  if (amount) {
    amount.addEventListener("input", function () {
      amountAuto = Number(amount.value) === lastTotal;
    });
  }
  recalc();
})();

/* Manual catalogue picker below each prescription medicine line: search the
   pharmacy catalogue by brand, generic, related name or strength, then pick.
   Works on the dispense dashboard (tick rows) and the queue/POS prepare desks. */
(function () {
  function wrapFor(el) { return el.closest("[data-pd-pickerwrap]"); }

  function applyChoice(wrap, med) {
    var hidden = wrap.querySelector("[data-pd-medicine-input]");
    var pill = wrap.querySelector("[data-pd-chosen]");
    var searchWrap = wrap.querySelector("[data-pd-searchwrap]");
    if (hidden) hidden.value = med ? med.id : "";
    wrap.classList.toggle("is-chosen", !!med);
    if (med && !pill) {
      pill = document.createElement("span");
      pill.className = "ph-picker-pill";
      pill.setAttribute("data-pd-chosen", hidden ? hidden.getAttribute("data-pd-medicine-input") : "");
      pill.innerHTML = '<span aria-hidden="true">✓</span>' +
        '<b data-pd-chosen-name></b><small data-pd-chosen-stock></small>' +
        '<button type="button" class="ph-picker-mini" data-pd-change>Change</button>' +
        '<button type="button" class="ph-picker-mini" data-pd-clear title="Remove">×</button>';
      wrap.insertBefore(pill, searchWrap);
    }
    if (pill) {
      pill.hidden = !med;
      if (med) {
        var nameEl = pill.querySelector("[data-pd-chosen-name]");
        var stockEl = pill.querySelector("[data-pd-chosen-stock]");
        if (!nameEl) {
          nameEl = document.createElement("b");
          nameEl.setAttribute("data-pd-chosen-name", "");
          pill.insertBefore(nameEl, pill.querySelector("[data-pd-change]"));
        }
        if (!stockEl) {
          stockEl = document.createElement("small");
          stockEl.setAttribute("data-pd-chosen-stock", "");
          pill.insertBefore(stockEl, pill.querySelector("[data-pd-change]"));
        }
        nameEl.textContent = med.name;
        stockEl.textContent = med.usable + " in stock";
      }
    }
    if (searchWrap) searchWrap.hidden = !!med;
    var results = wrap.querySelector("[data-pd-results]");
    if (results) results.innerHTML = "";

    var row = wrap.closest("[data-pd-row]") || wrap.closest("[data-rx]");
    if (!row) return;
    var usable = med ? Number(med.usable || 0) : 0;
    var remaining = Number(row.dataset.remaining || 0);
    var available = row.querySelector("[data-available]");
    if (available) available.textContent = med ? usable : "—";
    var shortage = row.querySelector("[data-shortage]");
    if (shortage) {
      shortage.textContent = med && usable < remaining ? "Only " + usable + " units available for this balance." : "";
    }
    var qty = row.querySelector("[data-pd-qty]") || row.querySelector("[data-quantity]");
    if (qty) {
      var cap = med ? Math.min(remaining || Number(qty.max || usable), usable) : Number(qty.max || 0);
      if (med) {
        qty.max = cap;
        if (Number(qty.value) > cap) qty.value = cap;
      }
    }
    var tick = row.querySelector("[data-pd-tick]");
    if (tick) {
      tick.disabled = !med || usable <= 0;
      if (tick.disabled && tick.checked) {
        tick.checked = false;
        tick.dispatchEvent(new Event("change", { bubbles: true }));
      }
    }
  }

  document.querySelectorAll("[data-pd-search]").forEach(function (input) {
    var wrap = wrapFor(input);
    var results = wrap.querySelector("[data-pd-results]");
    var timer = null;
    input.addEventListener("input", function () {
      var q = input.value.trim();
      clearTimeout(timer);
      if (!q) { results.innerHTML = ""; return; }
      timer = setTimeout(function () {
        var params = new URLSearchParams({ q: q, rx_name: input.dataset.pdRxName || "", rx_dose: input.dataset.pdRxDose || "" });
        fetch("/pharmacy/catalogue-search/?" + params.toString(), { credentials: "same-origin" })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            results.innerHTML = "";
            var meds = (data && data.medicines) || [];
            if (!meds.length) {
              var empty = document.createElement("p");
              empty.className = "ph-picker-empty";
              empty.textContent = "No matches";
              results.appendChild(empty);
              return;
            }
            meds.forEach(function (med) {
              var btn = document.createElement("button");
              btn.type = "button";
              btn.className = "ph-picker-result";
              btn.setAttribute("role", "option");
              var meta = [med.generic ? "Generic: " + med.generic : "", med.strength].filter(Boolean).join(" · ");
              var stock = document.createElement("span");
              stock.className = "ph-picker-stock" + (med.usable > 0 ? "" : " is-out");
              stock.textContent = med.usable > 0 ? med.usable + " in stock" : "Out of stock";
              var label = document.createElement("span");
              label.className = "ph-picker-result-label";
              var strong = document.createElement("strong");
              strong.textContent = med.name;
              label.appendChild(strong);
              if (meta) {
                var small = document.createElement("small");
                small.textContent = meta;
                label.appendChild(small);
              }
              btn.appendChild(label);
              if (med.match_label) {
                var badge = document.createElement("span");
                badge.className = "ph-picker-match" + (med.score >= 100 ? " is-exact" : med.score >= 80 ? "" : med.score >= 70 ? " is-generic" : " is-blocked");
                badge.textContent = med.match_label;
                btn.appendChild(badge);
              }
              if (med.score === 0 && med.match_label) {
                btn.classList.add("is-blocked");
                btn.title = med.match_label + " — check before dispensing";
              }
              btn.appendChild(stock);
              btn.addEventListener("click", function () { applyChoice(wrap, med); });
              results.appendChild(btn);
            });
          })
          .catch(function () { results.innerHTML = ""; });
      }, 180);
    });
    input.addEventListener("keydown", function (event) {
      var buttons = Array.prototype.slice.call(results.querySelectorAll(".ph-picker-result"));
      if (event.key === "Escape") { results.innerHTML = ""; return; }
      if (event.key === "Enter") {
        event.preventDefault();
        if (buttons.length) buttons[0].click();
        return;
      }
      if (event.key === "ArrowDown" && buttons.length) {
        event.preventDefault();
        buttons[0].focus();
      }
    });
    results.addEventListener("keydown", function (event) {
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      var buttons = Array.prototype.slice.call(results.querySelectorAll(".ph-picker-result"));
      var index = buttons.indexOf(document.activeElement);
      if (index < 0) return;
      event.preventDefault();
      var next = event.key === "ArrowDown" ? buttons[index + 1] : buttons[index - 1];
      if (next) next.focus();
    });
  });

  /* Delegated so pills created after a manual pick work too. */
  document.addEventListener("click", function (event) {
    var btn = event.target.closest("[data-pd-change],[data-pd-clear],[data-pd-cancel],[data-pd-hint]");
    if (!btn) return;
    var wrap = wrapFor(btn);
    if (!wrap) return;
    var searchWrap = wrap.querySelector("[data-pd-searchwrap]");
    var input = wrap.querySelector("[data-pd-search]");
    if (btn.hasAttribute("data-pd-change")) {
      var cancel = wrap.querySelector("[data-pd-cancel]");
      if (searchWrap) searchWrap.hidden = false;
      if (cancel) cancel.hidden = false;
      if (input) input.focus();
    } else if (btn.hasAttribute("data-pd-cancel")) {
      var hidden = wrap.querySelector("[data-pd-medicine-input]");
      var results = wrap.querySelector("[data-pd-results]");
      if (results) results.innerHTML = "";
      if (searchWrap && hidden && hidden.value) searchWrap.hidden = true;
    } else if (btn.hasAttribute("data-pd-hint")) {
      if (!input) return;
      input.value = btn.getAttribute("data-pd-hint");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    } else if (btn.hasAttribute("data-pd-clear")) {
      applyChoice(wrap, null);
      if (input) input.focus();
    }
  });

  document.querySelectorAll("[data-pd-search]").forEach(function (input) {
    input.addEventListener("focus", function () {
      if (input.value.trim()) input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });
})();
