// Hermes Projects tab — Plan then Build workflow.
// Card-based UI matching the Scheduled Tasks design (tk-card style).
// Uses category_id (from project_categories table) instead of hardcoded kind.

(function () {
  "use strict";

  const API = "/api/projects";
  const DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  // Emoji constants (using Unicode code points)
  const BUILDING = "\uD83C\uDFE2";
  const HAMMER = "\uD83C\uDD27";
  const PLAY = "\u25B6";
  const CHECK = "\u2713";
  const BOX = "\uD83D\uDCE6";
  const EDIT_ICON = "\u270E";      // pencil
  const DEL_ICON = "\uD83D\uDDD1"; // wastebasket

  let inited = false;

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
      ({ "&": "\u0026amp;", "<": "\u0026lt;", ">": "\u0026gt;", '"': "\u0026quot;", "'": "\u0026#39;" }[c]));

  function fmtWhen(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString([], {
        month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
      });
    } catch (_) { return iso; }
  }

  function bizChip(slug) {
    if (!slug) return '<span class="tk-chip tk-chip-all">' + BUILDING + ' All businesses</span>';
    const b = window.HermesBiz ? HermesBiz.find(slug) : null;
    const name = b ? b.name : slug;
    const emoji = b ? (b.emoji || BUILDING) : BUILDING;
    return '<span class="tk-chip">' + emoji + " " + esc(name) + '</span>';
  }

  const KIND_CHIP = {
    business: '<span class="tk-chip tk-chip-biz">' + BUILDING + ' Business</span>',
    engineering: '<span class="tk-chip tk-chip-eng">' + HAMMER + ' Engineering</span>',
  };

  const STATUS_CHIP = {
    active: '<span class="tk-chip tk-chip-active">' + PLAY + ' Active</span>',
    completed: '<span class="tk-chip tk-chip-completed">' + CHECK + ' Completed</span>',
    archived: '<span class="tk-chip tk-chip-archived">' + BOX + ' Archived</span>',
  };

  // Categories (user-defined: Business, Content, Engineering, …)
  let categories = [];
  const CAT_NONE = '<span class="tk-chip tk-chip-none">No category</span>';

  function catChip(p) {
    if (!p || !p.category_name) return CAT_NONE;
    return '<span class="tk-chip tk-chip-cat">' + (p.category_emoji || "\u25B8") + " " + esc(p.category_name) + "</span>";
  }

  // ==== API ====
  async function loadCategories() {
    try {
      const res = await fetch(API + "/categories");
      if (!res.ok) return;
      const list = (await res.json()).categories || [];
      categories = list;
      renderCategoryFilter();
      return list;
    } catch (_) {
      return [];
    }
  }

  async function fetchProjects() {
    const catFilter = $("projects-category-filter");
    const statusFilter = $("projects-status-filter");
    const params = new URLSearchParams();
    if (catFilter?.value) params.set("category", catFilter.value);
    if (statusFilter?.value) params.set("status", statusFilter.value);
    params.set("entity_id", "all");  // Show all projects, not filtered by business
    const res = await fetch(API + "?" + params);
    if (!res.ok) throw new Error("Failed to load projects");
    return (await res.json()).projects;
  }

  // Keep the category filter dropdown in sync with the server.
  function renderCategoryFilter() {
    const sel = $("projects-category-filter");
    if (!sel) return;
    const keep = sel.value;
    sel.innerHTML = '<option value="">All categories</option>' +
      categories.map((c) =>
        '<option value="' + esc(c.category_id) + '">' +
        esc((c.emoji ? c.emoji + " " : "") + c.name) + "</option>"
      ).join("");
    if (keep && categories.some((c) => c.category_id === keep)) sel.value = keep;
  }

  // Category dropdown inside the project editor.
  function populateCategorySelect(selectedId) {
    const sel = $("pr-category");
    if (!sel) return;
    sel.innerHTML = '<option value="">No category</option>' +
      categories.map((c) =>
        '<option value="' + esc(c.category_id) + '">' +
        esc((c.emoji ? c.emoji + " " : "") + c.name) + "</option>"
      ).join("");
    if (selectedId) sel.value = selectedId;
    if (!sel.value) sel.value = "";
  }

  // ==== Project Card Renderer (matches taskCard from tasks.js) ====
  function projectCard(p) {
    const disabled = p.status === "archived" ? " tk-card-off" : "";
    const next = p.updated_at
      ? '<span class="tk-next">Updated ' + esc(fmtWhen(p.updated_at)) + '</span>'
      : '<span class="tk-next tk-paused">Never updated</span>';

    return `
      <div class="tk-card${disabled}" data-id="${esc(p.project_id)}">
        <div class="tk-card-main" data-open="${esc(p.project_id)}">
          <div class="tk-card-top">
            <div class="tk-card-name">${esc(p.name)}</div>
            <label class="tk-toggle" title="${p.status === "active" ? "Active" : "Archived"}">
              <input type="checkbox" ${p.status === "active" ? "checked" : ""} data-toggle="${esc(p.project_id)}">
              <span class="tk-toggle-track"></span>
            </label>
          </div>
          <div class="tk-card-sched">${catChip(p)}${STATUS_CHIP[p.status] || ""}</div>
          ${p.description ? `<div class="tk-card-desc">${esc(p.description)}</div>` : ""}
          <div class="tk-card-chips">${bizChip(p.entity_slug)}</div>
          <div class="tk-card-foot">${next}</div>
          <div class="tk-card-actions">
            <button class="tk-card-btn tk-card-btn-edit" type="button" data-edit="${esc(p.project_id)}">${EDIT_ICON} Edit</button>
            <button class="tk-card-btn tk-card-btn-del" type="button" data-del="${esc(p.project_id)}">${DEL_ICON} Delete</button>
          </div>
        </div>
      </div>`;
  }

  // ==== Render ====
  async function loadProjects() {
    const listEl = $("projects-main-list");
    const emptyEl = $("projects-main-empty");
    if (!listEl) return;

    listEl.innerHTML = '<p class="hint" style="padding:8px">Loading projects…</p>';
    if (!categories.length) await loadCategories();

    let projects = [];
    try {
      projects = await fetchProjects();
    } catch (e) {
      listEl.innerHTML = '<p class="hint" style="padding:8px">Couldn\'t load projects: ' + esc(e) + '</p>';
      return;
    }

    if (!projects.length) {
      listEl.innerHTML = "";
      if (emptyEl) emptyEl.hidden = false;
      return;
    }
    if (emptyEl) emptyEl.hidden = true;

    // Group by category
    const order = categories.map((c) => c.category_id);
    const rank = (id) => { const i = order.indexOf(id); return i < 0 ? 999 : i; };
    const byCat = new Map();
    for (const p of projects) {
      const key = p.category_id || "";
      if (!byCat.has(key)) byCat.set(key, []);
      byCat.get(key).push(p);
    }
    listEl.innerHTML = [...byCat.keys()]
      .sort((a, b) => rank(a) - rank(b))
      .map((key) => {
        const cat = key ? categories.find((c) => c.category_id === key) : null;
        const label = cat
          ? (cat.emoji || "\u25B8") + " " + esc(cat.name)
          : BOX + " No category";
        const group = byCat.get(key);
        return '<div class="tk-group-head">' + label +
               '<span class="tk-group-count">' + group.length + "</span></div>" +
               group.map(projectCard).join("");
      })
      .join("");
  }

  // ==== Editor modal ====
  function populateBusinessSelect() {
    const sel = $("pr-entity_id");
    if (!sel) return;
    const noneOpt = sel.querySelector('option[value=""]');
    sel.innerHTML = "";
    if (noneOpt) sel.appendChild(noneOpt);

    if (window.HermesBiz && HermesBiz.list) {
      HermesBiz.list.forEach((b) => {
        if (b.slug) {
          const opt = document.createElement("option");
          opt.value = b.slug;
          opt.textContent = b.name || b.slug;
          sel.appendChild(opt);
        }
      });
    }
  }

  function populateCategorySelect(selectedId) {
    const sel = $("pr-category");
    if (!sel) return;
    sel.innerHTML = '<option value="">No category</option>' +
      categories.map((c) =>
        '<option value="' + esc(c.category_id) + '">' +
        esc((c.emoji ? c.emoji + " " : "") + c.name) + "</option>"
      ).join("");
    if (selectedId) sel.value = selectedId;
    if (!sel.value) sel.value = "";
  }

  let editingId = null;

  function openEditor(project = null) {
    editingId = project ? project.project_id : null;
    const titleEl = $("project-editor-title");
    if (titleEl) titleEl.textContent = project ? "Edit Project" : "New Project";

    populateBusinessSelect();
    populateCategorySelect(project ? project.category_id : null);

    const form = $("project-editor-form");
    if (!form) return;

    if (project) {
      form.pr_name.value = project.name || "";
      form.pr_slug.value = project.slug || "";
      form.pr_entity_id.value = project.entity_slug || "";
      form.pr_description.value = project.description || "";
      form.pr_plan_md.value = project.plan_md || "";
    } else {
      form.reset();
      populateCategorySelect(null);
    }

    const overlay = $("project-editor-overlay");
    if (overlay) overlay.hidden = false;
    form.pr_name.focus();
  }

  function closeEditor() {
    const overlay = $("project-editor-overlay");
    if (overlay) overlay.hidden = true;
    editingId = null;
  }

  async function saveProject(data) {
    // Form fields use pr_name, pr_slug, etc. Map to API expected fields.
    if (!data.pr_name) {
      alert("Give the project a name.");
      return;
    }

    const apiData = {
      name: data.pr_name,
      slug: data.pr_slug || undefined,
      entity_id: data.pr_entity_id || undefined,
      description: data.pr_description || undefined,
      plan_md: data.pr_plan_md || undefined,
    };
    // Category: an id when one is picked, "" to clear it. The API creates the
    // category on the fly when it gets a name it has never seen.
    if (data.pr_category) apiData.category_id = data.pr_category;
    else apiData.category = "";

    const btn = $("project-editor-save");
    if (btn) { btn.disabled = true; btn.textContent = "Saving…"; }

    try {
      const url = editingId ? API + "/" + editingId : API;
      const method = editingId ? "PATCH" : "POST";
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(apiData),
      });
      const j = await res.json();
      if (!res.ok) throw new Error(j.error || "Could not save.");
      closeEditor();
      await loadProjects();
    } catch (e) {
      alert("Error: " + e);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Save"; }
    }
  }

  async function executeProject(id) {
    if (!confirm("Execute this project's plan? This will create scheduled tasks.")) return;
    try {
      const res = await fetch(API + "/" + id + "/execute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: "scheduled" }),
      });
      if (!res.ok) throw new Error((await res.json()).error || "Failed to execute");
      const data = await res.json();
      alert("Created " + data.created_tasks + " tasks from plan!");
    } catch (err) {
      alert(err.message);
    }
  }

  async function deleteProject(id, name) {
    const label = name ? '"' + name + '"' : "this project";
    if (!confirm("Delete " + label + "? This cannot be undone.")) return;
    try {
      const res = await fetch(API + "/" + id, { method: "DELETE" });
      if (!res.ok) {
        const j = await res.json().catch(() => ({}));
        throw new Error(j.error || "Failed to delete");
      }
      await loadProjects();
    } catch (err) {
      alert("Could not delete: " + err.message);
    }
  }

  async function toggleEnabled(projectId, enabled) {
    try {
      await fetch("/api/projects/" + projectId, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: enabled ? "active" : "archived" }),
      });
    } catch (_) { /* best-effort */ }
    loadProjects();
  }

  // ==== Categories (create / rename / delete from the UI) ====
  async function apiSend(url, method, body) {
    const opts = { method: method || "POST", headers: { "Content-Type": "application/json" } };
    if (body) opts.body = JSON.stringify(body);
    const res = await fetch(url, opts);
    const j = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(j.error || "Request failed");
    return j;
  }

  async function addCategory(name) {
    await apiSend(API + "/categories", "POST", { name });
    await loadCategories();
    renderCategoryManager();
  }

  async function renameCategory(id, currentName) {
    const name = prompt("Rename category", currentName || "");
    if (!name || !name.trim() || name.trim() === currentName) return;
    await apiSend(API + "/categories/" + id, "PATCH", { name: name.trim() });
    await loadCategories();
    renderCategoryManager();
    populateCategorySelect($("pr-category") ? $("pr-category").value : null);
    await loadProjects();
  }

  async function deleteCategory(id, name) {
    const msg = 'Delete the category "' + (name || "") +
      '"? Its projects are kept — they just move to "No category".';
    if (!confirm(msg)) return;
    await apiSend(API + "/categories/" + id, "DELETE");
    await loadCategories();
    renderCategoryManager();
    populateCategorySelect($("pr-category") ? $("pr-category").value : null);
    await loadProjects();
  }

  function openCategoryManager() {
    renderCategoryManager();
    const ov = $("category-manager-overlay");
    if (ov) ov.hidden = false;
    $("category-new-name")?.focus();
  }

  function closeCategoryManager() {
    const ov = $("category-manager-overlay");
    if (ov) ov.hidden = true;
  }

  function renderCategoryManager() {
    const list = $("category-list");
    if (!list) return;
    if (!categories.length) {
      list.innerHTML = '<p class="hint">No categories yet — add your first one above.</p>';
      return;
    }
    list.innerHTML = categories.map((c) =>
      '<div class="cat-row" data-cat="' + esc(c.category_id) + '">' +
        '<span class="cat-row-emoji">' + esc(c.emoji || "\u25B8") + "</span>" +
        '<span class="cat-row-name">' + esc(c.name) + "</span>" +
        '<span class="cat-row-count">' + (c.project_count || 0) + "</span>" +
        '<button class="cat-row-btn" type="button" data-cat-rename="' + esc(c.category_id) + '">Rename</button>' +
        '<button class="cat-row-btn cat-row-btn-del" type="button" data-cat-del="' + esc(c.category_id) + '">Delete</button>' +
      "</div>"
    ).join("");
  }

  // ==== Wiring ====
  function bindOnce() {
    // Business is picked from the top bar; just reload when it changes.
    if (window.HermesBiz) {
      HermesBiz.onChange(() => { if (inited) loadProjects(); });
    }

    // New project buttons
    ["project-new-btn", "project-new-btn-m", "project-new-btn-main", "project-new-btn-empty"].forEach((id) =>
      $(id)?.addEventListener("click", () => openEditor(null)));

    // Editor modal
    $("project-editor-close")?.addEventListener("click", closeEditor);
    $("project-editor-cancel")?.addEventListener("click", closeEditor);

    // Form submit
    const form = $("project-editor-form");
    form?.addEventListener("submit", (e) => {
      e.preventDefault();
      const formData = new FormData(form);
      const data = Object.fromEntries(formData);
      // Convert empty strings to undefined for optional fields
      Object.keys(data).forEach(k => { if (data[k] === "") data[k] = undefined; });
      saveProject(data);
    });

    $("project-editor-overlay")?.addEventListener("click", (e) => {
      if (e.target === $("project-editor-overlay")) closeEditor();
    });

    // Filters
    $("projects-category-filter")?.addEventListener("change", loadProjects);
    $("projects-status-filter")?.addEventListener("change", loadProjects);

    // Category manager
    $("project-categories-btn")?.addEventListener("click", openCategoryManager);
    $("category-manager-close")?.addEventListener("click", closeCategoryManager);
    $("category-manager-overlay")?.addEventListener("click", (e) => {
      if (e.target === $("category-manager-overlay")) closeCategoryManager();
    });
    $("category-add-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = $("category-new-name");
      const name = input ? input.value.trim() : "";
      if (!name) return;
      try {
        await addCategory(name);
        if (input) input.value = "";
      } catch (err) {
        alert("Could not add category: " + err.message);
      }
    });
    $("category-list")?.addEventListener("click", async (e) => {
      const ren = e.target.closest("[data-cat-rename]");
      if (ren) {
        const cat = categories.find((c) => c.category_id === ren.dataset.catRename);
        try { await renameCategory(ren.dataset.catRename, cat ? cat.name : ""); }
        catch (err) { alert("Could not rename: " + err.message); }
        return;
      }
      const del = e.target.closest("[data-cat-del]");
      if (del) {
        const cat = categories.find((c) => c.category_id === del.dataset.catDel);
        try { await deleteCategory(del.dataset.catDel, cat ? cat.name : ""); }
        catch (err) { alert("Could not delete: " + err.message); }
      }
    });

    // "＋" next to the Category select — create one without leaving the form
    $("pr-new-category")?.addEventListener("click", async () => {
      const name = prompt("New category name", "");
      if (!name || !name.trim()) return;
      try {
        await addCategory(name.trim());
        const sel = $("pr-category");
        const created = categories.find((c) => c.name.toLowerCase() === name.trim().toLowerCase());
        if (sel && created) sel.value = created.category_id;
      } catch (err) {
        alert("Could not create category: " + err.message);
      }
    });

    // Delegated: card actions (delete / edit), open detail on card click,
    // toggle enable on the switch. Order matters: the buttons live inside
    // .tk-card-main[data-open], so they must be matched first.
    const listEl = $("projects-main-list");
    listEl?.addEventListener("click", async (e) => {
      const toggle = e.target.closest("[data-toggle]");
      if (toggle) {
        e.stopPropagation();
        toggleEnabled(toggle.dataset.toggle, toggle.checked);
        return;
      }
      const del = e.target.closest("[data-del]");
      if (del) {
        e.stopPropagation();
        const card = del.closest(".tk-card");
        const name = card ? (card.querySelector(".tk-card-name") || {}).textContent : null;
        deleteProject(del.dataset.del, name ? name.trim() : null);
        return;
      }
      const edit = e.target.closest("[data-edit]");
      if (edit) {
        e.stopPropagation();
        try {
          const res = await fetch(API + "/" + edit.dataset.edit);
          if (res.ok) {
            const { project } = await res.json();
            openEditor(project);
          }
        } catch (_) { /* ignore */ }
        return;
      }
      const open = e.target.closest("[data-open]");
      if (open) {
        // For now, just open the editor to view/edit
        try {
          const res = await fetch(API + "/" + open.dataset.open);
          if (res.ok) {
            const { project } = await res.json();
            openEditor(project);
          }
        } catch (_) { /* ignore */ }
      }
    });

    // Esc closes editor / category manager
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      const mgr = $("category-manager-overlay");
      if (mgr && !mgr.hidden) { closeCategoryManager(); return; }
      const overlay = $("project-editor-overlay");
      if (overlay && !overlay.hidden) closeEditor();
    });
  }

  window._projectsInit = function () {
    if (!inited) {
      try {
        bindOnce();
      } catch (e) {
        console.error("projects.js bind error:", e);
      }
      inited = true;
    }
    loadProjects();
  };

  // Auto-init if DOM already ready (fallback)
  if (document.readyState !== "loading") {
    window._projectsInit();
  } else {
    document.addEventListener("DOMContentLoaded", window._projectsInit);
  }
})();