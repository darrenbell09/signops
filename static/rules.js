// Slice 2c console: Assignment rules (screens 1-4 of docs/phase2c-ux.md).
// Every name, email, group label and OU path comes from the directory: textContent only.
import {
  $, ApiError, announce, api, badge, button, debounce, download, el, fmt, fmtTime, jsonBody, num, option, parseTs, plural, sandboxFrame, setStatus,
} from "./common.js";

export const PUSH_LINE =
  "Applying rules changes the template stored for each licensed user. Mailboxes don't change until you export from Preview & export, pin on Rollout, or run a Gmail push.";
const SOURCE_NAME = { google: "Google Workspace", m365: "Microsoft 365", csv: "CSV" };
const DELETED_IN = { google: " (deleted in Google)", m365: " (deleted in Microsoft 365)" };
const MISSING_TIP =
  "This group no longer exists in the directory. The rule matches no one. Its users fall to the next rule after you review and apply.";
const ZERO_TIP = "No active licensed users in this group.";
const FLAG_LABEL = {
  multi_group: "Matched 2+ rules, won by priority",
  drift: "Directory change",
  no_ou: "Not in an OU",
  multi_ou: "In more than one OU (check the directory)",
};

let ctx = null;
const S = {
  loading: false,
  available: true,
  unavailableReason: "",
  server: null, // GET /api/rules
  groups: [], // GET /api/directory/groups
  dirStatus: null,
  draft: null, // client-side only (Darren): lost on reload, the browser warns first
  expanded: new Set(),
  expandedInit: false,
  ouFilter: "",
  versionWarning: false,
  discardConfirm: false,
  review: null,
  focusAfterRender: null,
};

export function initRules(context) {
  ctx = context;
  window.addEventListener("beforeunload", (event) => {
    if (draftChanges().count > 0) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
}

// Signing out discards the draft, so the unload guard must not keep the page open.
export function discardDraft() {
  S.draft = null;
}

// ---- helpers ----------------------------------------------------------------------------

const keyOf = (r) => `${r.kind}:${r.source}:${r.group_external_id}`;
const templates = () => ctx.getTemplates();
function tname(id) {
  if (id === null || id === undefined) return "No template";
  const t = templates().find((x) => x.id === id);
  return t ? t.name : `Template #${id}`;
}
function dirGroup(kind, source, ext) {
  return S.groups.find((g) => g.kind === kind && g.source === source && g.external_id === ext) || null;
}
function sources() {
  const configured = new Set((S.dirStatus?.providers || []).filter((p) => p.configured).map((p) => p.provider));
  const withGroups = new Set(S.groups.map((g) => g.source));
  const available = ["google", "m365"].filter((s) => configured.has(s) || withGroups.has(s));
  return { configured, withGroups, available };
}
// Studio: show OU rules if the Google provider is configured or the mirror holds any OU.
export function showOU() {
  return sources().configured.has("google") || S.groups.some((g) => g.kind === "orgunit");
}
function ouGroups() {
  return S.groups.filter((g) => g.kind === "orgunit" && g.source === "google");
}
function parentPath(p) {
  if (!p || p === "/") return null;
  const i = p.lastIndexOf("/");
  return i <= 0 ? "/" : p.slice(0, i);
}
function depthOf(p) {
  return p === "/" ? 0 : p.split("/").length - 1;
}
function comparePaths(a, b) {
  const x = a === "/" ? [] : a.split("/").slice(1);
  const y = b === "/" ? [] : b.split("/").slice(1);
  for (let i = 0; i < Math.min(x.length, y.length); i += 1) {
    if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
  }
  return x.length - y.length;
}
function ouLabel(path) {
  return path === "/" ? "All Google users (/)" : path;
}
function cap(s) {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}
function activeCount() {
  return ctx.getEmployees().filter((e) => e.active).length;
}

// ---- draft --------------------------------------------------------------------------------

function pick(r) {
  return {
    id: r.id, kind: r.kind, source: r.source, group_external_id: r.group_external_id, label: r.label,
    group_email: r.group_email || "", template_id: r.template_id, enabled: r.enabled,
    include_sub_ous: r.include_sub_ous, deleted: false,
  };
}
function draftFromServer(srv) {
  return {
    baseVersion: srv.rules_version,
    default_template_id: srv.default_template_id,
    groupRules: srv.group_rules.map(pick),
    ouRules: srv.ou_rules.map(pick),
  };
}

// Changed rule keys (added, edited, re-prioritised, deleted) plus the default.
export function draftChanges() {
  const out = { count: 0, keys: new Set(), defaultChanged: false };
  if (!S.draft || !S.server) return out;
  const srv = new Map([...S.server.group_rules, ...S.server.ou_rules].map((r) => [keyOf(r), r]));
  const live = [...S.draft.groupRules, ...S.draft.ouRules].filter((r) => !r.deleted);
  const liveKeys = new Set(live.map(keyOf));
  for (const r of live) {
    const o = srv.get(keyOf(r));
    if (!o || o.template_id !== r.template_id || o.enabled !== r.enabled ||
        (r.kind === "orgunit" && o.include_sub_ous !== r.include_sub_ous)) out.keys.add(keyOf(r));
  }
  for (const k of srv.keys()) if (!liveKeys.has(k)) out.keys.add(k);
  const srvOrder = S.server.group_rules.map(keyOf).filter((k) => liveKeys.has(k));
  const draftOrder = S.draft.groupRules.filter((r) => !r.deleted).map(keyOf).filter((k) => srv.has(k));
  srvOrder.forEach((k, i) => {
    if (draftOrder[i] !== k) out.keys.add(k);
  });
  out.defaultChanged = S.draft.default_template_id !== S.server.default_template_id;
  out.count = out.keys.size + (out.defaultChanged ? 1 : 0);
  return out;
}

function draftBody() {
  return {
    group_rules: S.draft.groupRules.filter((r) => !r.deleted).map((r) => ({
      source: r.source, group_external_id: r.group_external_id, template_id: r.template_id, enabled: r.enabled === true,
    })),
    // Both lists are always sent (PR #15 requires them) and the flags are real booleans.
    ou_rules: S.draft.ouRules.filter((r) => !r.deleted).map((r) => ({
      group_external_id: r.group_external_id, template_id: r.template_id,
      include_sub_ous: r.include_sub_ous === true, enabled: r.enabled === true,
    })),
    default_template_id: S.draft.default_template_id,
  };
}

// ---- loading ------------------------------------------------------------------------------

export async function loadRules() {
  S.loading = true;
  if (!S.server) renderOverview();
  try {
    const hadDraft = draftChanges().count > 0;
    const [srv, groups, dirStatus] = await Promise.all([
      api("/api/rules"), api("/api/directory/groups"), api("/api/directory/status"),
    ]);
    S.server = srv;
    S.groups = groups;
    S.dirStatus = dirStatus;
    S.available = true;
    if (!S.draft || !hadDraft) S.draft = draftFromServer(srv);
    if (!S.expandedInit) {
      for (const g of ouGroups()) if (depthOf(g.name) <= 1) S.expanded.add(g.name);
      S.expandedInit = true;
    }
  } catch (err) {
    if (err instanceof ApiError && err.status === 503) {
      S.available = false;
      S.unavailableReason = err.message;
    } else if (!(err instanceof ApiError && (err.status === 401 || err.status === 403))) {
      setStatus(`Couldn't load assignment rules: ${err.message}.`, "err", { label: "Retry", onClick: () => loadRules() });
    }
  } finally {
    S.loading = false;
    if (!S.review) renderOverview();
    ctx.onRulesChanged?.(S.server);
  }
}

// For the People table: "Rule: Sales leadership", "Rule: /Sales", "Rule #12 (deleted)".
export function ruleLabel(ruleId) {
  if (!S.server) return `Rule #${ruleId}`;
  const r = [...S.server.group_rules, ...S.server.ou_rules].find((x) => x.id === ruleId);
  if (!r) return `Rule #${ruleId} (deleted)`;
  return `Rule: ${r.label || r.group_external_id}${r.missing ? " (missing)" : ""}`;
}
export function rulesSnapshot() {
  return { rules: S.server, dirStatus: S.dirStatus };
}
export function rulesAvailable() {
  return S.available;
}

// ---- screen 1: overview --------------------------------------------------------------------

function loadingTable(text) {
  const wrap = el("div", "", "table-wrap");
  wrap.append(el("p", text, "empty", { style: "margin:12px 14px" }));
  return wrap;
}

function renderOverview() {
  const root = $("#rulesOverview");
  root.hidden = false;
  $("#rulesReview").hidden = true;
  root.replaceChildren();
  const ou = showOU();
  root.append(el("h1", "Assignment rules"));
  root.append(el("p", ou
    ? "Which signature template each licensed user gets. First match wins: override > group rule > OU rule > org default."
    : "Which signature template each licensed user gets. First match wins: override > group rule > org default.", "lede"));
  root.append(el("p", PUSH_LINE, "push-line"));
  if (!S.available) {
    root.append(el("p", `Assignment rules need the admin token on this install. ${S.unavailableReason}`, "status err"));
    return;
  }
  if (!S.server) {
    root.append(el("h2", "Group rules"), loadingTable("Loading rules…"));
    root.append(el("h2", "Org default"), loadingTable("Loading rules…"));
    return;
  }
  root.append(renderBanners());
  root.append(renderGroupSection());
  if (ou) root.append(renderOuSection());
  root.append(renderDefaultSection());
  if (S.focusAfterRender) {
    const target = root.querySelector(`[data-focus="${CSS.escape(S.focusAfterRender)}"]`);
    S.focusAfterRender = null;
    target?.focus();
  }
}

function banner(label, text, kind = "status") {
  const box = el("div", "", kind, { role: "region", "aria-label": label });
  box.append(document.createTextNode(text));
  return box;
}

function renderBanners() {
  const wrap = el("div");
  const changes = draftChanges();
  const drift = S.server.drift;
  if (drift) {
    const when = drift.detected_at ? `Directory sync on ${fmt(drift.detected_at)}` : "Pending drift";
    let text = `${when}: ${plural(drift.changes, "licensed user")} would change`;
    if (drift.orphaned) {
      text += drift.orphaned === 1
        ? ", 1 rule points at a group or OU that no longer exists"
        : `, ${drift.orphaned} rules point at groups or OUs that no longer exist`;
    }
    if (drift.reassignments) text += `, ${plural(drift.reassignments, "user")} would keep their template with a new reason`;
    text += ".";
    if (changes.count) text += " Your draft review will include these.";
    const box = banner("Pending drift", text, "status warn");
    box.append(button("Review drift", "btn", () => startReview("drift")));
    wrap.append(box);
  }
  if (S.server.legacy_pinned) {
    const n = S.server.legacy_pinned;
    const box = banner("Legacy pins", `${plural(n, "licensed user")} ${n === 1 ? "is" : "are"} pinned to the template they had before assignment rules (legacy pin). Rules don't move them until you release the pins.`);
    box.append(button("Review releasing legacy pins", "btn", () => startReview("release_legacy")));
    wrap.append(box);
  }
  if (S.versionWarning) {
    const box = banner("Rules changed", "Rules were changed by another apply since you started this draft. Reviewing will replace them with your draft.", "status err");
    box.setAttribute("role", "alert");
    const actions = el("div", "", "actions");
    actions.append(
      button("Discard draft and reload", "btn", () => {
        S.versionWarning = false;
        S.draft = null;
        loadRules();
      }),
      button("Review my draft anyway", "btn primary", () => {
        S.versionWarning = false;
        S.draft.baseVersion = S.server.rules_version;
        startReview("rules");
      }),
    );
    box.append(actions);
    wrap.append(box);
  }
  if (changes.count) {
    if (S.discardConfirm) {
      const box = banner("Draft", `Discard ${plural(changes.count, "draft change")}?`, "status draft-bar");
      box.append(
        button("Discard", "btn", () => {
          S.discardConfirm = false;
          S.draft = draftFromServer(S.server);
          setStatus("Draft discarded.", "ok");
          renderOverview();
        }),
        button("Keep editing", "btn", () => {
          S.discardConfirm = false;
          renderOverview();
        }),
      );
      wrap.append(box);
    } else {
      const box = banner("Draft", `Draft: ${plural(changes.count, "rule change")}, not applied.`, "status draft-bar");
      if (S.draft.default_template_id === null) {
        // PR #15: rule edits are refused (default_required) while the org has no default template.
        box.append(el("p", "Pick an org default template first: rule changes can't be applied without one.", "err-text"));
        box.append(button("Choose org default", "btn primary", (e) => openRuleDialog("default", {}, e.currentTarget)));
      }
      box.append(
        button("Discard draft", "btn", () => {
          S.discardConfirm = true;
          renderOverview();
        }),
        button("Review changes ▸", "btn primary", () => startReview("rules"), { "data-focus": "review" }),
      );
      wrap.append(box);
    }
  }
  return wrap;
}

function statusWord(r, changedKeys, dg) {
  if (r.deleted) return ["Will be deleted", ""];
  if (changedKeys.has(keyOf(r)) && r.id === null) return ["Draft", ""];
  if (!dg) return ["Missing", MISSING_TIP];
  if (!sources().available.includes(r.source)) return ["Source not synced", "This directory is no longer synced."];
  if (changedKeys.has(keyOf(r))) return ["Draft", ""];
  if (!r.enabled) return ["Disabled", "Disabled rules are kept but match no one."];
  if (!dg.member_count) return ["0 members", ZERO_TIP];
  return ["Enabled", ""];
}

function renderGroupSection() {
  const sec = el("section", "", "", { "aria-labelledby": "groupRulesTitle" });
  const head = el("div", "", "section-head");
  head.append(el("h2", "Group rules", "", { id: "groupRulesTitle" }));
  const add = button("+ Add group rule", "btn ghost", (e) => openRuleDialog("new-group", {}, e.currentTarget),
    { "data-focus": "add-group" });
  if (!S.groups.some((g) => g.kind === "group")) {
    add.disabled = true;
    add.title = "No groups yet. Run a directory sync to list groups and OUs.";
  }
  head.append(add);
  sec.append(head);
  sec.append(el("p", "Highest priority wins when a user is in more than one group.", "meta"));
  const rules = S.draft.groupRules;
  if (!S.groups.length && !rules.length) {
    const empty = el("div", "", "empty-panel");
    empty.append(el("p", "No group rules yet. Everyone gets the org default unless they have an override.", "empty"));
    empty.append(el("p", "Run a directory sync to list groups and OUs, then add a rule.", "meta"));
    empty.append(el("a", "Directory sync", "btn", { href: "/#sync" }));
    sec.append(empty);
    return sec;
  }
  if (!S.groups.length) {
    const p = el("p", "No groups yet. Run a directory sync to list groups and OUs. ", "empty");
    p.append(el("a", "Directory sync", "btn", { href: "/#sync" }));
    sec.append(p);
  }
  if (!rules.length) {
    sec.append(el("p", "No group rules. Everyone gets the org default unless they have an override.", "empty"));
    return sec;
  }
  const { keys } = draftChanges();
  const srvByKey = new Map(S.server.group_rules.map((r) => [keyOf(r), r]));
  const live = rules.filter((r) => !r.deleted);
  const wrap = el("div", "", "table-wrap tall");
  const table = el("table", "", "", { id: "groupRulesTable" });
  const thead = el("thead");
  const hr = el("tr");
  for (const h of ["#", "", "Source", "Group", "Template", "Members", "Governs", "Status", ""]) hr.append(el("th", h));
  hr.children[1].append(el("span", "Reorder", "sr-only"));
  thead.append(hr);
  const tbody = el("tbody");
  rules.forEach((r, idx) => {
    const dg = dirGroup("group", r.source, r.group_external_id);
    const pos = live.indexOf(r);
    const label = r.label || r.group_external_id;
    const tr = el("tr", "", r.deleted ? "will-delete" : "");
    tr.dataset.index = String(idx);
    tr.append(el("td", r.deleted ? "—" : `${pos + 1}${keys.has(keyOf(r)) ? "*" : ""}`));
    const handle = el("td", "", "handle");
    if (!r.deleted) {
      tr.draggable = true;
      handle.append(el("span", "⠿", "drag", { "aria-hidden": "true", title: "Drag to reorder" }));
      const up = button("▲", "btn ghost small", () => moveRule(r, -1), {
        "aria-label": `Move ${label} up`, "data-focus": `${keyOf(r)}:up`,
      });
      const down = button("▼", "btn ghost small", () => moveRule(r, 1), {
        "aria-label": `Move ${label} down`, "data-focus": `${keyOf(r)}:down`,
      });
      up.disabled = pos === 0;
      down.disabled = pos === live.length - 1;
      handle.append(up, down);
    }
    tr.append(handle);
    const src = el("td");
    src.append(badge(r.source));
    tr.append(src);
    const g = el("td");
    g.append(el("div", label + (dg ? "" : DELETED_IN[r.source] || " (deleted)")));
    const email = dg ? dg.email : r.group_email;
    if (email) g.append(el("div", email, "meta"));
    tr.append(g);
    tr.append(el("td", tname(r.template_id)));
    tr.append(el("td", dg ? num(dg.member_count) : "—"));
    const srv = srvByKey.get(keyOf(r));
    // Governs = users whose stored assignment names this rule; projected counts only exist after a preview.
    tr.append(el("td", srv && r.id !== null ? num(srv.governs) : "—"));
    const [word, tip] = statusWord(r, keys, dg);
    tr.append(el("td", word, "", tip ? { title: tip } : {}));
    const act = el("td");
    if (r.deleted) {
      act.append(button("Restore", "btn ghost small", () => {
        r.deleted = false;
        S.focusAfterRender = `edit:${keyOf(r)}`;
        renderOverview();
      }, { "data-focus": `edit:${keyOf(r)}`, "aria-label": `Restore rule ${label}` }));
    } else {
      act.append(button(dg ? "Edit" : "Fix", "btn ghost small",
        (e) => openRuleDialog(dg ? "edit" : "fix", { rule: r }, e.currentTarget),
        { "data-focus": `edit:${keyOf(r)}`, "aria-label": `${dg ? "Edit" : "Fix"} rule ${label}` }));
    }
    tr.append(act);
    tbody.append(tr);
  });
  wireDrag(tbody);
  table.append(thead, tbody);
  wrap.append(table);
  sec.append(wrap);
  return sec;
}

function moveRule(rule, delta) {
  const arr = S.draft.groupRules;
  const live = arr.filter((r) => !r.deleted);
  const pos = live.indexOf(rule);
  const target = live[pos + delta];
  if (!target) return;
  const a = arr.indexOf(rule);
  const b = arr.indexOf(target);
  [arr[a], arr[b]] = [arr[b], arr[a]];
  const newPos = arr.filter((r) => !r.deleted).indexOf(rule) + 1;
  announce(`${rule.label || rule.group_external_id} moved to priority ${newPos} of ${live.length}.`);
  // Keep focus on the same button; at an end (now disabled) use the other one.
  const atEdge = (delta < 0 && newPos === 1) || (delta > 0 && newPos === live.length);
  const dir = delta < 0 ? "up" : "down";
  S.focusAfterRender = `${keyOf(rule)}:${atEdge ? (dir === "up" ? "down" : "up") : dir}`;
  renderOverview();
}

function wireDrag(tbody) {
  let from = null;
  const clear = () => tbody.querySelectorAll(".drop-target").forEach((x) => x.classList.remove("drop-target"));
  tbody.addEventListener("dragstart", (e) => {
    const tr = e.target.closest("tr");
    if (!tr) return;
    from = Number(tr.dataset.index);
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", String(from));
  });
  tbody.addEventListener("dragover", (e) => {
    const tr = e.target.closest("tr");
    if (from === null || !tr) return;
    e.preventDefault();
    clear();
    tr.classList.add("drop-target");
  });
  tbody.addEventListener("drop", (e) => {
    const tr = e.target.closest("tr");
    if (from === null || !tr) return;
    e.preventDefault();
    const to = Number(tr.dataset.index);
    const arr = S.draft.groupRules;
    const [moved] = arr.splice(from, 1);
    arr.splice(to, 0, moved);
    from = null;
    const live = arr.filter((r) => !r.deleted);
    announce(`${moved.label || moved.group_external_id} moved to priority ${live.indexOf(moved) + 1} of ${live.length}.`);
    renderOverview();
  });
  tbody.addEventListener("dragend", () => {
    from = null;
    clear();
  });
}

// Effective template for a user placed directly in this OU (OU rules + default only), from the
// draft, with the backend's walk: exact path segments; a disabled rule, or include_sub_ous=false
// on an ancestor, is skipped and the walk continues.
function effectiveFor(path) {
  const byPath = new Map();
  const ous = ouGroups();
  for (const r of S.draft.ouRules) {
    if (r.deleted || !r.enabled) continue;
    const g = ous.find((x) => x.external_id === r.group_external_id);
    if (g) byPath.set(g.name, r);
  }
  let p = path;
  let self = true;
  while (p) {
    const r = byPath.get(p);
    if (r && (self || r.include_sub_ous)) return { tid: r.template_id, from: self ? null : p };
    self = false;
    p = parentPath(p);
  }
  return { tid: S.draft.default_template_id, from: "default" };
}

function renderOuSection() {
  const sec = el("section", "", "", { "aria-labelledby": "ouRulesTitle" });
  const head = el("div", "", "section-head");
  head.append(el("h2", "OU rules (Google Workspace)", "", { id: "ouRulesTitle" }));
  const tools = el("div", "", "tools");
  const filter = el("input", "", "", { type: "search", placeholder: "Filter OUs…", "aria-label": "Filter OUs", id: "ouFilter" });
  filter.value = S.ouFilter;
  filter.addEventListener("input", debounce(() => {
    S.ouFilter = filter.value;
    const pos = filter.selectionStart;
    renderOverview();
    const again = $("#ouFilter");
    again?.focus();
    again?.setSelectionRange(pos, pos);
  }, 150));
  const ous = ouGroups().slice().sort((a, b) => comparePaths(a.name, b.name));
  const parents = new Set(ous.map((g) => parentPath(g.name)).filter(Boolean));
  const allOpen = ous.filter((g) => parents.has(g.name)).every((g) => S.expanded.has(g.name));
  tools.append(filter, button(allOpen ? "Collapse all" : "Expand all", "btn ghost", () => {
    if (allOpen) S.expanded = new Set(["/"]);
    else ous.forEach((g) => S.expanded.add(g.name));
    renderOverview();
  }));
  head.append(tools);
  sec.append(head);
  const mixed = sources().available.includes("m365");
  sec.append(el("p", `Nearest OU with a rule wins. Group rules beat OU rules.${mixed ? " M365 users never match OU rules." : ""}`, "meta"));
  if (!ous.length && !S.draft.ouRules.length) {
    sec.append(el("p", "No OUs synced yet. Run a Google Workspace directory sync to list them.", "empty"));
    return sec;
  }
  const { keys } = draftChanges();
  const q = S.ouFilter.trim().toLowerCase();
  const paths = new Set(ous.map((g) => g.name));
  let visible = null;
  if (q) {
    visible = new Set();
    for (const g of ous) {
      if (!g.name.toLowerCase().includes(q)) continue;
      for (let p = g.name; p; p = parentPath(p)) visible.add(p);
    }
  }
  const isShown = (path) => {
    if (visible) return visible.has(path);
    for (let p = parentPath(path); p; p = parentPath(p)) {
      if (paths.has(p) && !S.expanded.has(p)) return false;
    }
    return true;
  };
  const wrap = el("div", "", "table-wrap tall");
  const table = el("table", "", "", { id: "ouRulesTable" });
  const hr = el("tr");
  for (const h of ["OU", "Users here", "Rule", "Sub-OUs", "Effective", ""]) hr.append(el("th", h));
  const thead = el("thead");
  thead.append(hr);
  const tbody = el("tbody");
  let shown = 0;
  for (const g of ous) {
    if (!isShown(g.name)) continue;
    shown += 1;
    const rule = S.draft.ouRules.find((r) => r.group_external_id === g.external_id) || null;
    const tr = el("tr", "", rule?.deleted ? "will-delete" : "");
    const cell = el("td");
    cell.style.paddingLeft = `${14 + depthOf(g.name) * 18}px`;
    if (parents.has(g.name)) {
      const open = visible ? true : S.expanded.has(g.name);
      cell.append(button(open ? "▾" : "▸", "tree-toggle", () => {
        if (S.expanded.has(g.name)) S.expanded.delete(g.name);
        else S.expanded.add(g.name);
        S.focusAfterRender = `tree:${g.name}`;
        renderOverview();
      }, { "aria-expanded": String(open), "aria-label": `${open ? "Collapse" : "Expand"} ${g.name}`, "data-focus": `tree:${g.name}` }));
    } else {
      cell.append(el("span", "", "tree-spacer"));
    }
    cell.append(document.createTextNode(ouLabel(g.name)));
    tr.append(cell, el("td", num(g.member_count)));
    if (rule) {
      const [word] = statusWord(rule, keys, g);
      const rc = el("td", tname(rule.template_id));
      if (word !== "Enabled") rc.append(el("div", word, "meta"));
      tr.append(rc, el("td", rule.include_sub_ous ? "Inherit" : "This OU only"));
    } else {
      tr.append(el("td", "—"), el("td", ""));
    }
    const eff = effectiveFor(g.name);
    tr.append(el("td", eff.from === null ? tname(eff.tid)
      : eff.from === "default" ? `${tname(eff.tid)} (org default)` : `${tname(eff.tid)} (from ${eff.from})`));
    const act = el("td");
    if (rule?.deleted) {
      act.append(button("Restore", "btn ghost small", () => {
        rule.deleted = false;
        renderOverview();
      }, { "data-focus": `edit:${keyOf(rule)}`, "aria-label": `Restore OU rule on ${g.name}` }));
    } else if (rule) {
      act.append(button("Edit", "btn ghost small", (e) => openRuleDialog("edit", { rule }, e.currentTarget),
        { "data-focus": `edit:${keyOf(rule)}`, "aria-label": `Edit OU rule on ${g.name}` }));
    } else {
      act.append(button("Add rule", "btn ghost small", (e) => openRuleDialog("new-ou", { ou: g }, e.currentTarget),
        { "data-focus": `add:${g.external_id}`, "aria-label": `Add OU rule on ${g.name}` }));
    }
    tr.append(act);
    tbody.append(tr);
  }
  // OU rules whose OU is gone from the mirror.
  for (const rule of S.draft.ouRules) {
    if (ous.some((g) => g.external_id === rule.group_external_id)) continue;
    shown += 1;
    const tr = el("tr", "", rule.deleted ? "will-delete" : "");
    tr.append(el("td", `${rule.label || rule.group_external_id}${DELETED_IN.google}`), el("td", "—"));
    const rc = el("td", tname(rule.template_id));
    rc.append(el("div", rule.deleted ? "Will be deleted" : "Missing", "meta", { title: MISSING_TIP }));
    tr.append(rc, el("td", rule.include_sub_ous ? "Inherit" : "This OU only"), el("td", "—"));
    const act = el("td");
    act.append(rule.deleted
      ? button("Restore", "btn ghost small", () => {
        rule.deleted = false;
        renderOverview();
      })
      : button("Fix", "btn ghost small", (e) => openRuleDialog("fix", { rule }, e.currentTarget),
        { "data-focus": `edit:${keyOf(rule)}` }));
    tr.append(act);
    tbody.append(tr);
  }
  table.append(thead, tbody);
  wrap.append(table);
  sec.append(wrap);
  if (!shown && q) sec.append(el("p", `No OUs match "${S.ouFilter}".`, "empty"));
  return sec;
}

function renderDefaultSection() {
  const sec = el("section");
  sec.append(el("h2", "Org default"));
  const wrap = el("div", "", "table-wrap");
  const table = el("table", "", "", { id: "defaultRuleTable" });
  const tr = el("tr");
  tr.append(el("td", "Org default"));
  tr.append(el("td", "Everyone no rule or override matches, including CSV users.", "meta"));
  const t = el("td", S.draft.default_template_id === null ? "No org default" : tname(S.draft.default_template_id));
  if (draftChanges().defaultChanged) t.append(el("div", "Draft", "meta"));
  tr.append(t, el("td", `Governs ${num(S.server.governs_default)}`));
  const act = el("td");
  act.append(button("Change", "btn ghost small", (e) => openRuleDialog("default", {}, e.currentTarget),
    { "data-focus": "default", "aria-label": "Change org default" }));
  tr.append(act);
  const tb = el("tbody");
  tb.append(tr);
  table.append(tb);
  wrap.append(table);
  sec.append(wrap);
  return sec;
}

// ---- screen 2: add / edit rule (dialog drawer) ---------------------------------------------

function openRuleDialog(mode, opts, opener) {
  const dlg = $("#ruleDialog");
  const avail = sources().available;
  const rule = opts.rule || null;
  const F = {
    source: rule ? rule.source : opts.ou ? "google" : (avail[0] || "google"),
    kind: rule ? rule.kind : opts.ou ? "orgunit" : "group",
    ext: rule ? (mode === "fix" ? "" : rule.group_external_id) : opts.ou ? opts.ou.external_id : "",
    template_id: mode === "default" ? S.draft.default_template_id : rule ? rule.template_id : null,
    enabled: rule ? rule.enabled : true,
    include_sub_ous: rule ? rule.include_sub_ous !== false : true,
  };
  const initial = JSON.stringify(F);
  let q = "";
  let confirmDiscard = false;
  let errors = {};
  const lockedTarget = mode === "edit" || mode === "new-ou";
  const onlyM365 = avail.length === 1 && avail[0] === "m365";
  const title = () => ({
    "new-group": F.kind === "orgunit" ? "Add OU rule" : "Add group rule",
    "new-ou": "Add OU rule",
    edit: `Edit rule: ${rule ? (rule.label || rule.group_external_id) : ""}`,
    fix: "Point rule at another group",
    default: "Change org default",
  }[mode]);

  const dirty = () => JSON.stringify(F) !== initial;
  const close = () => dlg.close();
  const tryClose = () => {
    if (dirty()) {
      confirmDiscard = true;
      render();
      dlg.querySelector("[data-role=discard]")?.focus();
    } else close();
  };
  const taken = () => new Set([...S.draft.groupRules, ...S.draft.ouRules]
    .filter((r) => !r.deleted && r !== rule).map(keyOf));

  function pickerTable() {
    const box = el("div", "", "field", { id: "pickerBox" });
    const candidates = S.groups.filter((g) => g.source === F.source && g.kind === F.kind);
    const noun = F.kind === "orgunit" ? "OUs" : "groups";
    if (!candidates.length) {
      const p = el("p", `No ${SOURCE_NAME[F.source]} ${noun} synced. Run a directory sync first. `, "empty");
      p.append(el("a", "Directory sync", "btn ghost", { href: "/#sync" }));
      box.append(p);
      return box;
    }
    const needle = q.trim().toLowerCase();
    const matches = candidates.filter((g) => !needle || g.name.toLowerCase().includes(needle) ||
      (g.email || "").toLowerCase().includes(needle));
    if (!matches.length) {
      box.append(el("p", `No ${noun} match "${q}".`, "empty"));
      return box;
    }
    const used = taken();
    const wrap = el("div", "", "table-wrap picker");
    const table = el("table", "", "", { id: "pickerTable" });
    const tb = el("tbody");
    for (const g of matches.slice(0, 200)) {
      const tr = el("tr");
      const td = el("td");
      const has = used.has(`${F.kind}:${F.source}:${g.external_id}`);
      const lab = el("label", "", "check");
      const radio = el("input", "", "", { type: "radio", name: "pick", value: g.external_id });
      radio.checked = F.ext === g.external_id;
      radio.disabled = has;
      radio.addEventListener("change", () => {
        F.ext = g.external_id;
        errors = {};
        render({ focus: "pick" });
      });
      lab.append(radio, document.createTextNode(F.kind === "orgunit" ? ouLabel(g.name) : g.name));
      td.append(lab);
      if (g.email) td.append(el("div", g.email, "meta"));
      if (has) td.append(el("div", "Has a rule", "meta"));
      tr.append(td, el("td", plural(g.member_count, "member")));
      tb.append(tr);
    }
    table.append(tb);
    wrap.append(table);
    box.append(wrap);
    if (matches.length > 200) box.append(el("p", `Showing 200 of ${num(matches.length)}. Refine your search.`, "meta"));
    return box;
  }

  function templateField() {
    const box = el("div", "", "field");
    const lab = el("label", "Template");
    const sel = el("select", "", "", { name: "template_id", id: "ruleTemplate" });
    sel.append(option("", "Choose a template…", F.template_id === null));
    for (const t of templates()) {
      const suffix = t.id === S.draft.default_template_id ? " (org default)" : "";
      sel.append(option(t.id, t.name + suffix, t.id === F.template_id));
    }
    sel.addEventListener("change", () => {
      F.template_id = sel.value ? Number(sel.value) : null;
      errors = {};
      render({ focus: "template" });
    });
    lab.append(sel);
    box.append(lab);
    if (errors.template) box.append(el("p", errors.template, "meta err-text"));
    const card = el("div", "", "preview-card", { "aria-live": "polite" });
    box.append(card);
    if (F.template_id !== null) fillPreview(card, F.template_id);
    return box;
  }

  function radios(name, legend, choices, current, isDisabled, onPick) {
    const fs = el("fieldset", "", "field");
    fs.append(el("legend", legend));
    const row = el("div", "", "checks");
    for (const [value, label] of choices) {
      const lab = el("label", "", "check");
      const r = el("input", "", "", { type: "radio", name, value });
      r.checked = current === value;
      r.disabled = isDisabled(value);
      r.addEventListener("change", () => onPick(value));
      lab.append(r, document.createTextNode(label));
      row.append(lab);
    }
    fs.append(row);
    return fs;
  }

  function fixedLine(label, value) {
    const p = el("p", "", "field");
    p.append(el("strong", `${label}: `), document.createTextNode(value));
    return p;
  }

  function checkbox(name, label, checked, help, onChange) {
    const box = el("div", "", "field");
    const lab = el("label", "", "check");
    const cb = el("input", "", "", { type: "checkbox", name });
    cb.checked = checked;
    cb.addEventListener("change", () => onChange(cb.checked));
    lab.append(cb, document.createTextNode(label));
    box.append(lab, el("p", help, "meta"));
    return box;
  }

  function render(opt = {}) {
    dlg.replaceChildren();
    const head = el("div", "", "drawer-head");
    head.append(el("h2", title(), "", { id: "ruleDialogTitle" }));
    head.append(button("×", "drawer-close", tryClose, { "aria-label": "Close" }));
    dlg.append(head);
    if (mode === "fix" && rule) {
      dlg.append(el("p", `${rule.label || rule.group_external_id} no longer exists. Pick a replacement or delete the rule.`, "status"));
    }
    if (mode === "default") {
      dlg.append(el("p", "Applies to everyone no rule or override matches.", "meta"));
      dlg.append(templateField());
    } else {
      if (lockedTarget || mode === "fix" || avail.length <= 1) {
        dlg.append(fixedLine("Source", SOURCE_NAME[F.source]));
      } else {
        dlg.append(radios("source", "Source", [["google", "Google Workspace"], ["m365", "Microsoft 365"]], F.source,
          (s) => !avail.includes(s), (s) => {
            F.source = s;
            if (s !== "google") F.kind = "group";
            F.ext = "";
            render({ focus: `source:${s}` });
          }));
      }
      if (!onlyM365 && showOU()) {
        if (lockedTarget || mode === "fix") {
          dlg.append(fixedLine("Kind", F.kind === "orgunit" ? "Org unit" : "Group"));
        } else {
          const fs = radios("kind", "Kind", [["group", "Group"], ["orgunit", "Org unit"]], F.kind,
            (k) => k === "orgunit" && F.source !== "google", (k) => {
              F.kind = k;
              F.ext = "";
              render({ focus: `kind:${k}` });
            });
          if (F.source !== "google") fs.append(el("p", "Org units exist only in Google Workspace.", "meta"));
          dlg.append(fs);
        }
      }
      const targetTitle = F.kind === "orgunit" ? "Org unit" : "Group";
      if (lockedTarget) {
        const g = dirGroup(F.kind, F.source, F.ext);
        const p = el("div", "", "field");
        p.append(el("strong", targetTitle));
        p.append(el("div", g ? (F.kind === "orgunit" ? ouLabel(g.name) : g.name) : (rule?.label || F.ext)));
        if (g?.email) p.append(el("div", g.email, "meta"));
        if (g) p.append(el("div", plural(g.member_count, "member"), "meta"));
        dlg.append(p);
      } else {
        const lab = el("label", targetTitle);
        const search = el("input", "", "", {
          type: "search", id: "pickerSearch",
          placeholder: F.kind === "orgunit" ? "Search OU path…" : "Search name or email…",
        });
        search.value = q;
        search.addEventListener("input", debounce(() => {
          q = search.value;
          $("#pickerBox", dlg).replaceWith(pickerTable());
        }, 150));
        lab.append(search);
        dlg.append(lab, pickerTable());
        if (errors.group) dlg.append(el("p", errors.group, "meta err-text", { role: "alert" }));
      }
      const picked = dirGroup(F.kind, F.source, F.ext);
      if (picked && picked.member_count === 0) {
        dlg.append(el("p", "This group has no active licensed users. The rule will match no one until members are added.", "status"));
      }
      dlg.append(templateField());
      if (F.kind === "orgunit") {
        dlg.append(checkbox("include_sub_ous", "Include sub-OUs", F.include_sub_ous,
          "On: users in child OUs without their own rule get this template. Off: only users placed directly in this OU.",
          (v) => {
            F.include_sub_ous = v;
          }));
      }
      dlg.append(checkbox("enabled", "Enabled", F.enabled, "Disabled rules are kept but match no one.", (v) => {
        F.enabled = v;
      }));
      if (mode === "new-group" && F.kind === "group") {
        const n = S.draft.groupRules.filter((r) => !r.deleted).length + 1;
        dlg.append(el("p", `Priority: added at the bottom (${n} of ${n}). Reorder on the rules list.`, "meta"));
      }
    }
    if (confirmDiscard) {
      const c = el("div", "", "status", { role: "alert" });
      c.append(document.createTextNode("Discard changes to this rule? "));
      c.append(button("Discard", "btn", close, { "data-role": "discard" }), button("Keep editing", "btn", () => {
        confirmDiscard = false;
        render();
      }));
      dlg.append(c);
    }
    const foot = el("div", "", "drawer-foot");
    if ((mode === "edit" || mode === "fix") && rule) {
      foot.append(button("Delete rule", "btn ghost danger", () => {
        if (rule.id !== null && rule.id !== undefined) rule.deleted = true;
        else {
          const arr = rule.kind === "group" ? S.draft.groupRules : S.draft.ouRules;
          arr.splice(arr.indexOf(rule), 1);
        }
        S.focusAfterRender = "review";
        close();
        setStatus("Rule marked for deletion in the draft. Nothing changes until you review and apply.", "ok");
        renderOverview();
      }));
    }
    const right = el("div", "", "right");
    const isNew = mode === "new-group" || mode === "new-ou";
    right.append(button("Cancel", "btn", tryClose), button(isNew ? "Add to draft" : "Update draft", "btn primary", submit));
    foot.append(right);
    dlg.append(foot);
    if (opt.focus) {
      const [name, value] = opt.focus.split(":");
      const sel = { pick: "input[name=pick]:checked", template: "#ruleTemplate" }[name] ||
        `input[name="${name}"][value="${value}"]`;
      dlg.querySelector(sel)?.focus();
    }
  }

  function submit() {
    errors = {};
    if (mode !== "default") {
      if (!F.ext) errors.group = F.kind === "orgunit" ? "Pick an OU." : "Pick a group.";
      else if (taken().has(`${F.kind}:${F.source}:${F.ext}`)) {
        errors.group = "This group already has a rule. Edit that rule instead.";
      }
    }
    if (F.template_id === null) errors.template = "Pick a template.";
    if (Object.keys(errors).length) {
      render();
      return;
    }
    let focusKey;
    if (mode === "default") {
      S.draft.default_template_id = F.template_id;
      focusKey = "default";
    } else if (mode === "edit") {
      Object.assign(rule, { template_id: F.template_id, enabled: F.enabled, include_sub_ous: F.include_sub_ous });
      focusKey = `edit:${keyOf(rule)}`;
    } else {
      const g = dirGroup(F.kind, F.source, F.ext);
      const fields = {
        kind: F.kind, source: F.source, group_external_id: F.ext, label: g ? g.name : F.ext,
        group_email: g?.email || "", template_id: F.template_id, enabled: F.enabled,
        include_sub_ous: F.include_sub_ous, deleted: false,
      };
      if (mode === "fix") {
        Object.assign(rule, fields, { id: null }); // a new key: the old rule is removed on apply
        focusKey = `edit:${keyOf(rule)}`;
      } else {
        const r = { id: null, ...fields };
        (F.kind === "group" ? S.draft.groupRules : S.draft.ouRules).push(r);
        focusKey = `edit:${keyOf(r)}`;
      }
    }
    S.focusAfterRender = focusKey;
    close();
    setStatus(mode === "new-group" || mode === "new-ou"
      ? "Added to draft. Nothing changes until you review and apply."
      : "Draft updated. Nothing changes until you review and apply.", "ok");
    renderOverview();
  }

  dlg.oncancel = (e) => {
    e.preventDefault();
    tryClose();
  };
  dlg.onclose = () => {
    if (!S.focusAfterRender && opener && document.contains(opener)) opener.focus();
  };
  render();
  dlg.showModal();
  if (mode === "fix" || mode === "new-group") $("#pickerSearch", dlg)?.focus();
}

const previewCache = new Map();
function previewPlaceholder(detail = "No preview yet") {
  const box = el("div", "", "sig-preview-empty");
  box.append(
    el("span", "", "sig-preview-empty-icon", { "aria-hidden": "true" }),
    el("p", detail, "sig-preview-empty-label"),
  );
  return box;
}

function previewLooksEmpty(html) {
  if (!html || !String(html).trim()) return true;
  // Strip tags/entities; treat whitespace-only markup as empty.
  const text = String(html).replace(/<[^>]+>/g, " ").replace(/&nbsp;/gi, " ").replace(/\s+/g, " ").trim();
  return text.length < 2;
}

export async function fillPreview(card, tid) {
  card.replaceChildren(el("p", "Loading preview…", "meta"));
  try {
    let html = previewCache.get(tid);
    if (!html) {
      const data = await api(`/api/templates/${tid}/preview`);
      html = data.preview_html || data.html;
      previewCache.set(tid, html);
    }
    if (previewLooksEmpty(html)) {
      card.replaceChildren(previewPlaceholder());
      return;
    }
    // Server-rendered template for a fixed sample person, in a sandbox: no scripts, no same-origin.
    const thumb = card.classList.contains("sig-preview");
    const frame = sandboxFrame(html, "Template preview (sample person)", "", thumb);
    card.replaceChildren(frame);
    if (thumb) fitSignatureThumb(card, frame, html);
  } catch {
    card.replaceChildren(previewPlaceholder());
  }
}

function signatureWidth(html) {
  const match = String(html).match(/class="so-root"[^>]*\bwidth="(\d+)"/);
  return match ? Number(match[1]) : 560;
}

function lineHeight(style, fallback) {
  const match = /line-height:\s*(\d+(?:\.\d+)?)px/.exec(style || "");
  return match ? Number(match[1]) : fallback;
}

function attr(tag, name) {
  const match = new RegExp(`\\b${name}="([^"]*)"`, "i").exec(tag);
  return match ? match[1] : "";
}

function textOf(html) {
  return String(html).replace(/<[^>]+>/g, " ").replace(/&nbsp;/gi, " ").replace(/\s+/g, " ").trim();
}

function textHeight(html, style, width) {
  const lh = lineHeight(style, 16);
  const text = textOf(html);
  if (!text) return 0;
  const font = /font-size:\s*(\d+(?:\.\d+)?)px/.exec(style || "");
  const size = font ? Number(font[1]) : 12;
  const chars = Math.max(8, Math.floor(width / (size * 0.62)));
  const breaks = (String(html).match(/<br\s*\/?>/gi) || []).length + 1;
  const lines = Math.max(1, Math.ceil(text.length / chars), breaks);
  const pad = /padding:\s*(\d+)px/.exec(style || "");
  return lines * lh + (pad ? Number(pad[1]) * 2 : 0);
}

function splitTop(html, tag) {
  const parts = [];
  const open = new RegExp(`<${tag}\\b`, "i");
  const close = new RegExp(`</${tag}>`, "i");
  let depth = 0;
  let start = -1;
  const token = new RegExp(`</?${tag}\\b[^>]*>`, "gi");
  let match;
  while ((match = token.exec(html))) {
    if (match[0][1] !== "/") {
      if (depth === 0) start = match.index;
      depth += 1;
    } else if (depth) {
      depth -= 1;
      if (depth === 0 && start >= 0) parts.push(html.slice(start, match.index + match[0].length));
    }
  }
  return parts;
}

function withoutTables(html) {
  let rest = String(html);
  for (const table of splitTop(rest, "table")) rest = rest.replace(table, "");
  return rest;
}

function nodeHeight(html, width, images) {
  const source = String(html);
  let total = 0;
  const tables = splitTop(source, "table");
  const imgRe = /<img\b[^>]*>/gi;
  let img;
  const loose = withoutTables(source);
  while ((img = imgRe.exec(loose))) {
    const w = Number(attr(img[0], "width")) || width;
    const h = Number(attr(img[0], "height"));
    if (h) total += h;
    else {
      const natural = images.get(attr(img[0], "src"));
      total += natural?.w ? Math.round(natural.h * (w / natural.w)) : Math.round(w * 0.28);
    }
  }
  if (!tables.length) {
    const style = attr(source.match(/^<[^>]+>/)?.[0] || "", "style");
    return Math.max(total, textHeight(loose, style, width));
  }
  for (const table of tables) total += tableHeight(table, width, images);
  return total;
}

function tableHeight(table, width, images) {
  const open = table.match(/^<table\b[^>]*>/i)?.[0] || "";
  if (/display:\s*none/i.test(attr(open, "style")) || attr(open, "height") === "0") return 0;
  const tableWidth = Number(attr(open, "width")) || width;
  let total = 0;
  for (const row of splitTop(table.replace(/^<table\b[^>]*>/i, "").replace(/<\/table>$/i, ""), "tr")) {
    total += rowHeight(row, tableWidth, images);
  }
  return total;
}

function rowHeight(row, width, images) {
  let tallest = 0;
  for (const cell of splitTop(row.replace(/^<tr\b[^>]*>/i, "").replace(/<\/tr>$/i, ""), "td")) {
    tallest = Math.max(tallest, cellHeight(cell, width, images));
  }
  return tallest;
}

function cellHeight(cell, width, images) {
  const open = cell.match(/^<td\b[^>]*>/i)?.[0] || "";
  const inner = cell.replace(/^<td\b[^>]*>/i, "").replace(/<\/td>$/i, "");
  const cellWidth = Number(attr(open, "width")) || width;
  const style = attr(open, "style");
  const nested = /<(?:table|img)\b/i.test(inner);
  const height = nested ? nodeHeight(inner, cellWidth, images) : textHeight(inner, style, cellWidth);
  const pad = /padding:\s*(\d+)px/.exec(style);
  return height + (nested && pad ? Number(pad[1]) * 2 : 0);
}

async function imageSizes(html) {
  const sizes = new Map();
  const sources = [...String(html).matchAll(/<img\b[^>]*\bsrc="([^"]+)"/gi)].map((match) => match[1]);
  await Promise.all(sources.map((src) => new Promise((resolve) => {
    if (!src || sizes.has(src)) return resolve();
    const probe = new Image();
    probe.onload = () => { sizes.set(src, { w: probe.naturalWidth, h: probe.naturalHeight }); resolve(); };
    probe.onerror = () => resolve();
    probe.src = src;
  })));
  return sizes;
}

export async function fitSignatureThumb(card, frame, html) {
  const width = signatureWidth(html);
  const sizes = await imageSizes(html);
  const root = String(html).match(/<table\b[^>]*class="so-root"[\s\S]*<\/table>/i)?.[0] || html;
  const height = Math.max(80, Math.ceil(nodeHeight(root, width, sizes)) + 8);
  const paint = () => {
    const available = Math.max(120, card.clientWidth - 12);
    const scale = Math.min(1, available / width);
    frame.style.width = `${width}px`;
    frame.style.height = `${height}px`;
    frame.style.transform = `scale(${scale})`;
    frame.style.transformOrigin = "0 0";
    card.style.height = `${Math.ceil(height * scale) + 12}px`;
    card.style.setProperty("--sig-scale", String(scale));
  };
  paint();
  requestAnimationFrame(paint);
}

export function clearPreviewCache() {
  previewCache.clear();
}

// ---- screen 3: review and apply ----------------------------------------------------------------

const REVIEW_TITLE = { rules: "Review changes", drift: "Review drift", release_legacy: "Review releasing legacy pins" };

export async function startReview(mode) {
  if (mode === "rules") {
    try {
      const fresh = await api("/api/rules");
      if (fresh.rules_version !== S.draft.baseVersion) {
        S.server = fresh;
        S.versionWarning = true;
        renderOverview();
        return;
      }
    } catch (err) {
      setStatus(`Couldn't preview: ${err.message}.`, "err");
      return;
    }
  }
  setStatus(`Evaluating rules for ${plural(activeCount(), "licensed user")}… Nothing is written.`);
  try {
    const path = mode === "release_legacy" ? "/api/rules/release-legacy/preview" : "/api/rules/preview";
    const data = await api(path, mode === "rules" ? jsonBody("POST", draftBody()) : { method: "POST" });
    stopTimer();
    S.review = { mode, title: REVIEW_TITLE[mode], data, filters: {}, page: 1, state: "ready", inlineError: "" };
    const p = data.plan;
    setStatus(`Preview ready: ${plural(p.changes, "licensed user")} would change template` +
      `${p.reassignments ? `, ${plural(p.reassignments, "user")} keep their template with a new reason` : ""}. Nothing has been written.`, "ok");
    renderReview();
    $("#rulesReview h1")?.focus();
  } catch (err) {
    if (err.code === "default_required" || /default_required/.test(err.message)) {
      setStatus("Rule changes need an org default template. Pick one, then review again.", "err",
        { label: "Choose org default", onClick: (e) => openRuleDialog("default", {}, e.currentTarget) });
      return;
    }
    setStatus(`Couldn't preview: ${err.message}.`, "err", { label: "Back to rules", onClick: backToRules });
  }
}

function backToRules() {
  stopTimer();
  S.review = null;
  setStatus("");
  renderOverview();
  loadRules();
}

// Tab activation: a finished (applied) review gives way to the refreshed overview; an open
// preview stays so the admin can come back to it.
export function showRules() {
  if (S.review?.state === "applied") {
    S.review = null;
    renderOverview();
  }
  return loadRules();
}

function stopTimer() {
  if (S.review?.timer) clearInterval(S.review.timer);
  if (S.review) S.review.timer = null;
}

function remaining() {
  const exp = parseTs(S.review.data.plan.expires_at);
  return exp ? Math.max(0, Math.floor((exp.getTime() - Date.now()) / 1000)) : 0;
}
function mmss(sec) {
  return `${String(Math.floor(sec / 60)).padStart(2, "0")}:${String(sec % 60).padStart(2, "0")}`;
}

function warningText(w) {
  const label = w.label || "";
  switch (w.code) {
    case "missing_group": return `Rule "${label}" points at a group or OU that no longer exists. It matches no one.`;
    case "zero_members": return `Rule "${label}" matches 0 licensed users.`;
    case "source_not_synced": return `Rule "${label}" is on a directory that isn't synced.`;
    case "no_default_template": return "There is no org default template. People no rule matches keep the template they have.";
    case "legacy_pins": return `${label === "1" || label === 1 ? "1 licensed user keeps their" : `${label} licensed users keep their`} legacy pin. Release them with "Review releasing legacy pins" on the rules list.`;
    default: return null;
  }
}

function sourceLabel(s) {
  return { override: "override", legacy: "legacy pin", rule: "rule", default: "default" }[s] || s || "";
}

function renderReview() {
  const R = S.review;
  const root = $("#rulesReview");
  $("#rulesOverview").hidden = true;
  root.hidden = false;
  root.replaceChildren();
  if (R.state === "applied") {
    renderApplied(root);
    return;
  }
  const plan = R.data.plan;
  const head = el("div", "", "section-head");
  head.append(el("h1", R.title, "", { tabindex: "-1" }));
  head.append(button(R.mode === "rules" ? "◂ Back to rules (keep draft)" : "◂ Back to rules", "btn ghost", backToRules));
  root.append(head);
  const sub = el("p", "", "meta");
  sub.append(document.createTextNode(`Plan #${plan.id} · previewed ${fmtTime(plan.created_at)} · expires in `));
  sub.append(el("span", mmss(remaining()), "", { id: "planCountdown" }));
  root.append(sub);
  if (R.mode === "drift") {
    root.append(el("p", "No rule changes. These licensed users' stored templates no longer match the current rules.", "lede"));
  } else if (R.mode === "release_legacy") {
    root.append(el("p", "These licensed users are pinned to the template they had before assignment rules. Releasing gives them the template the current rules resolve.", "lede"));
  }
  if (!plan.applicable) {
    root.append(el("p", "Nothing to apply. Every licensed user already has the template these rules give them.", "empty"));
    root.append(button("Back to rules", "btn", backToRules));
    return;
  }
  stopTimer();
  R.timer = setInterval(() => {
    const left = remaining();
    const node = $("#planCountdown");
    if (node) node.textContent = mmss(left);
    if (left <= 0 && R.state === "ready") {
      R.state = "expired";
      stopTimer();
      renderConfirm();
    }
  }, 1000);
  if (plan.warnings.some((w) => w.code === "large_change")) {
    const pct = plan.evaluated ? Math.round((plan.changes * 100) / plan.evaluated) : 0;
    root.append(el("p", `Large change: ${num(plan.changes)} of ${num(plan.evaluated)} licensed users (${pct}%) would get a different template.`, "status", { role: "alert" }));
  }
  for (const w of plan.warnings) {
    const t = warningText(w);
    if (t) root.append(el("p", t, "status"));
  }
  const cards = el("div", "", "summary-cards", { id: "reviewSummary" });
  const card = (n, text) => {
    const c = el("div", "", "card");
    c.append(el("strong", num(n)), document.createTextNode(text));
    return c;
  };
  cards.append(card(plan.changes, plan.changes === 1 ? "licensed user changes template" : "licensed users change template"));
  // Always show reassignments (same template, new reason), above all when confirm is 0.
  cards.append(card(plan.reassignments, plan.reassignments === 1 ? "keeps their template, new reason" : "keep their template, new reason"));
  cards.append(card(Math.max(0, plan.evaluated - plan.changes - plan.reassignments), "unchanged"));
  if (plan.conflicts) cards.append(card(plan.conflicts, "matched 2+ group rules"));
  if (plan.orphaned_rules) cards.append(card(plan.orphaned_rules, plan.orphaned_rules === 1 ? "rule points at a missing group" : "rules point at a missing group"));
  const zero = plan.warnings.filter((w) => w.code === "zero_members").length;
  if (zero) cards.append(card(zero, zero === 1 ? "rule matches 0 users" : "rules match 0 users"));
  const unsynced = plan.warnings.filter((w) => w.code === "source_not_synced").length;
  if (unsynced) cards.append(card(unsynced, "rules on an unsynced directory"));
  if (plan.legacy_pinned && R.mode !== "release_legacy") cards.append(card(plan.legacy_pinned, "kept on a legacy pin"));
  root.append(cards);
  root.append(renderBreakdowns());
  root.append(renderFilters());
  root.append(el("div", "", "", { id: "reviewItems" }));
  root.append(el("p", PUSH_LINE, "push-line", { style: "margin-top:18px" }));
  root.append(el("div", "", "", { id: "reviewConfirm" }));
  renderItems();
  renderConfirm();
}

function renderBreakdowns() {
  const R = S.review;
  const wrap = el("div", "", "breakdowns");
  const mk = (title, rows, toText, toFilter) => {
    const box = el("div");
    box.append(el("strong", title));
    const tw = el("div", "", "table-wrap");
    const table = el("table");
    const tb = el("tbody");
    for (const r of rows) {
      const tr = el("tr", "", "", { "data-filter": "1", tabindex: "0", role: "button", "aria-label": `Filter: ${toText(r)}` });
      tr.append(el("td", toText(r)), el("td", num(r.count)));
      const go = () => {
        R.filters = { ...R.filters, ...toFilter(r) };
        R.page = 1;
        renderFilterValues();
        loadItems();
      };
      tr.addEventListener("click", go);
      tr.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          go();
        }
      });
      tb.append(tr);
    }
    if (!rows.length) {
      const tr = el("tr");
      tr.append(el("td", "No template changes", "empty"));
      tb.append(tr);
    }
    table.append(tb);
    tw.append(table);
    box.append(tw);
    return box;
  };
  wrap.append(mk("By template", R.data.breakdown_by_pair,
    (r) => `${r.from_template_name || "No template"} → ${r.to_template_name || "No template"}`,
    (r) => ({ from_template_id: r.from_template_id ?? "", to_template_id: r.to_template_id ?? "" })));
  wrap.append(mk("By source", R.data.breakdown_by_source,
    (r) => SOURCE_NAME[r.source] || r.source, (r) => ({ source: r.source })));
  wrap.append(el("p", "Click a row to filter the list.", "meta"));
  return wrap;
}

function renderFilters() {
  const R = S.review;
  const form = el("form", "", "inline-form", { id: "reviewFilters", role: "search" });
  form.addEventListener("submit", (e) => e.preventDefault());
  const search = el("input", "", "", { type: "search", name: "q", placeholder: "Search name or email…", "aria-label": "Search name or email" });
  search.addEventListener("input", debounce(() => {
    R.filters.q = search.value;
    R.page = 1;
    loadItems();
  }, 300));
  form.append(search);
  const sel = (name, label, opts) => {
    const s = el("select", "", "", { name, "aria-label": label });
    s.append(option("", `${label}: any`));
    for (const [v, t] of opts) s.append(option(v, t));
    s.addEventListener("change", () => {
      R.filters[name] = s.value;
      R.page = 1;
      loadItems();
    });
    form.append(s);
  };
  const tOpts = templates().map((t) => [t.id, t.name]);
  sel("from_template_id", "From", tOpts);
  sel("to_template_id", "To", tOpts);
  sel("source", "Source", [["google", "Google"], ["m365", "M365"], ["csv", "CSV"]]);
  sel("flag", "Flag", Object.entries(FLAG_LABEL));
  if (Object.values(R.filters).some((v) => v)) {
    form.append(button("Clear filters", "btn ghost", () => {
      R.filters = {};
      R.page = 1;
      renderReview();
      loadItems();
    }));
  }
  form.append(button("Export CSV", "btn ghost", async () => {
    try {
      await download(`/api/rules/plans/${R.data.plan.id}/items.csv`, `signops-rule-plan-${R.data.plan.id}.csv`);
    } catch (err) {
      setStatus(`Couldn't export: ${err.message}.`, "err");
    }
  }));
  return form;
}

function renderFilterValues() {
  const form = $("#reviewFilters");
  if (!form) return;
  for (const [k, v] of Object.entries(S.review.filters)) {
    if (form.elements[k]) form.elements[k].value = v ?? "";
  }
}

async function loadItems() {
  const R = S.review;
  const params = new URLSearchParams({ page: String(R.page), page_size: "100" });
  for (const [k, v] of Object.entries(R.filters)) if (v !== "" && v !== null && v !== undefined) params.set(k, v);
  try {
    const data = await api(`/api/rules/plans/${R.data.plan.id}?${params}`);
    R.data = { ...R.data, items: data.items, total: data.total, page: data.page };
    renderItems();
  } catch (err) {
    setStatus(`Couldn't load the plan: ${err.message}.`, "err");
  }
}

function renderItems() {
  const R = S.review;
  const root = $("#reviewItems");
  if (!root) return;
  root.replaceChildren();
  const items = R.data.items || [];
  const total = R.data.total ?? items.length;
  if (!items.length) {
    const any = Object.values(R.filters).some((v) => v);
    root.append(el("p", any ? "No licensed users match these filters." : "No licensed users change.", "empty"));
    return;
  }
  const wrap = el("div", "", `table-wrap${R.state === "stale" ? " dimmed" : ""}`);
  const table = el("table", "", "", { id: "reviewTable" });
  const hr = el("tr");
  for (const h of ["Name", "Email", "From", "To", "Reason", "Flags", "Gmail push"]) hr.append(el("th", h));
  const thead = el("thead");
  thead.append(hr);
  const tb = el("tbody");
  for (const i of items) {
    const tr = el("tr");
    const nameCell = el("td");
    nameCell.append(button(i.name || i.email, "link", (e) => openExplain(i.employee_id, e.currentTarget)));
    tr.append(nameCell, el("td", i.email));
    const from = el("td", i.from_template_name || "No template");
    from.append(el("div", `(${sourceLabel(i.from_source)})`, "meta"));
    const to = el("td", i.to_template_name || "No template");
    to.append(el("div", `(${sourceLabel(i.to_source)})`, "meta"));
    tr.append(from, to, el("td", cap(i.reason)));
    const flags = i.flags.map((f) => FLAG_LABEL[f] || f);
    if (i.kind === "reassign") flags.unshift("Same template, new reason");
    tr.append(el("td", flags.join(" · ") || "—"));
    tr.append(el("td", i.source === "google" ? (i.gmail_eligible ? "Eligible" : "Not eligible")
      : i.source === "m365" ? "M365" : "CSV (export)"));
    tb.append(tr);
  }
  table.append(thead, tb);
  wrap.append(table);
  root.append(wrap);
  const pages = Math.max(1, Math.ceil(total / 100));
  const pager = el("div", "", "pager");
  const start = (R.page - 1) * 100 + 1;
  pager.append(el("span", `Showing ${num(start)}–${num(start + items.length - 1)} of ${num(total)}`, "meta"));
  const prev = button("◂ Prev", "btn ghost small", () => {
    R.page -= 1;
    loadItems();
  });
  prev.disabled = R.page <= 1;
  const next = button("Next ▸", "btn ghost small", () => {
    R.page += 1;
    loadItems();
  });
  next.disabled = R.page >= pages;
  pager.append(prev, el("span", `Page ${R.page} of ${pages}`, "meta"), next);
  root.append(pager);
}

// Studio: accept "5,000" and "5000" (strip separators before comparing).
function normalizeCount(v) {
  return String(v || "").replace(/[,\s.]/g, "");
}

function renderConfirm() {
  const R = S.review;
  const root = $("#reviewConfirm");
  if (!root) return;
  root.replaceChildren();
  const plan = R.data.plan;
  const N = plan.changes;
  const again = () => startReview(R.mode);
  const errBox = (text, label, action) => {
    const box = el("div", "", "status err", { role: "alert" });
    box.append(document.createTextNode(text));
    box.append(button(label, "btn", action));
    root.append(box);
  };
  if (R.state === "stale") {
    errBox("The directory or rules changed since this preview (a sync ran, another plan was applied, or an override was edited). Nothing was applied.", "Preview again", again);
    $("#reviewItems .table-wrap")?.classList.add("dimmed");
    return;
  }
  if (R.state === "expired") return errBox("This preview expired after 15 minutes. Nothing was applied.", "Preview again", again);
  if (R.state === "already_used") return errBox("This preview was already applied or claimed. Nothing more was written.", "Back to rules", backToRules);
  if (R.state === "sync_running") return errBox("A directory sync is running. Nothing was applied. Preview again when it finishes.", "Preview again", again);
  const box = el("div", "", "confirm-box");
  const form = el("form", "", "inline-form", { id: "applyForm" });
  const btn = el("button", "", "btn primary", { type: "submit" });
  let input = null;
  const reassignText = plan.reassignments
    ? `${plural(plan.reassignments, "licensed user")} keep${plan.reassignments === 1 ? "s" : ""} their template; only how it's recorded changes${R.mode === "release_legacy" ? " (legacy pin → rule or default)" : ""}.`
    : "";
  if (N === 0) {
    const parts = ["No licensed users change template."];
    if (reassignText) parts.push(reassignText);
    if (plan.rules_changed) parts.push("Applying stores the new rule set.");
    box.append(el("p", parts.join(" "), "", { id: "zeroChangeText" }));
    btn.textContent = plan.reassignments
      ? `Apply (0 changes, ${plural(plan.reassignments, "reassignment")})`
      : "Apply rules (0 changes)";
  } else {
    if (reassignText) box.append(el("p", `Also: ${reassignText} These are not part of the number.`, "meta"));
    const lab = el("label", "Type the number of licensed users that will change to confirm");
    input = el("input", "", "", { name: "confirm", inputmode: "numeric", autocomplete: "off", "aria-describedby": "applyHint" });
    lab.append(input);
    form.append(lab);
    btn.textContent = `Apply ${num(N)} changes`;
    btn.disabled = true;
    btn.title = `Type ${N} to enable`;
    input.addEventListener("input", () => {
      const ok = normalizeCount(input.value) === String(N);
      btn.disabled = !ok;
      btn.title = ok ? "" : `Type ${N} to enable`;
    });
  }
  if (R.state === "applying") {
    btn.disabled = true;
    btn.textContent = "Applying…";
    if (input) input.disabled = true;
  }
  form.append(btn);
  box.append(form);
  box.append(el("p", R.inlineError || "", R.inlineError ? "meta err-text" : "meta", { id: "applyHint", "aria-live": "polite" }));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (btn.disabled) return;
    await applyPlan(N === 0 ? 0 : Number(normalizeCount(input.value)));
  });
  root.append(box);
  if (input && !R.inlineError) input.focus();
}

async function applyPlan(typed) {
  const R = S.review;
  const plan = R.data.plan;
  R.state = "applying";
  R.inlineError = "";
  renderConfirm();
  setStatus(`Applying ${plural(plan.changes, "change")}…`);
  try {
    const out = await api(`/api/rules/plans/${plan.id}/apply`, jsonBody("POST", { confirm: typed }));
    stopTimer();
    R.state = "applied";
    R.applied = out;
    setStatus(`Applied plan #${plan.id}: ${plural(plan.changes, "licensed user")} updated` +
      `${plan.reassignments ? `, ${plural(plan.reassignments, "reassignment")} recorded` : ""}. No mailbox was changed.`, "ok");
    if (R.mode === "rules") S.draft = null;
    await Promise.all([loadRules(), ctx.reloadEmployees()]);
    renderReview();
    $("#rulesReview h1")?.focus();
  } catch (err) {
    const code = err.code || "";
    R.state = "ready";
    if (["stale", "expired", "already_used", "sync_running"].includes(code)) {
      R.state = code;
      stopTimer();
      setStatus("Nothing was applied.", "err");
    } else if (code === "confirm_mismatch") {
      R.inlineError = `That number doesn't match. Type ${plan.changes}.`;
      setStatus("");
    } else if (code === "db_locked") {
      R.inlineError = "The database is busy. Nothing was applied; try again in a moment.";
      setStatus("");
    } else {
      R.inlineError = `Not applied: ${err.message}.`;
      setStatus(`Couldn't apply: ${err.message}.`, "err");
    }
    renderConfirm();
  }
}

function renderApplied(root) {
  const R = S.review;
  const plan = R.applied.plan;
  root.append(el("h1", "Rules applied", "", { tabindex: "-1" }));
  let text = `Plan #${plan.id} applied ${fmtTime(plan.applied_at)}. ${plural(plan.changes, "licensed user")} now ${plan.changes === 1 ? "has" : "have"} a new stored template.`;
  if (plan.reassignments) text += ` ${plural(plan.reassignments, "licensed user")} kept their template with a new recorded reason.`;
  root.append(el("p", text, "lede"));
  root.append(el("p", "Mailboxes don't change until you export from Preview & export, pin on Rollout, or run a Gmail push.", "push-line"));
  const bySource = R.applied.breakdown_by_source || [];
  const google = bySource.find((x) => x.source === "google")?.count || 0;
  const m365 = bySource.find((x) => x.source === "m365")?.count || 0;
  const actions = el("div", "", "inline-form");
  if (google) actions.append(el("a", "Preview Gmail push", "btn primary", { href: "/#gmailPush" }));
  actions.append(button("View in audit log", "btn", () => ctx.openAudit({ category: "rules", planId: plan.id })));
  actions.append(button("Back to rules", "btn ghost", backToRules));
  root.append(actions);
  if (google) root.append(el("p", `${plural(google, "Google user")}: push from Directory sync › Gmail signature push. Only changed signatures show as updates.`, "meta"));
  if (m365) root.append(el("p", `${plural(m365, "Microsoft 365 user")}: delivered by the Outlook add-in (2d, coming). Until then, export their signatures from Preview & export.`, "meta"));
}

// ---- screen 4: "Why this template?" (one-user override plans, Darren) -------------------------

function assignedBy(stored) {
  switch (stored.source) {
    case "override": return "override";
    case "legacy": return "legacy pin (the template before assignment rules)";
    case "rule": return stored.rule_label ? `rule ${stored.rule_label}` : `rule #${stored.rule_id} (deleted)`;
    default: return "org default";
  }
}

export async function openExplain(employeeId, opener) {
  const dlg = $("#explainDialog");
  let data = null;
  let pending = null; // {plan, item, clear}
  let inlineError = "";
  dlg.onclose = () => {
    if (opener && document.contains(opener)) opener.focus();
  };
  dlg.oncancel = null;

  function header() {
    const head = el("div", "", "drawer-head");
    head.append(el("h2", "Why this template?", "", { id: "explainDialogTitle" }));
    head.append(button("×", "drawer-close", () => dlg.close(), { "aria-label": "Close" }));
    return head;
  }

  async function load() {
    const loading = el("div", "", "drawer-body");
    loading.append(el("p", "Loading…", "empty"));
    dlg.replaceChildren(header(), loading);
    try {
      data = await api(`/api/employees/${employeeId}/template-explain`);
      render();
    } catch (err) {
      const body = el("div", "", "drawer-body");
      const box = el("p", `Couldn't load the explanation: ${err.message}. `, "status err", { role: "alert" });
      box.append(button("Retry", "btn", load));
      body.append(box);
      dlg.replaceChildren(header(), body);
    }
  }

  function resolutionRows(d) {
    const res = d.resolved;
    const lv = d.levels;
    const rows = [];
    rows.push(lv.override
      ? { lvl: "Override", what: "Pinned by an admin", tpl: lv.override.template_name, win: res?.source === "override" }
      : { lvl: "Override", what: "none", tpl: "—" });
    if (lv.legacy) {
      rows.push({ lvl: "Legacy pin", what: "Template before assignment rules", tpl: lv.legacy.template_name, win: res?.source === "legacy" });
    }
    if (d.source !== "csv") {
      if (!lv.group_rules.length) rows.push({ lvl: "Group rule", what: "no match", tpl: "—" });
      lv.group_rules.forEach((g, i) => rows.push({
        lvl: i === 0 ? `Group rule #${g.priority}` : `#${g.priority}`,
        what: `${g.label}${g.enabled ? "" : " (disabled)"}`,
        tpl: g.template_name,
        win: res?.source === "rule" && res.rule_id === g.rule_id,
        cont: i > 0,
      }));
    }
    if (d.source === "google" && lv.ou_rule && showOU()) {
      const m = lv.ou_rule.match;
      rows.push(m
        ? { lvl: "OU rule", what: `${m.path}${m.inherited ? " (inherited)" : ""}`, tpl: m.template_name, win: res?.source === "rule" && res.rule_id === m.rule_id }
        : { lvl: "OU rule", what: lv.ou_rule.paths.length ? "no match" : "not in an OU", tpl: "—" });
    }
    rows.push({ lvl: "Org default", what: "", tpl: lv.default.template_name || "No org default", win: res?.source === "default" });
    return rows;
  }

  function render() {
    const body = el("div", "", "drawer-body");
    dlg.replaceChildren(header(), body);
    const d = data;
    const st = d.stored;
    const who = [d.name, d.email, SOURCE_NAME[d.source] || d.source];
    if (d.ou_paths?.length) who.push(d.ou_paths.join(", "));
    if (!d.active) who.push("Inactive");
    body.append(el("p", who.filter(Boolean).join(" · "), "meta"));
    body.append(el("p", `Stored template: ${st.template_name || "No template"} (assigned by ${assignedBy(st)}${st.assigned_at ? `, ${fmt(st.assigned_at)}` : ""})`));
    if (!d.active) {
      body.append(el("p", "Inactive users are not evaluated. Their stored template is kept as is.", "status"));
    } else if (d.drift && d.resolved) {
      const box = el("div", "", "status");
      box.append(document.createTextNode(`Rules now resolve this person to ${d.resolved.template_name || "no template"}, but ${st.template_name || "no template"} is stored. It changes when drift is reviewed and applied. `));
      box.append(button("Review drift", "btn", () => {
        dlg.close();
        ctx.activateTab("rules");
        startReview("drift");
      }));
      body.append(box);
    }
    body.append(el("h2", "Resolution, first match wins"));
    const wrap = el("div", "", "table-wrap");
    const table = el("table", "", "", { id: "explainTable" });
    const tb = el("tbody");
    let n = 0;
    for (const r of resolutionRows(d)) {
      if (!r.cont) n += 1;
      const tr = el("tr", "", r.win ? "winner" : "");
      if (r.win) tr.setAttribute("aria-current", "true");
      tr.append(el("td", r.cont ? "" : String(n)), el("td", r.lvl), el("td", r.what), el("td", `${r.tpl || "—"}${r.win ? " ✓" : ""}`));
      tb.append(tr);
    }
    table.append(tb);
    wrap.append(table);
    body.append(wrap);
    if (d.source === "csv") body.append(el("p", "CSV users have no groups: only an override or the org default applies.", "meta"));
    const matched = d.levels.group_rules.filter((g) => g.enabled).length;
    if (matched > 1) body.append(el("p", `Matched ${matched} group rules; won by priority.`, "meta"));

    body.append(el("h2", "Override"));
    const block = el("div", "", "", { id: "overrideBlock" });
    if (pending) {
      block.append(confirmBox());
    } else if (st.source === "override") {
      block.append(el("p", `Pinned to ${st.template_name} by an admin${st.assigned_at ? ` on ${fmt(st.assigned_at)}` : ""}.`));
      const clr = button("Clear override", "btn", () => previewOverride(null));
      clr.disabled = !d.active;
      block.append(clr);
    } else {
      const row = el("div", "", "inline-form");
      const sel = el("select", "", "", { "aria-label": "Override template", id: "overrideTemplate" });
      sel.append(option("", "Choose template…"));
      for (const t of templates()) sel.append(option(t.id, t.name));
      const set = button("Set override", "btn primary", () => {
        if (!sel.value) {
          inlineError = "Pick a template.";
          render();
          return;
        }
        previewOverride(Number(sel.value));
      });
      sel.disabled = !d.active;
      set.disabled = !d.active;
      if (!d.active) set.title = "Inactive users are not evaluated.";
      row.append(sel, set);
      block.append(row);
    }
    if (inlineError) block.append(el("p", inlineError, "status err", { role: "alert" }));
    body.append(block);
    const foot = el("div", "", "drawer-foot");
    const right = el("div", "", "right");
    right.append(button("Close", "btn", () => dlg.close()));
    foot.append(right);
    dlg.append(foot);
  }

  function confirmBox() {
    const { plan, item, clear } = pending;
    const box = el("div", "", "status", { role: "alert" });
    let text;
    if (!item) {
      text = "Nothing changes for this person.";
    } else if (plan.changes === 0) {
      text = `Template stays ${item.to_template_name}; assigned-by changes from ${sourceLabel(item.from_source)} to ${clear ? cap(item.reason) : "override"}.`;
    } else if (clear) {
      text = `1 licensed user changes: ${item.name || item.email}, ${item.from_template_name} (override) → ${item.to_template_name} (${cap(item.reason)}). Mailbox unchanged until Preview & export, Rollout, or a Gmail push.`;
    } else {
      text = `1 licensed user changes: ${item.name || item.email}, ${item.from_template_name} → ${item.to_template_name} (override). Stored now; mailbox unchanged until Preview & export, Rollout, or a Gmail push. Open rule previews will need to be run again.`;
    }
    box.append(el("p", text, "", { style: "margin:0 0 8px" }));
    const actions = el("div", "", "actions");
    if (item) actions.append(button(clear ? "Confirm clear" : "Confirm override", "btn primary", applyOverride));
    actions.append(button("Cancel", "btn", () => {
      pending = null;
      render();
    }));
    box.append(actions);
    return box;
  }

  async function previewOverride(templateId) {
    inlineError = "";
    try {
      const out = await api(`/api/employees/${employeeId}/template-override/preview`, jsonBody("POST", { template_id: templateId }));
      pending = { plan: out.plan, item: out.items[0] || null, clear: templateId === null };
    } catch (err) {
      inlineError = `Override not saved: ${err.message}.`;
    }
    render();
    dlg.querySelector("#overrideBlock .btn.primary")?.focus();
  }

  async function applyOverride() {
    const { plan, clear } = pending;
    try {
      await api(`/api/rules/plans/${plan.id}/apply`, jsonBody("POST", { confirm: plan.changes }));
      pending = null;
      setStatus(clear ? `Override cleared for ${data.email}.` : `Override set for ${data.email}.`, "ok");
      await Promise.all([ctx.reloadEmployees(), loadRules()]);
      await load();
    } catch (err) {
      pending = null;
      inlineError = err.code === "stale"
        ? "Override not saved: something changed since this preview. Try again."
        : `Override not saved: ${err.message}.`;
      render();
    }
  }

  if (!dlg.open) dlg.showModal();
  await load();
}
