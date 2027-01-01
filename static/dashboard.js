// Overview dashboard (UI v6). Read-only summaries; actions navigate or call existing APIs.
import { $, api, button, el, num } from "./common.js";
import { recentEvents } from "./audit.js";
import {
  allRules, checklist, coverage, coverageGaps, deliveryChannels, directoryConnected, providerLabel,
} from "./overview.js";
import { activityBlock, fillActivity, refreshLivePreview, setupBlock } from "./dashboard-panels.js";

let ctx = null;
let generation = 0;
let checklistHidden = false;
let previewVariant = "full";
let previewTheme = "light";
let previewEmployeeId = null;

export function initDashboard(context) {
  ctx = context;
}

export function clearDashboard() {
  generation += 1;
  $("#panel-dashboard").replaceChildren();
}

export async function showDashboard() {
  const mine = ++generation;
  const root = $("#panel-dashboard");
  const data = ctx.read();
  const activity = el("div", "", "ov-activity-body");
  activity.append(el("p", "Loading activity…", "meta"));
  root.replaceChildren(...render(data, activity));
  wirePreview(data, mine);
  let events = null;
  try {
    events = recentEvents(await api("/api/audit?limit=60"), 8);
  } catch {
    events = null;
  }
  if (mine !== generation) return;
  fillActivity(activity, events);
}

function render(data, activity) {
  const { state, rules, channels, dirStatus } = data;
  const orgName = state.org?.name || "Organization";
  const provider = providerLabel(dirStatus);
  const { active, covered } = coverage(state.employees, state.templates);
  const gaps = coverageGaps(state.employees, state.templates);
  const pct = formatCoveragePct(covered, active);
  const connected = directoryConnected(dirStatus);
  const checklistNode = checklistHidden ? el("div") : setupBlock(checklist(data), (tab) => ctx.go(tab), () => { checklistHidden = true; });
  const channelReady = (channels || []).some((c) => c && (c.delivers === true || c.kind === "ok"));
  if (!connected) {
    const top = el("div", "", "ov-layout ov-empty-top");
    const left = el("div", "", "ov-col ov-col-left");
    const right = el("div", "", "ov-col ov-col-right");
    left.append(checklistNode);
    right.append(coverageEmpty());
    top.append(left, right);
    const lower = el("div", "", "ov-layout");
    const lowerLeft = el("div", "", "ov-col ov-col-left");
    const lowerRight = el("div", "", "ov-col ov-col-right");
    lowerLeft.append(sigPanel(state));
    lowerRight.append(activityBlock(activity, rules, (tab) => ctx.go(tab), { hideDrift: true }));
    lower.append(lowerLeft, lowerRight);
    return [pageHead(orgName, provider, channelReady), top, lower];
  }
  const layout = el("div", "", "ov-layout");
  const left = el("div", "", "ov-col ov-col-left");
  const right = el("div", "", "ov-col ov-col-right");
  left.append(
    sigPanel(state),
    activityBlock(activity, rules, (tab) => ctx.go(tab)),
  );
  right.append(
    coveragePanel({ active, covered, pct, gaps, rules, dirStatus, channels, provider }),
    checklistNode,
  );
  layout.append(left, right);
  return [pageHead(orgName, provider, channelReady), layout];
}

function formatCoveragePct(covered, active) {
  if (!active) return "0";
  return ((covered / active) * 100).toFixed(1).replace(/\.0$/, "");
}

function coverageEmpty() {
  const panel = el("section", "", "ov-cov ov-cov-empty ov-block", { "aria-label": "Coverage" });
  const row = el("div", "", "ov-cov-empty-row");
  row.append(
    el("p", "Connect a directory to see coverage", "meta"),
    button("Connect directory", "btn", () => { location.href = "/directory#connect"; }),
  );
  panel.append(row);
  return panel;
}

function pageHead(orgName, provider, channelReady) {
  const head = el("div", "", "page-head ov-page-head");
  const titles = el("div");
  titles.append(el("h1", "Overview", "page-title"), el("p", `${orgName} · ${provider}`, "page-sub lede"));
  const actions = el("div", "", "head-actions");
  const review = button("Review rollout", "btn primary", () => ctx.go("rollout"));
  if (!channelReady) {
    review.disabled = true;
    review.title = "Enable a delivery channel before reviewing rollout.";
  }
  actions.append(
    button("Sync directory", "btn", () => { location.href = "/directory#sync"; }),
    moreActions(),
    review,
  );
  head.append(titles, actions);
  return head;
}

function moreActions() {
  const wrap = el("div", "", "dropdown-menu ov-more");
  const trigger = button("More actions", "btn", null, {
    "aria-haspopup": "menu", "aria-expanded": "false", id: "ov-more-trigger",
  });
  const pop = el("div", "", "ov-more-pop", { role: "menu", hidden: "", "aria-labelledby": "ov-more-trigger" });
  const items = [
    ["Export coverage report", () => setWarn("Coverage export is not available yet.")],
    ["Preview as licensed user", () => ctx.go("signatures")],
    ["Show last sync result", () => setWarn("Open Directory sync for the latest run details. Sync is not started from Overview.")],
  ];
  for (const [label, fn] of items) {
    pop.append(button(label, "ov-menu-item", () => {
      pop.hidden = true;
      trigger.setAttribute("aria-expanded", "false");
      fn();
    }, { role: "menuitem" }));
  }
  trigger.addEventListener("click", () => {
    const open = pop.hidden;
    pop.hidden = !open;
    trigger.setAttribute("aria-expanded", open ? "true" : "false");
  });
  wrap.append(trigger, pop);
  return wrap;
}

function setWarn(message) {
  const status = $("#status");
  if (!status) return;
  status.hidden = false;
  status.className = "status warn";
  status.textContent = message;
}

function sigPanel(state) {
  const panel = el("section", "", "ov-sig-panel", { "aria-labelledby": "ov-sig-title" });
  const head = el("div", "", "ov-sig-head");
  head.append(el("h2", "Live signature", "eyebrow", { id: "ov-sig-title" }));
  const people = state.employees.filter((e) => e.active !== false);
  const sample = !people.length;
  if (sample) previewEmployeeId = null;
  else if (!previewEmployeeId && people[0]) previewEmployeeId = people[0].id;
  const picker = el("select", "", "ov-user-picker", { "aria-label": "Previewing as licensed user" });
  if (sample) {
    picker.append(el("option", "Alex Sample", "", { value: "" }));
  } else {
    for (const e of people.slice(0, 50)) {
      const label = [e.first_name, e.last_name].filter(Boolean).join(" ") || e.email;
      const opt = el("option", `${label}${e.department ? ` · ${e.department}` : ""}`, "", { value: String(e.id) });
      if (e.id === previewEmployeeId) opt.selected = true;
      picker.append(opt);
    }
  }
  picker.addEventListener("change", () => {
    previewEmployeeId = Number(picker.value) || null;
    refreshLivePreview(previewArgs(state));
  });
  head.append(picker);
  if (sample) head.append(el("span", "Sample", "ov-badge ov-sample-pill"));
  const toolbar = el("div", "", "ov-sig-toolbar");
  toolbar.append(
    seg("Message type", [["full", "New email"], ["compact", "Reply"]], previewVariant, (v) => {
      previewVariant = v;
      refreshLivePreview(previewArgs(state));
    }),
    seg("Preview theme", [["light", "Light"], ["dark", "Dark"]], previewTheme, (v) => {
      previewTheme = v;
      refreshLivePreview(previewArgs(state));
    }),
  );
  const mail = el("div", "", "ov-mail", { "data-theme": previewTheme, "aria-live": "polite" });
  mail.append(el("p", "Select a licensed user to preview.", "meta"));
  const meta = el("div", "", "ov-sig-meta");
  const defaultName = state.templates.find((t) => t.is_default)?.name;
  meta.append(
    el("span", defaultName ? `Template: ${defaultName}` : "No default template yet", "mono ov-sig-meta-text", { id: "ov-sig-meta" }),
    button("Open in designer", "link-btn", () => ctx.go("signatures")),
  );
  panel.append(head, toolbar, mail, meta);
  return panel;
}

function seg(label, choices, value, onChange) {
  const group = el("div", "", "ov-seg", { role: "radiogroup", "aria-label": label });
  for (const [id, text] of choices) {
    group.append(button(text, "ov-seg-btn", () => onChange(id), {
      role: "radio", "aria-checked": id === value ? "true" : "false",
    }));
  }
  return group;
}

function coveragePanel({ active, covered, pct, gaps, rules, dirStatus, channels, provider }) {
  const panel = el("div", "", "ov-cov");
  const labelRow = el("div", "", "hero-label-row");
  labelRow.append(el("h2", "Licensed users covered", "eyebrow", { id: "ov-hero-title" }));
  const healthy = active > 0 && gaps.total === 0;
  labelRow.append(el("span", healthy ? "Healthy" : (active ? "Needs attention" : "Not started"),
    `ov-badge ${healthy ? "status-ok" : "status-warn"}`));
  const figure = el("div", "", "hero-figure");
  figure.append(el("span", num(covered), "hero-num"), el("span", ` / ${num(active)}`, "hero-den"));
  if (active) figure.append(el("span", `${pct}%`, "hero-pct mono"));
  const donePct = active ? Math.max(0, Math.min(100, Math.round((covered / active) * 20) * 5)) : 0;
  const bar = el("div", "", `cov-bar cov-p${donePct}`, {
    role: "img",
    "aria-label": `${num(covered)} of ${num(active)} licensed users covered, ${num(gaps.total)} not covered`,
  });
  bar.append(el("span", "", "cov-seg cov-done"), el("span", "", "cov-seg cov-gap"));
  panel.append(labelRow, figure, bar, notCovered(gaps), covStats({ rules, dirStatus, channels, provider }));
  return panel;
}

function notCovered(gaps) {
  const sec = el("section", "", "nc", { "aria-labelledby": "nc-title" });
  const head = el("div", "", "nc-head");
  const title = el("h3", "", "nc-title", { id: "nc-title" });
  title.append("Not covered ", el("span", String(gaps.total), "nc-total"));
  head.append(title, el("span", "Grouped by reason", "nc-hint"));
  const list = el("ul", "", "nc-list");
  if (!gaps.total) list.append(el("li", "Everyone active has a signature assignment.", "meta nc-empty"));
  for (const g of gaps.groups) {
    if (g.people.length) list.append(ncItem(g, gaps.displayName));
  }
  sec.append(head, list);
  return sec;
}

function ncItem(group, displayName) {
  const li = el("li", "", "nc-item");
  const row = el("div", "", "nc-row");
  const detailId = `nc-${group.id}-detail`;
  const toggle = button("", "nc-toggle", null, {
    "aria-expanded": "false", "aria-controls": detailId, id: `nc-${group.id}`,
  });
  toggle.append(
    el("span", "›", "nc-chev", { "aria-hidden": "true" }),
    el("span", group.label, "nc-label"),
    el("span", String(group.people.length), "nc-count mono"),
  );
  const action = group.href
    ? el("a", group.action, "nc-action", { href: group.href })
    : button(group.action, "nc-action", () => ctx.go(group.route));
  row.append(toggle, action);
  const names = group.people.slice(0, 3).map(displayName).join(", ");
  const more = group.people.length > 3 ? ` and ${group.people.length - 3} more` : "";
  const detail = el("div", "", "nc-detail", { id: detailId, hidden: "" });
  detail.append(el("span", names, "nc-names"));
  if (more) detail.append(el("span", more, "nc-more"));
  toggle.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") === "true";
    toggle.setAttribute("aria-expanded", open ? "false" : "true");
    detail.hidden = open;
  });
  li.append(row, detail);
  return li;
}

function covStats({ rules, dirStatus, channels, provider }) {
  const dl = el("dl", "", "cov-stats", { "aria-label": "Other key figures" });
  const drift = rules?.drift?.changes || 0;
  const driftStat = el("div", "", "cov-stat");
  driftStat.append(el("dt", "Drift to review"));
  const dd = el("dd");
  dd.append(el("span", num(drift), "cov-stat-num"), el("span", ` ${drift === 1 ? "change" : "changes"}`, "cov-stat-unit"));
  if (drift) dd.append(button("Review", "pill-action", () => ctx.go("rules")));
  driftStat.append(dd);
  driftStat.hidden = !drift;

  const prov = el("div", "", "cov-stat cov-stat-provider");
  prov.append(el("dt", provider));
  const connected = directoryConnected(dirStatus);
  const { live, total } = deliveryChannels(channels);
  const pdd = el("dd");
  pdd.append(
    el("span", connected ? "Connected" : "Not connected", `ov-badge ${connected ? "status-ok" : "status-warn"}`),
    el("span", ` · ${live}/${total} delivery channels on`, "cov-stat-unit"),
  );
  prov.append(pdd);

  const rollout = el("div", "", "cov-stat");
  const rdd = el("dd");
  rdd.append(
    el("span", rules ? num(allRules(rules).length) : "—", "cov-stat-num"),
    el("span", " active", "cov-stat-unit"),
  );
  rollout.append(el("dt", "Assignment rules"), rdd);
  rollout.hidden = !rules || allRules(rules).length === 0;
  dl.append(driftStat, prov, rollout);
  return dl;
}

function previewArgs(state) {
  return {
    panel: $("#panel-dashboard .ov-sig-panel"),
    employeeId: previewEmployeeId,
    variant: previewVariant,
    theme: previewTheme,
    generation: () => generation,
    mine: generation,
    templates: state.templates || [],
  };
}

function wirePreview(data, mine) {
  const panel = $("#panel-dashboard .ov-sig-panel");
  if (!panel || mine !== generation) return;
  refreshLivePreview(previewArgs(data.state));
}
