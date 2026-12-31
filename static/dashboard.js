// Dashboard: the landing screen. Read-only; every action navigates elsewhere.
import { $, api, button, el, fmt, num, plural } from "./common.js";
import { auditLabel, recentEvents } from "./audit.js";
import { pageHead, row, section } from "./ui.js";
import { allRules, checklist, coverage, deliveryChannels } from "./overview.js";

let ctx = null;
let generation = 0;
let checklistHidden = false;

export function initDashboard(context) {
  ctx = context;
}

// Drop any response still in flight and clear tenant data from the page.
export function clearDashboard() {
  generation += 1;
  $("#panel-dashboard").replaceChildren();
}

export async function showDashboard() {
  const mine = ++generation;
  const root = $("#panel-dashboard");
  const data = ctx.read();
  const activity = el("div", "", "rows");
  activity.append(el("p", "Loading activity…", "meta"));
  root.replaceChildren(...render(data, activity));
  let events = null;
  try {
    events = recentEvents(await api("/api/audit?limit=60"), 6);
  } catch {
    events = null;
  }
  if (mine !== generation) return;
  if (!events) activity.replaceChildren(el("p", "Activity is unavailable.", "meta"));
  else if (!events.length) activity.replaceChildren(el("p", "No admin activity yet.", "meta"));
  else activity.replaceChildren(...events.map((e) => row(auditLabel(e.action), e.actor, el("span", fmt(e.created_at), "meta nowrap"))));
}

function render(data, activity) {
  const { state, rules, channels } = data;
  const { active, covered } = coverage(state.employees, state.templates);

  const head = pageHead("Overview", `Signature coverage and delivery for ${state.org.name}.`,
    button("Open setup", "btn", () => ctx.go("setup")), button("Open signatures", "btn primary", () => ctx.go("signatures")));
  const out = [head];
  if (rules?.drift) {
    const box = el("div", "", "status warn banner", { role: "region", "aria-label": "Pending drift" });
    box.append(el("span", `Pending drift: ${plural(rules.drift.changes, "licensed user")} would change signature. Nothing changes until you review it.`),
      button("Review drift", "btn", () => ctx.go("rules")));
    out.push(box);
  }

  const { live, total } = deliveryChannels(channels);
  const metrics = el("dl", "", "metrics");
  metrics.append(
    metric("Licensed users covered", `${num(covered)} / ${num(active)}`),
    metric("Signatures", num(state.templates.length)),
    metric("Assignment rules", rules ? num(allRules(rules).length) : "—"),
    metric("Delivery channels on", `${live} / ${total}`),
  );
  out.push(metrics);

  const left = el("div");
  const right = el("div");
  if (!checklistHidden) left.append(checklistSection(checklist(data)));
  left.append(section("Recent activity", button("View audit log", "link", () => ctx.go("audit")), activity));
  const list = el("div", "", "rows");
  if (!channels.length) list.append(el("p", "Connect a directory to see delivery channels.", "meta"));
  else list.append(...channels.map((c) => row(c.name, c.delivers ? "" : "Legal footer only", el("span", c.label, `badge ${c.kind}`.trim()))));
  right.append(section("Delivery", button("Manage", "link", () => ctx.go("rollout")), list));
  const grid = el("div", "", "split");
  grid.append(left, right);
  out.push(grid);
  return out;
}

function metric(label, value) {
  const box = el("div");
  box.append(el("dt", label), el("dd", value));
  return box;
}

function checklistSection(items) {
  const done = items.filter((i) => i.done).length;
  const next = items.find((i) => !i.done);
  const list = el("ol", "", "rows checklist");
  for (const item of items) {
    const li = el("li", "", `row${item.done ? " is-done" : ""}`);
    li.append(el("span", item.done ? "✓" : "", "tick", { "aria-hidden": "true" }), el("span", item.title, "row-text"));
    if (item.done) li.append(el("span", "Done", "meta"));
    else if (item.href) li.append(el("a", item.action, item === next ? "btn small" : "link", { href: item.href }));
    else if (item.route) li.append(button(item.action, item === next ? "btn small" : "link", () => ctx.go(item.route)));
    else li.append(el("span", item.action, "meta"));
    list.append(li);
  }
  const aside = next
    ? el("span", `${done} of ${items.length} done`, "meta")
    : button("Hide checklist", "link", () => { checklistHidden = true; sec.remove(); });
  const sec = section("Setup checklist", aside, list);
  return sec;
}
