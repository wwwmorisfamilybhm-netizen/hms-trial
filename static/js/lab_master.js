/* Clinical Lab Master — inline editing, bulk actions and the test drawer.
   Every action falls back to a normal form POST when this file does not run. */
(function () {
  "use strict";

  var page = document.getElementById("lmPage");
  if (!page) return;
  var url = page.dataset.url;
  var toastHost = document.getElementById("lmToasts");
  var modal = document.getElementById("lmDeleteModal");
  var drawer = document.getElementById("lmDrawer");

  /* ── helpers ─────────────────────────────────────────────── */
  function csrf() {
    var field = document.querySelector("input[name=csrfmiddlewaretoken]");
    return field ? field.value : "";
  }

  function post(data) {
    var body = new FormData();
    Object.keys(data).forEach(function (key) {
      var value = data[key];
      if (Array.isArray(value)) {
        value.forEach(function (item) { body.append(key, item); });
      } else if (value !== undefined && value !== null) {
        body.append(key, value);
      }
    });
    return fetch(url, {
      method: "POST",
      headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRFToken": csrf() },
      body: body,
      credentials: "same-origin"
    }).then(function (response) {
      return response.json().catch(function () {
        return { ok: false, error: "The server returned an unexpected response. Reload and try again." };
      });
    });
  }

  function toast(message, kind) {
    if (!toastHost || !message) return;
    var node = document.createElement("div");
    node.className = "lm-toast" + (kind ? " is-" + kind : "");
    node.setAttribute("role", kind === "error" ? "alert" : "status");
    var text = document.createElement("span");
    text.textContent = message;
    var close = document.createElement("button");
    close.type = "button";
    close.textContent = "✕";
    close.setAttribute("aria-label", "Dismiss");
    close.addEventListener("click", function () { node.remove(); });
    node.appendChild(text);
    node.appendChild(close);
    toastHost.appendChild(node);
    window.setTimeout(function () { node.remove(); }, kind === "error" ? 8000 : 4200);
  }

  // A save that ends in a page load would lose its toast, so park it for the next page.
  function flash(message, kind, href) {
    try {
      window.sessionStorage.setItem("lm.flash", JSON.stringify({ message: message, kind: kind || "" }));
    } catch (error) {
      /* private mode: the message is simply not carried over */
    }
    window.location.href = href;
  }

  try {
    var pending = JSON.parse(window.sessionStorage.getItem("lm.flash") || "null");
    if (pending && pending.message) {
      window.sessionStorage.removeItem("lm.flash");
      toast(pending.message, pending.kind);
    }
  } catch (error) {
    /* nothing to restore */
  }

  function submit(form) {
    if (form.requestSubmit) form.requestSubmit();
    else form.submit();
  }

  function paintStatus(scope, isActive) {
    if (!scope) return;
    scope.querySelectorAll("[data-lm-status]").forEach(function (pill) {
      pill.className = "lm-status " + (isActive ? "on" : "off");
      pill.innerHTML = '<span class="lm-dot"></span>' + (isActive ? "Active" : "Disabled");
    });
    scope.classList.toggle("is-inactive", !isActive);
    var label = scope.querySelector(".lm-name") || scope.querySelector(".lm-detail-title h2");
    var name = label ? label.textContent.trim() : "";
    var verb = isActive ? "Disable" : "Enable";
    scope.querySelectorAll("[data-lm-toggle-btn]").forEach(function (button) {
      if (!name) return;
      button.title = verb + " " + name;
      // Icon-only buttons carry their label in aria-label; text buttons are already named.
      if (!button.querySelector("span.lm-when-active")) button.setAttribute("aria-label", verb + " " + name);
    });
  }

  /* ── search, sort, test switcher ─────────────────────────── */
  var searchForm = document.getElementById("lmSearchForm");
  var searchInput = document.getElementById("lmSearchInput");
  if (searchForm && searchInput) {
    var timer = null;
    searchInput.addEventListener("input", function () {
      window.clearTimeout(timer);
      timer = window.setTimeout(function () { submit(searchForm); }, 400);
    });
    searchForm.addEventListener("submit", function () { window.clearTimeout(timer); });
    searchForm.querySelectorAll("input[type=checkbox]").forEach(function (box) {
      box.addEventListener("change", function () { submit(searchForm); });
    });
  }

  ["lmSort", "lmSwitch"].forEach(function (id) {
    var control = document.getElementById(id);
    if (control) control.addEventListener("change", function () { submit(control.form); });
  });

  /* ── bulk selection ──────────────────────────────────────── */
  var pickAll = document.getElementById("lmPickAll");
  var bulkBar = document.getElementById("lmBulkBar");
  var bulkCount = document.getElementById("lmBulkCount");

  function boxes() {
    return Array.prototype.slice.call(page.querySelectorAll('input[name="lab_test"][form="lmBulkForm"]'));
  }

  function syncBulk() {
    var all = boxes();
    var picked = all.filter(function (box) { return box.checked; });
    if (bulkBar) bulkBar.hidden = picked.length === 0;
    if (bulkCount) bulkCount.textContent = String(picked.length);
    if (pickAll) {
      pickAll.checked = picked.length > 0 && picked.length === all.length;
      pickAll.indeterminate = picked.length > 0 && picked.length < all.length;
    }
  }

  page.addEventListener("change", function (event) {
    if (event.target === pickAll) {
      boxes().forEach(function (box) { box.checked = pickAll.checked; });
      syncBulk();
    } else if (event.target.matches && event.target.matches("[data-lm-group-pick]")) {
      var groupName = event.target.getAttribute("data-lm-group-pick");
      var checked = event.target.checked;
      page.querySelectorAll('tr[data-group-member="' + CSS.escape(groupName) + '"] input[name="lab_test"][form="lmBulkForm"]').forEach(function (box) {
        box.checked = checked;
      });
      syncBulk();
    } else if (event.target.matches && event.target.matches('input[name="lab_test"][form="lmBulkForm"]')) {
      syncBulk();
    } else if (event.target.matches && event.target.matches("[data-lm-row-group]")) {
      var select = event.target;
      var pk = select.dataset.pk;
      var groupVal = select.value;
      select.disabled = true;
      post({ action: "lab_set_group", lab_test: pk, lab_group: groupVal }).then(function (payload) {
        select.disabled = false;
        if (!payload.ok) { toast(payload.error, "error"); return; }
        select.classList.toggle("is-empty", !groupVal);
        var params = new URLSearchParams(window.location.search);
        if (params.get("group_by") === "group" || params.get("group")) {
          flash(payload.message, "", window.location.href);
        } else {
          toast(payload.message);
        }
      });
    }
  });

  page.addEventListener("click", function (event) {
    var toggleBtn = event.target.closest("[data-lm-group-toggle]");
    if (!toggleBtn) return;
    var groupName = toggleBtn.getAttribute("data-lm-group-toggle");
    var expanded = toggleBtn.getAttribute("aria-expanded") !== "false";
    toggleBtn.setAttribute("aria-expanded", expanded ? "false" : "true");
    toggleBtn.closest("tr.lm-group-row").classList.toggle("is-collapsed", expanded);
    page.querySelectorAll('tr[data-group-member="' + CSS.escape(groupName) + '"]').forEach(function (row) {
      row.hidden = expanded;
    });
  });

  document.addEventListener("click", function (event) {
    var bulkButton = event.target.closest("[data-lm-bulk]");
    if (bulkButton) {
      var ids = boxes().filter(function (box) { return box.checked; }).map(function (box) { return box.value; });
      if (!ids.length) return;
      var bulk = bulkButton.dataset.lmBulk;
      if (bulk === "delete" && !window.confirm(
        "Delete " + ids.length + " test" + (ids.length === 1 ? "" : "s") + "?\n\nTests that already have orders on file are disabled instead."
      )) return;
      var payloadData = { action: "lab_bulk", lab_bulk_action: bulk, lab_test: ids };
      if (bulk === "set_group") {
        var bulkGroup = document.getElementById("lmBulkGroup");
        payloadData.lab_bulk_group = bulkGroup ? bulkGroup.value : "";
      }
      bulkButton.disabled = true;
      post(payloadData).then(function (payload) {
        bulkButton.disabled = false;
        if (!payload.ok) { toast(payload.error, "error"); return; }
        if (bulk === "set_group") {
          flash(payload.message, "", window.location.href);
          return;
        }
        (payload.results || []).forEach(function (result) {
          var row = page.querySelector('tr.lm-row[data-pk="' + result.pk + '"]');
          if (!row) return;
          if (result.deleted) row.remove();
          else paintStatus(row, result.is_active);
        });
        boxes().forEach(function (box) { box.checked = false; });
        syncBulk();
        toast(payload.message, /disabled instead/.test(payload.message || "") ? "warning" : "");
      });
      return;
    }
    if (event.target.closest("[data-lm-bulk-clear]")) {
      boxes().forEach(function (box) { box.checked = false; });
      syncBulk();
    }
  });

  /* ── enable / disable ────────────────────────────────────── */
  document.addEventListener("submit", function (event) {
    var form = event.target.closest("form[data-lm-toggle]");
    if (!form) return;
    event.preventDefault();
    var scope = form.closest("[data-pk]");
    var pk = form.querySelector('input[name="lab_test"]').value;
    post({ action: "lab_toggle", lab_test: pk }).then(function (payload) {
      if (!payload.ok) { toast(payload.error, "error"); return; }
      paintStatus(scope, payload.test.is_active);
      toast(payload.message);
    });
  });

  /* ── delete a test ───────────────────────────────────────── */
  var deleteName = document.getElementById("lmDeleteName");
  var deletePk = document.getElementById("lmDeletePk");
  var deleteForm = document.getElementById("lmDeleteForm");

  // Each delete button is a real POST form, so it still works without this file.
  document.addEventListener("submit", function (event) {
    var form = event.target.closest("form[data-lm-delete-form]");
    if (!form || !modal) return;
    event.preventDefault();
    deletePk.value = form.querySelector('input[name="lab_test"]').value;
    deleteName.textContent = "“" + (form.dataset.lmDeleteName || "this test") + "”";
    modal.hidden = false;
    var cancel = modal.querySelector("[data-lm-close]");
    if (cancel) cancel.focus();
  });

  document.addEventListener("click", function (event) {
    if (modal && !modal.hidden && (event.target.closest("[data-lm-close]") || event.target === modal)) {
      modal.hidden = true;
    }
  });

  if (deleteForm) {
    deleteForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var pk = deletePk.value;
      post({ action: "lab_delete", lab_test: pk }).then(function (payload) {
        if (!payload.ok) { modal.hidden = true; toast(payload.error, "error"); return; }
        if (payload.deleted) {
          var row = page.querySelector('tr.lm-row[data-pk="' + pk + '"]');
          if (row) {
            row.remove();
            syncBulk();
            modal.hidden = true;
            toast(payload.message);
            return;
          }
          flash(payload.message, "", payload.redirect || url);
          return;
        }
        paintStatus(page.querySelector('[data-pk="' + pk + '"]'), false);
        modal.hidden = true;
        toast(payload.message, "warning");
      });
    });
  }

  /* ── report parameters ───────────────────────────────────── */
  var paramsBody = document.getElementById("lmParamsBody");
  var addForm = document.getElementById("lmAddForm");
  var paramCount = document.getElementById("lmParamCount");
  var testField = document.querySelector('#lmSubTestForm input[name="lab_test"]');
  var testPk = testField ? testField.value : "";

  function setRowState(row, text, isError) {
    var state = row.querySelector("[data-lm-state]");
    row.classList.toggle("is-error", !!isError);
    if (!state) return;
    state.textContent = text || "";
    state.classList.toggle("is-error", !!isError);
  }

  function renderRows(html) {
    if (!paramsBody) return;
    paramsBody.innerHTML = html;
    var count = paramsBody.querySelectorAll("tr.lm-param").length;
    if (paramCount) paramCount.textContent = count + " parameter" + (count === 1 ? "" : "s");
  }

  function saveRow(row) {
    var data = { action: "lab_subtest_update", lab_test: testPk, sub_id: row.dataset.subId };
    row.querySelectorAll("input[name^='sub_']").forEach(function (input) {
      if (input.name !== "sub_id") data[input.name] = input.value;
    });
    setRowState(row, "…");
    return post(data).then(function (payload) {
      if (!payload.ok) { setRowState(row, "!", true); toast(payload.error, "error"); return; }
      row.classList.remove("is-dirty", "is-error");
      row.classList.add("is-saved");
      setRowState(row, "✓");
      window.setTimeout(function () {
        row.classList.remove("is-saved");
        if (row.querySelector("[data-lm-state]").textContent === "✓") setRowState(row, "");
      }, 1600);
    });
  }

  if (paramsBody) {
    paramsBody.addEventListener("input", function (event) {
      var row = event.target.closest("tr.lm-param");
      if (row) row.classList.add("is-dirty");
    });

    paramsBody.addEventListener("change", function (event) {
      var row = event.target.closest("tr.lm-param");
      if (row && event.target.matches("input")) saveRow(row);
    });

    paramsBody.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || !event.target.matches("input")) return;
      event.preventDefault();
      var inputs = Array.prototype.slice.call(event.target.closest("tr").querySelectorAll("input:not([type=hidden])"));
      var next = inputs[inputs.indexOf(event.target) + 1];
      if (next) next.focus();
      else event.target.blur();
    });

    paramsBody.addEventListener("click", function (event) {
      var button = event.target.closest("button[data-sub]");
      if (!button) return;
      var row = button.closest("tr.lm-param");
      if (!row) return;
      var action = button.dataset.sub;

      if (action === "delete" && button.dataset.armed !== "1") {
        button.dataset.armed = "1";
        button.classList.add("is-armed");
        button.title = "Click again to delete this parameter";
        window.setTimeout(function () {
          button.dataset.armed = "0";
          button.classList.remove("is-armed");
          button.title = "Delete";
        }, 3500);
        return;
      }
      button.dataset.armed = "0";
      button.classList.remove("is-armed");

      var data = {
        action: action === "delete" ? "lab_subtest_delete" : "lab_subtest_move",
        lab_test: testPk,
        sub_id: row.dataset.subId
      };
      if (action !== "delete") data.sub_direction = action;
      post(data).then(function (payload) {
        if (!payload.ok) { toast(payload.error, "error"); return; }
        renderRows(payload.rows_html);
        toast(payload.message);
      });
    });
  }

  if (addForm) {
    addForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var nameInput = document.getElementById("lmNewName");
      if (nameInput && !nameInput.value.trim()) {
        nameInput.focus();
        toast("Enter the sub test name.", "error");
        return;
      }
      var data = { action: "lab_subtest_add", lab_test: testPk };
      Array.prototype.slice.call(addForm.elements).forEach(function (field) {
        if (field.name && field.name.indexOf("sub_new_") === 0) data[field.name] = field.value;
      });
      post(data).then(function (payload) {
        if (!payload.ok) { toast(payload.error, "error"); return; }
        renderRows(payload.rows_html);
        Array.prototype.slice.call(addForm.elements).forEach(function (field) {
          if (field.name && field.name.indexOf("sub_new_") === 0) field.value = "";
        });
        if (nameInput) nameInput.focus();
        toast(payload.message);
      });
    });
  }

  /* ── test form drawer ────────────────────────────────────── */
  var drawerBody = document.getElementById("lmDrawerBody");
  var drawerTitle = document.getElementById("lmDrawerTitle");

  function showDrawerError(message) {
    var host = drawerBody.querySelector(".lmf-error");
    if (!host) {
      host = document.createElement("p");
      host.className = "lmf-error";
      host.setAttribute("role", "alert");
      drawerBody.insertBefore(host, drawerBody.firstChild);
    }
    host.textContent = message;
    drawerBody.scrollTop = 0;
    if (host.scrollIntoView) host.scrollIntoView({ block: "nearest" });
  }

  function bindDrawerForm() {
    var form = document.getElementById("lmTestForm");
    if (!form || form.dataset.bound === "1") return;
    form.dataset.bound = "1";
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var button = form.querySelector('button[type="submit"]');
      if (button) button.disabled = true;
      var formData = new FormData(form);
      var currentParams = new URLSearchParams(window.location.search);
      ["q", "subs", "status", "group", "group_by", "sort"].forEach(function (key) {
        if (currentParams.get(key) && !formData.has(key)) formData.append(key, currentParams.get(key));
      });
      fetch(url, {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRFToken": csrf() },
        body: formData,
        credentials: "same-origin"
      }).then(function (response) {
        return response.json().catch(function () {
          return { ok: false, error: "The server returned an unexpected response. Reload and try again." };
        });
      }).then(function (payload) {
        if (button) button.disabled = false;
        if (!payload.ok) { showDrawerError(payload.error); return; }
        flash(payload.message, "", payload.redirect || url);
      }).catch(function () {
        if (button) button.disabled = false;
        showDrawerError("The test could not be saved. Check your connection and try again.");
      });
    });
  }

  function openDrawer(query, title) {
    if (!drawer) return;
    drawer.hidden = false;
    if (drawerTitle) drawerTitle.textContent = title;
    if (drawerBody) drawerBody.innerHTML = '<p class="lmf-sub">Loading…</p>';
    fetch(url + "?" + query, { headers: { "X-Requested-With": "XMLHttpRequest" }, credentials: "same-origin" })
      .then(function (response) { return response.text(); })
      .then(function (html) {
        drawerBody.innerHTML = html;
        bindDrawerForm();
        var first = drawerBody.querySelector("input[name=lab_name]");
        if (first) first.focus();
      })
      .catch(function () {
        drawerBody.innerHTML = '<p class="lmf-sub">The form could not be loaded. Reload the page and try again.</p>';
      });
  }

  function closeDrawer() {
    if (!drawer) return;
    drawer.hidden = true;
    if (drawerBody) drawerBody.innerHTML = "";
    if (window.history && window.history.replaceState) {
      var next = new URL(window.location.href);
      next.searchParams.delete("lab_edit");
      next.searchParams.delete("lab_new");
      window.history.replaceState({}, "", next.toString());
    }
  }

  document.addEventListener("click", function (event) {
    var opener = event.target.closest("[data-lm-open-form]");
    if (opener) {
      event.preventDefault();
      var isEdit = opener.dataset.lmOpenForm === "edit";
      var detail = document.getElementById("lmDetail");
      var pk = opener.dataset.pk || (detail ? detail.dataset.pk : "");
      var activeGroup = new URLSearchParams(window.location.search).get("group") || "";
      var newQuery = "partial=form&lab_new=1" + (activeGroup ? "&group=" + encodeURIComponent(activeGroup) : "");
      openDrawer(
        isEdit ? "partial=form&lab_edit=" + encodeURIComponent(pk) : newQuery,
        isEdit ? "Edit test" : "New test"
      );
      return;
    }
    if (event.target.closest("[data-lm-close-form]")) {
      event.preventDefault();
      closeDrawer();
      return;
    }
    if (drawer && event.target === drawer) closeDrawer();
  });

  bindDrawerForm();

  /* ── keyboard ────────────────────────────────────────────── */
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      if (modal && !modal.hidden) { modal.hidden = true; return; }
      if (drawer && !drawer.hidden) { closeDrawer(); return; }
    }
    var tag = document.activeElement ? document.activeElement.tagName : "";
    if (event.key === "/" && searchInput && document.activeElement !== searchInput && !/^(INPUT|TEXTAREA|SELECT)$/.test(tag)) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
    }
  });
})();
