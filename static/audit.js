// Audit log tab (screen 5). Details are raw key=value text from the server: textContent only.
import { $, api, button, debounce, download, el, fmtAudit, option, plural, setStatus } from "./common.js";

const LABELS = {
  rules_previewed: "Rules previewed",
  rules_applied: "Rules applied",
  rules_apply_refused: "Apply refused",
  template_assignment_changed: "Template changed",
  template_assignment_reason_changed: "Assignment reason changed",
  rule_assignment_on_join: "Joiner assigned by rules",
  rule_drift_detected: "Drift detected after sync",
  rule_drift_failed: "Drift check failed",
  template_default_filled: "Default filled",
  template_override_set: "Override set",
  template_override_cleared: "Override cleared",
  assign_by_department: "Department pin",
  employee_update: "Person edited",
  employee_active_changed: "Person activated/deactivated",
  shared_mailbox_flag_changed: "Shared mailbox flag changed",
  employee_linked_m365: "Employee linked to Microsoft 365",
  exchange_delegate_preview: "Exchange delegate preview",
  exchange_delegate_blocked: "Exchange delegate sync blocked",
  shared_mailbox_delegates_set: "Mailbox delegates set",
  directory_sync: "Directory sync",
  gmail_push_preview: "Gmail push previewed",
  gmail_signature_push: "Gmail signature push",
  template_create: "Template created",
  template_update: "Template updated",
  template_visual_save: "Visual template saved",
  template_detach_raw: "Detached to Raw HTML",
  template_restore_visual: "Restored Visual template",
  legal_create: "Legal notice published",
  org_update: "Brand kit updated",
  csv_import: "CSV imported",
  asset_upload: "Image uploaded",
  asset_url_register: "Image URL registered",
  brand_kit_create: "Brand kit created",
  brand_kit_update: "Brand kit edited",
  brand_kit_delete: "Brand kit deleted",
  employee_brand_kit: "Person's brand kit changed",
  bootstrap: "Workspace created",
};
const CATEGORIES = [
  ["all", "All"], ["rules", "Rules"], ["overrides", "Overrides"], ["gmail", "Gmail push"],
  ["directory", "Directory sync"], ["server_rule", "Server-side notice"], ["templates", "Templates"], ["other", "Other"],
];
const PER_USER = new Set(["template_assignment_changed", "template_assignment_reason_changed"]);
const REFUSAL = { stale: "stale", expired: "expired", confirm_mismatch: "confirm mismatch", already_used: "already used" };
const PAGE = 50;

const A = { category: "all", planId: "", q: "", rows: [], done: false, loading: false };

export const auditLabel = (action) => (Object.hasOwn(LABELS, action) ? LABELS[action] : action);
export const recentEvents = (rows, n) => rows.filter((e) => !PER_USER.has(e.action)).slice(0, n);

function params(extra = {}) {
  const p = new URLSearchParams();
  if (A.category && A.category !== "all") p.set("category", A.category);
  if (A.planId) p.set("plan_id", A.planId);
  if (A.q) p.set("q", A.q);
  for (const [k, v] of Object.entries(extra)) p.set(k, String(v));
  return p;
}

// Per-user rows are folded under their "Rules applied" row unless one plan is selected, so a
// page keeps fetching (200 at a time, bounded) until it has PAGE visible rows.
const folded = (e) => !A.planId && PER_USER.has(e.action) && e.plan_id;

async function fetchMore() {
  let visible = 0;
  for (let i = 0; i < 10 && visible < PAGE && !A.done; i += 1) {
    const before = A.rows.length ? { before_id: A.rows[A.rows.length - 1].id } : {};
    const batch = await api(`/api/audit?${params({ limit: 200, ...before })}`);
    A.rows.push(...batch);
    visible += batch.filter((e) => !folded(e)).length;
    if (batch.length < 200) A.done = true;
  }
}

export async function loadAudit({ reset = true } = {}) {
  if (A.loading) return;
  A.loading = true;
  if (reset) {
    A.rows = [];
    A.done = false;
    renderTable(true);
  }
  try {
    await fetchMore();
    renderTable(false);
  } catch (err) {
    if (err.status !== 401 && err.status !== 403) setStatus(`Couldn't load the audit log: ${err.message}.`, "err");
    renderTable(false);
  } finally {
    A.loading = false;
  }
}

export function openAuditWith({ category = "all", planId = "" } = {}) {
  A.category = category;
  A.planId = planId ? String(planId) : "";
  A.q = "";
  renderShell();
  loadAudit();
}

export function renderShell() {
  const root = $("#panel-audit");
  root.replaceChildren();
  root.append(el("h1", "Audit log"));
  root.append(el("p", "Every admin action, newest first. Details never contain signature HTML or tokens.", "lede"));
  const form = el("form", "", "inline-form", { id: "auditFilters", role: "search" });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    loadAudit();
  });
  const catLabel = el("label", "Filter");
  const cat = el("select", "", "", { name: "category" });
  for (const [v, t] of CATEGORIES) cat.append(option(v, t, v === A.category));
  catLabel.append(cat);
  // Plan # is only useful once a rules plan exists (opened from Assignment rules, or rules filter).
  const showPlan = !!A.planId || A.category === "rules";
  let planLabel = null;
  if (showPlan) {
    planLabel = el("label", "Rules plan #");
    planLabel.title = "Filter to one Assignment rules preview/apply plan. Leave blank for all rule events.";
    const plan = el("input", "", "", {
      name: "plan_id", inputmode: "numeric", size: "6", autocomplete: "off",
      placeholder: "optional", title: "Assignment rules plan id",
    });
    plan.value = A.planId;
    plan.addEventListener("input", debounce(() => {
      A.planId = plan.value.replace(/\D/g, "");
      loadAudit();
    }, 300));
    planLabel.append(plan);
  }
  const qLabel = el("label", "Search");
  const q = el("input", "", "", { name: "q", type: "search", placeholder: "Search email or detail…" });
  q.value = A.q;
  q.addEventListener("input", debounce(() => {
    A.q = q.value.trim();
    loadAudit();
  }, 300));
  qLabel.append(q);
  const exportBtn = button("Export CSV", "btn ghost", async () => {
    try {
      await download(`/api/audit.csv?${params()}`, "signops-audit.csv");
    } catch (err) {
      setStatus(`Couldn't export: ${err.message}.`, "err");
    }
  });
  cat.addEventListener("change", () => {
    A.category = cat.value;
    const needPlan = !!A.planId || A.category === "rules";
    if (needPlan !== showPlan) {
      renderShell();
      loadAudit();
      return;
    }
    loadAudit();
  });
  form.append(catLabel);
  if (planLabel) form.append(planLabel);
  form.append(qLabel, exportBtn);
  root.append(form);
  root.append(el("div", "", "", { id: "auditTable" }));
}

// Per-user changes in a rules_applied detail ("... changes=N reassignments=M ..."): the sum, in
// either order, or 0 unless both counts are there. Two simple patterns, not one with \d+ next to
// .* (no overlapping quantifiers); \b so a key like drift_changes= isn't read as changes=.
// Tested in tests/test_audit_js.py (node).
export function appliedChangeCount(detail) {
  const text = typeof detail === "string" ? detail : "";
  const c = /\bchanges=(\d+)/.exec(text);
  const r = /\breassignments=(\d+)/.exec(text);
  return c && r ? Number(c[1]) + Number(r[1]) : 0;
}

function detailCell(text, extra) {
  const td = el("td", "", "detail-cell");
  const full = text || "";
  if (extra) td.append(el("div", extra, "meta"));
  if (full.length <= 120) {
    td.append(document.createTextNode(full));
    return td;
  }
  const span = el("span", `${full.slice(0, 120)}…`);
  const toggle = button("▸", "btn ghost small", () => {
    const open = toggle.getAttribute("aria-expanded") === "true";
    span.textContent = open ? `${full.slice(0, 120)}…` : full;
    toggle.textContent = open ? "▸" : "▾";
    toggle.setAttribute("aria-expanded", String(!open));
  }, { "aria-expanded": "false", "aria-label": "Show full detail" });
  td.append(span, " ", toggle);
  return td;
}

function userChanges(planId, count) {
  const details = el("details");
  details.append(el("summary", `${plural(count, "user change")} · Show`));
  let loaded = false;
  let before = null;
  const list = el("div");
  const more = button("Load more", "btn ghost small", () => load());
  async function load() {
    const p = new URLSearchParams({ plan_id: String(planId), limit: "100" });
    if (before) p.set("before_id", String(before));
    try {
      const rows = (await api(`/api/audit?${p}`)).filter((e) => PER_USER.has(e.action));
      const wrap = el("div", "", "table-wrap");
      const table = el("table");
      const tb = el("tbody");
      for (const e of rows) {
        const tr = el("tr");
        tr.append(el("td", LABELS[e.action] || e.action, "", { title: e.action }), el("td", e.detail));
        tb.append(tr);
      }
      table.append(tb);
      wrap.append(table);
      list.append(wrap);
      if (rows.length) before = rows[rows.length - 1].id;
      more.hidden = rows.length < 100;
    } catch (err) {
      list.append(el("p", `Couldn't load: ${err.message}.`, "meta err-text"));
    }
  }
  details.addEventListener("toggle", () => {
    if (details.open && !loaded) {
      loaded = true;
      load();
    }
  });
  details.append(list, more);
  more.hidden = true;
  return details;
}

function renderTable(loading) {
  const root = $("#auditTable");
  if (!root) return;
  root.replaceChildren();
  if (loading) {
    root.append(el("p", "Loading audit events…", "empty"));
    return;
  }
  const rows = A.rows.filter((e) => !folded(e));
  if (!rows.length) {
    root.append(el("p", A.q ? `No events match "${A.q}".`
      : A.category === "rules" ? "No rule activity yet. Rule previews, applies and per-user changes appear here."
        : "No audit events yet.", "empty"));
    return;
  }
  const wrap = el("div", "", "table-wrap");
  const table = el("table", "", "", { id: "auditEvents" });
  const hr = el("tr");
  for (const h of ["Time", "Actor", "Action", "Detail"]) hr.append(el("th", h));
  const thead = el("thead");
  thead.append(hr);
  const tb = el("tbody");
  for (const e of rows) {
    const tr = el("tr");
    tr.append(el("td", fmtAudit(e.created_at)), el("td", e.actor));
    tr.append(el("td", LABELS[e.action] || e.action, "", { title: e.action }));
    let extra = "";
    if (e.action === "rules_apply_refused") {
      const m = /reason=(\w+)/.exec(e.detail || "");
      extra = `Refused: ${REFUSAL[m?.[1]] || m?.[1] || "unknown"}`;
    }
    const td = detailCell(e.detail, extra);
    if (e.action === "rules_applied" && e.plan_id && !A.planId) {
      const n = appliedChangeCount(e.detail);
      if (n) td.append(userChanges(e.plan_id, n));
    }
    tr.append(td);
    tb.append(tr);
  }
  table.append(thead, tb);
  wrap.append(table);
  root.append(wrap);
  if (!A.done) {
    const pager = el("div", "", "pager");
    pager.append(button("Load older", "btn ghost", () => loadAudit({ reset: false })));
    root.append(pager);
  }
}
