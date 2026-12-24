import {
  $, $$, api, button, el, jsonBody, num, onAuthLost, option, rawFetch, sandboxFrame, setCsrf, setStatus, setToken,
} from "./common.js";
import { clearPreviewCache, initRules, loadRules, openExplain, ruleLabel, rulesAvailable, showRules } from "./rules.js";
import { loadAudit, openAuditWith, renderShell as renderAuditShell } from "./audit.js";

let state = {
  org: null,
  templates: [],
  employees: [],
  legal: [],
  assets: [],
  lastHtml: "",
  rulesEnabled: false, // 2c routes need SIGNOPS_ADMIN_TOKEN configured on the server
  peoplePage: 1,
};
let auditReady = false;

function activateTab(name, { load = true } = {}) {
  $$(".tab").forEach((btn) => btn.classList.toggle("active", btn.dataset.tab === name));
  $$(".panel").forEach((panel) => panel.classList.toggle("active", panel.id === `panel-${name}`));
  if (!load || !state.org) return;
  if (name === "rules") showRules();
  if (name === "audit") {
    if (!auditReady) {
      renderAuditShell();
      auditReady = true;
    }
    loadAudit();
  }
}

$$(".tab").forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.tab));
});

initRules({
  getTemplates: () => state.templates,
  getEmployees: () => state.employees,
  reloadEmployees: async () => {
    state.employees = await api("/api/employees");
    renderEmployees();
  },
  activateTab,
  openAudit: ({ category, planId }) => {
    auditReady = true;
    activateTab("audit", { load: false });
    openAuditWith({ category, planId }); // renders the filters preset to this plan, then loads
  },
  onRulesChanged: async (server) => {
    // An applied plan can change the org default; keep the Template tab and labels in step.
    // Only the picker and the default checkbox are redrawn: unsaved edits in the form stay.
    try {
      const current = state.templates.find((t) => t.is_default)?.id ?? null;
      if (server && server.default_template_id !== current) {
        state.templates = await api("/api/templates");
        const editing = Number($("#templateForm").id.value) || null;
        const tpl = state.templates.find((t) => t.id === editing) || null;
        renderTemplatePicker(editing);
        if (!editing) $("#templatePicker").value = ""; // a new, unsaved template stays selected as new
        setDefaultControls(tpl, { keepChoice: true });
        renderRollout();
        renderPeopleFilters();
      }
    } catch (err) {
      setStatus(`Couldn't refresh templates: ${err.message}. Reload to see the new org default.`, "err");
    } finally {
      renderEmployees();
    }
  },
});

// 401/403 anywhere: the token or IT sign-in session is missing, wrong or expired. Drafts stay in memory.
onAuthLost(() => {
  if (!state.adminRequired) return;
  setToken("");
  setCsrf("");
  if (state.sso) {
    $("#whoami").hidden = true;
    $("#signinBox").hidden = false;
    if (state.tokenAccepted) $("#authForm").hidden = false;
    setStatus("Your session ended. Sign in again (unsaved edits stay in this tab until you leave it).", "err");
    return;
  }
  $("#authForm").hidden = false;
  setStatus("Admin token required. Unlock to manage assignment rules.", "err");
});

function fillOrgForm(org) {
  const form = $("#orgForm");
  form.name.value = org.name || "";
  form.website_url.value = org.website_url || "";
  form.primary_color.value = org.primary_color || "#0B3D2E";
  form.accent_color.value = org.accent_color || "#C45C26";
  form.font_stack.value = org.font_stack || "Arial, Helvetica, sans-serif";
}

// ---- template editor: default is an explicit choice ----------------------------------------

function renderTemplatePicker(selectedId) {
  const sel = $("#templatePicker");
  sel.replaceChildren();
  for (const t of state.templates) {
    sel.append(option(t.id, `${t.name}${t.is_default ? " (org default)" : ""}`, t.id === selectedId));
  }
}

function fillTemplateForm(tpl) {
  const form = $("#templateForm");
  const isNew = !tpl;
  form.id.value = isNew ? "" : tpl.id;
  form.name.value = isNew ? "" : tpl.name || "";
  form.cta_label.value = isNew ? "" : tpl.cta_label || "";
  form.cta_url.value = isNew ? "" : tpl.cta_url || "";
  form.show_logo.checked = isNew ? true : !!tpl.show_logo;
  form.show_photo.checked = isNew ? false : !!tpl.show_photo;
  form.social_website.checked = isNew ? true : !!tpl.social_website;
  form.social_linkedin.checked = isNew ? true : !!tpl.social_linkedin;
  form.social_x.checked = isNew ? false : !!tpl.social_x;
  form.locked.checked = isNew ? true : tpl.locked !== false;
  setDefaultControls(tpl);
  if (!isNew) renderTemplatePicker(tpl.id);
}

// Only the "org default" checkbox and its help text. Used on its own after an applied plan moves
// the default, so unsaved edits to the other fields are never overwritten.
function setDefaultControls(tpl, { keepChoice = false } = {}) {
  const form = $("#templateForm");
  const isDefault = !!tpl && tpl.is_default;
  const wasLocked = form.is_default.disabled;
  form.is_default.checked = isDefault || (keepChoice && !wasLocked && form.is_default.checked);
  form.is_default.disabled = isDefault; // un-defaulting happens by making another template the default
  $("#defaultHelp").textContent = isDefault
    ? "This is the org default: the template for everyone no rule or override matches. To change it with a reviewed preview, use Assignment rules › Org default › Change."
    : "The org default is the template for everyone no rule or override matches. Making this template the default changes nobody's stored template: people on the old default show as pending drift on Assignment rules until you review and apply.";
}

$("#templatePicker").addEventListener("change", (e) => {
  fillTemplateForm(state.templates.find((t) => t.id === Number(e.target.value)));
});
$("#newTemplate").addEventListener("click", () => {
  $("#templatePicker").value = "";
  fillTemplateForm(null);
  $("#templateForm").name.focus();
});

$("#templateForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const id = form.id.value;
  const body = {
    name: form.name.value,
    cta_label: form.cta_label.value,
    cta_url: form.cta_url.value,
    show_photo: form.show_photo.checked,
    show_logo: form.show_logo.checked,
    social_website: form.social_website.checked,
    social_linkedin: form.social_linkedin.checked,
    social_x: form.social_x.checked,
    locked: form.locked.checked,
  };
  const makeDefault = form.is_default.checked && !form.is_default.disabled;
  if (makeDefault) body.is_default = true; // only when IT ticked it; never implied by saving
  try {
    const saved = id
      ? await api(`/api/templates/${id}`, jsonBody("PATCH", body))
      : await api("/api/templates", jsonBody("POST", { ...body, is_default: makeDefault }));
    state.templates = await api("/api/templates");
    clearPreviewCache();
    fillTemplateForm(state.templates.find((t) => t.id === saved.id));
    renderRollout();
    renderPeopleFilters();
    setStatus(makeDefault
      ? "Template saved and set as the org default. Nobody's stored template changed; review pending drift on Assignment rules."
      : "Template saved. Layout remains IT-locked.", "ok");
    if (state.rulesEnabled) loadRules();
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// ---- legal, people, assets, rollout -------------------------------------------------------

function renderLegal() {
  const root = $("#legalHistory");
  if (!state.legal.length) {
    root.replaceChildren(el("p", "No legal versions yet.", "empty"));
    return;
  }
  root.replaceChildren();
  for (const n of state.legal) {
    const card = el("article", "", "card");
    card.append(el("strong", `${n.title} · v${n.version}${n.is_active ? " (active)" : ""}`));
    card.append(el("div", `Marker: ${n.dedup_marker} · external=${n.apply_external} · internal=${n.apply_internal}`, "meta"));
    card.append(sandboxFrame(n.body_html, `Legal notice v${n.version} preview`, "sandbox-frame legal-frame"));
    root.append(card);
  }
  const active = state.legal.find((n) => n.is_active) || state.legal[0];
  if (active) {
    const form = $("#legalForm");
    form.title.value = active.title;
    form.body_html.value = active.body_html;
    form.dedup_marker.value = active.dedup_marker;
    form.apply_external.checked = active.apply_external;
    form.apply_internal.checked = active.apply_internal;
  }
}

const PEOPLE_PAGE = 100;
const fullName = (emp) => [emp.first_name, emp.last_name].filter(Boolean).join(" ") || emp.display_name || "—";
const defaultTemplate = () => state.templates.find((t) => t.is_default) || null;

function assignedByLabel(emp) {
  switch (emp.template_source) {
    case "override": return "Override";
    case "legacy": return "Legacy pin";
    case "rule": return ruleLabel(emp.template_rule_id);
    default: return "Default";
  }
}

function templateLabel(emp) {
  if (emp.template_id === null || emp.template_id === undefined) {
    const d = defaultTemplate();
    return d ? `Org default (${d.name})` : "No template";
  }
  const t = state.templates.find((x) => x.id === emp.template_id);
  return t ? t.name : `Template #${emp.template_id}`;
}

function renderPeopleFilters() {
  const sel = $("#peopleFilters").template;
  const cur = sel.value;
  sel.replaceChildren(option("", "Any"));
  for (const t of state.templates) sel.append(option(t.id, t.name, String(t.id) === cur));
}

function filteredPeople() {
  const f = $("#peopleFilters");
  const q = f.q.value.trim().toLowerCase();
  const assigned = f.assigned.value;
  const tpl = f.template.value;
  const dflt = defaultTemplate();
  return state.employees.filter((emp) => {
    if (q && !`${fullName(emp)} ${emp.email}`.toLowerCase().includes(q)) return false;
    if (assigned && (emp.template_source || "default") !== assigned) return false;
    if (tpl) {
      const effective = emp.template_id ?? dflt?.id;
      if (String(effective) !== tpl) return false;
    }
    return true;
  });
}

function renderEmployees() {
  const tbody = $("#employeeTable tbody");
  const empty = $("#peopleEmpty");
  const select = $("#previewEmployee");
  const keepPreview = select.value;
  select.replaceChildren();
  for (const emp of state.employees) {
    select.append(option(emp.id, `${fullName(emp)} <${emp.email}>`, String(emp.id) === keepPreview));
  }
  const rows = filteredPeople();
  const pages = Math.max(1, Math.ceil(rows.length / PEOPLE_PAGE));
  state.peoplePage = Math.min(state.peoplePage, pages);
  const start = (state.peoplePage - 1) * PEOPLE_PAGE;
  tbody.replaceChildren();
  for (const emp of rows.slice(start, start + PEOPLE_PAGE)) {
    const tr = el("tr", "", emp.active === false ? "dimmed" : "");
    tr.append(el("td", fullName(emp)), el("td", emp.email), el("td", emp.job_title || ""), el("td", emp.department || ""));
    tr.append(el("td", templateLabel(emp)));
    tr.append(el("td", `${assignedByLabel(emp)}${emp.active === false ? " · Inactive" : ""}`));
    const actions = el("td", "", "actions");
    if (state.rulesEnabled && rulesAvailable()) {
      actions.append(button("Why?", "btn ghost small", (e) => openExplain(emp.id, e.currentTarget), {
        "aria-label": `Why this template for ${emp.email}?`,
      }));
    }
    actions.append(button("Preview", "btn ghost small", () => {
      select.value = String(emp.id);
      activateTab("preview");
      refreshPreview();
    }, { "aria-label": `Preview signature for ${emp.email}` }));
    tr.append(actions);
    tbody.append(tr);
  }
  if (!state.employees.length) {
    empty.textContent = "No employees yet. Import a CSV to populate the roster.";
    empty.hidden = false;
  } else {
    empty.textContent = "No people match these filters.";
    empty.hidden = rows.length > 0;
  }
  $("#peopleCount").textContent = state.employees.length
    ? `${num(rows.length)} of ${num(state.employees.length)} people` : "";
  const pager = $("#peoplePager");
  pager.replaceChildren();
  if (pages > 1) {
    const prev = button("Previous", "btn ghost small", () => { state.peoplePage -= 1; renderEmployees(); });
    const next = button("Next", "btn ghost small", () => { state.peoplePage += 1; renderEmployees(); });
    prev.disabled = state.peoplePage <= 1;
    next.disabled = state.peoplePage >= pages;
    pager.append(prev, el("span", `Page ${state.peoplePage} of ${pages}`, "meta"), next);
  }
}

$("#peopleFilters").addEventListener("submit", (e) => e.preventDefault());
$("#peopleFilters").addEventListener("input", () => {
  state.peoplePage = 1;
  renderEmployees();
});

function renderAssets() {
  const root = $("#assetList");
  root.replaceChildren();
  if (!state.assets.length) {
    root.append(el("p", "No assets uploaded yet.", "empty"));
    return;
  }
  for (const a of state.assets) {
    const fig = el("figure", "", "asset");
    fig.append(el("img", "", "", { src: a.public_url, alt: a.filename }));
    const cap = el("figcaption", a.filename);
    cap.append(el("br"), el("span", a.provider));
    fig.append(cap);
    root.append(fig);
  }
}

function renderRollout() {
  const depts = [...new Set(state.employees.map((e) => e.department).filter(Boolean))].sort();
  $("#deptList").replaceChildren(...depts.map((d) => option(d, "")));
  const select = $("#assignTemplate");
  select.replaceChildren(...state.templates.map((t) => option(t.id, t.name, t.is_default)));
}

function renderProviders(p) {
  $("#providerBadges").replaceChildren(
    ...[`directory: ${p.directory}`, `assets: ${p.assets}`, `deploy: ${p.deploy}`].map((t) => el("span", t, "badge"))
  );
}


async function loadAll() {
  const [org, templates, employees, legal, assets, providers] = await Promise.all([
    api("/api/org"),
    api("/api/templates"),
    api("/api/employees"),
    api("/api/legal"),
    api("/api/assets"),
    api("/api/providers"),
  ]);
  state = { ...state, org, templates, employees, legal, assets };
  fillOrgForm(org);
  fillTemplateForm(templates.find((t) => t.is_default) || templates[0] || null);
  renderLegal();
  renderPeopleFilters();
  renderEmployees();
  renderAssets();
  renderRollout();
  renderProviders(providers);
  if (state.rulesEnabled) {
    await loadRules(); // People's "Assigned by" needs rule labels
    renderEmployees();
  }
  if (employees.length) {
    await refreshPreview();
  } else {
    $("#previewPane").replaceChildren(el("p", "Import employees to preview signatures.", "empty"));
  }
}

const jsonPost = (path, body, method = "POST") => api(path, jsonBody(method, body));

$("#orgForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  try {
    state.org = await jsonPost("/api/org", {
      name: form.name.value,
      website_url: form.website_url.value,
      primary_color: form.primary_color.value,
      accent_color: form.accent_color.value,
      font_stack: form.font_stack.value,
    }, "PATCH");
    clearPreviewCache();
    setStatus("Brand kit saved.", "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#legalForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  try {
    await jsonPost("/api/legal", {
      title: form.title.value,
      body_html: form.body_html.value,
      dedup_marker: form.dedup_marker.value,
      apply_external: form.apply_external.checked,
      apply_internal: form.apply_internal.checked,
    });
    state.legal = await api("/api/legal");
    state.templates = await api("/api/templates");
    clearPreviewCache();
    renderLegal();
    setStatus("Legal notice published. Templates updated to active version.", "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#csvForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const file = e.currentTarget.file.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const result = await api("/api/employees/import", { method: "POST", body: fd });
    state.employees = await api("/api/employees");
    renderEmployees();
    renderRollout();
    setStatus(
      `Imported via ${result.provider}: ${result.created} created, ${result.updated} updated` +
        (result.conflicts ? `, ${result.conflicts} skipped (managed by directory sync).` : "."),
      "ok"
    );
    if (state.employees.length) await refreshPreview();
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#assetForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const file = form.file.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    await api(`/api/assets?set_as_logo=${form.set_as_logo.checked}`, { method: "POST", body: fd });
    state.assets = await api("/api/assets");
    state.org = await api("/api/org");
    clearPreviewCache();
    renderAssets();
    setStatus("Asset stored through AssetProvider (local). Email-safe URL ready.", "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// Default image type from the URL's file extension. The admin's own choice wins once they pick
// one, and the server still checks it (PNG, JPEG, GIF or WebP only).
const URL_IMAGE_TYPES = { png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp" };

function imageTypeFromUrl(value) {
  let path;
  try {
    path = new URL(value).pathname;
  } catch {
    return "";
  }
  const name = path.split("/").pop() || "";
  const dot = name.lastIndexOf(".");
  const ext = dot >= 0 ? name.slice(dot + 1).toLowerCase() : "";
  return Object.hasOwn(URL_IMAGE_TYPES, ext) ? URL_IMAGE_TYPES[ext] : "";
}

{
  const form = $("#assetUrlForm");
  form.content_type.addEventListener("change", () => {
    form.content_type.dataset.chosen = "1";
  });
  form.public_url.addEventListener("input", () => {
    if (form.content_type.dataset.chosen) return;
    const inferred = imageTypeFromUrl(form.public_url.value.trim());
    if (inferred) form.content_type.value = inferred;
  });
}

$("#assetUrlForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  try {
    await jsonPost("/api/assets/url", {
      public_url: form.public_url.value,
      filename: form.filename.value,
      content_type: form.content_type.value,
      set_as_logo: form.set_as_logo.checked,
    });
    state.assets = await api("/api/assets");
    state.org = await api("/api/org");
    clearPreviewCache();
    renderAssets();
    setStatus("URL asset registered (provider=url). Use guest/public HTTPS only.", "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#assignForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const tpl = state.templates.find((t) => t.id === Number(form.template_id.value));
  try {
    const result = await jsonPost("/api/employees/assign-department", {
      department: form.department.value,
      template_id: Number(form.template_id.value),
    });
    state.employees = await api("/api/employees");
    renderEmployees();
    renderRollout();
    if (state.rulesEnabled) loadRules();
    setStatus(
      `Pinned ${tpl ? tpl.name : "the template"} as an override for ${result.updated} ${result.updated === 1 ? "person" : "people"} in ${result.department}.`,
      "ok"
    );
  } catch (err) {
    setStatus(err.message, "err");
  }
});

async function refreshPreview() {
  const id = $("#previewEmployee").value;
  if (!id) return;
  const includeLegal = $("#includeLegal").checked;
  try {
    const data = await api(`/api/employees/${id}/signature?include_legal=${includeLegal}`);
    state.lastHtml = data.html; // Absolute URLs for Copy HTML button
    // Use server-provided preview_html (rewritten, scoped to PUBLIC_BASE_URL) for iframe
    $("#previewPane").replaceChildren(sandboxFrame(data.preview_html, "Signature preview", "sandbox-frame signature-frame"));
    $("#htmlSource").textContent = data.html; // Show original absolute URLs in source view
  } catch (err) {
    setStatus(err.message, "err");
  }
}

$("#refreshPreview").addEventListener("click", refreshPreview);
$("#includeLegal").addEventListener("change", refreshPreview);
$("#previewEmployee").addEventListener("change", refreshPreview);

$("#copyHtml").addEventListener("click", async () => {
  if (!state.lastHtml) {
    setStatus("Nothing to copy yet.", "err");
    return;
  }
  await navigator.clipboard.writeText(state.lastHtml);
  setStatus("Signature HTML copied.", "ok");
});

$("#bulkExport").addEventListener("click", async () => {
  try {
    const data = await api("/api/export/all");
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "signops-signatures.json";
    a.click();
    URL.revokeObjectURL(url);
    setStatus(`Exported ${data.count} signatures.`, "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// IT sign-in (2e). Returns true when a session is live and the console has loaded.
async function startSignIn() {
  const config = await api("/auth/config");
  if (!config.ready) {
    setStatus("IT sign-in is misconfigured on this server. Check the server log.", "err");
    return false;
  }
  const res = await rawFetch("/auth/me");
  if (res.ok) {
    const me = await res.json();
    setCsrf(me.csrf_token);
    $("#whoamiName").textContent = `${me.email} · ${me.role === "admin" ? "Admin" : "Read-only"}`;
    $("#whoami").hidden = false;
    await loadAll();
    if (me.role !== "admin") setStatus("You have read-only access. Ask an IT admin if you need to make changes.");
    return true;
  }
  const buttons = $("#signinButtons");
  buttons.replaceChildren();
  for (const p of config.providers) {
    const link = el("a", `Sign in with ${p.label}`, "btn primary", { href: `/auth/login/${encodeURIComponent(p.id)}` });
    buttons.append(link, " ");
  }
  $("#signinBox").hidden = false;
  return false;
}

$("#signOutBtn").addEventListener("click", async () => {
  try {
    await api("/auth/logout", { method: "POST" });
  } catch {
    // the server ends the session either way once the CSRF check passes; reload to a clean state
  }
  setCsrf("");
  window.location.assign("/");
});

async function start() {
  const health = await api("/api/health");
  state.adminRequired = health.admin_required;
  state.sso = !!health.sso_enabled;
  state.tokenAccepted = health.admin_token_accepted !== false;
  state.rulesEnabled = !!health.admin_token_configured || state.sso;
  if (!health.admin_required) return loadAll();
  if (state.sso) {
    if (await startSignIn()) return;
    if (!state.tokenAccepted || !health.admin_token_configured) return;
  } else if (!health.admin_token_configured) {
    setStatus("SIGNOPS_ADMIN_TOKEN must be set on the server before this console can be used.", "err");
    return;
  }
  const form = $("#authForm");
  form.hidden = false;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    setToken(form.token.value);
    form.token.value = "";
    try {
      await loadAll();
      form.hidden = true;
      setStatus("Unlocked.", "ok");
      const active = $(".tab.active")?.dataset.tab;
      if (active === "audit") loadAudit();
    } catch (err) {
      setToken("");
      form.hidden = false;
      setStatus(err.status === 401 ? "That admin token was not accepted." : err.message, "err");
    }
  });
}

start().catch((err) => setStatus(err.message, "err"));
