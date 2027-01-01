// Overview lower panels and live signature preview helpers.
import { $, api, button, el, fmtAudit, parseTs, plural, sandboxFrame } from "./common.js";
import { auditLabel } from "./audit.js";

// Designer dark remap (#53): light text, muted labels, lightened brand green, dark surface.
const DARK_PREVIEW_CSS = `
html,body{margin:0;background:#1C2426!important;color:#E8EEF2!important;color-scheme:dark;}
table{background:#1C2426!important;}
td,span,p,div,font{color:#C5D0D2!important;}
td[style*="font-weight:bold"],span[style*="font-weight:bold"],
td[style*="font-weight: bold"],span[style*="font-weight: bold"]{color:#E8EEF2!important;}
a,a span{color:#7DD3C7!important;}
.so-ink,.so-ink a{color:#E8EEF2!important;}
.so-muted{color:#C5D0D2!important;}
.so-primary,.so-link,.so-accent,.so-primary a,.so-link a,.so-accent a{color:#7DD3C7!important;}
.so-rule,hr{border-color:#3D4A46!important;border-top-color:#3D4A46!important;background:#3D4A46!important;}
`;

export function darkPreviewHtml(html) {
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><style>${DARK_PREVIEW_CSS}</style></head><body>${html || ""}</body></html>`;
}

export function activityBlock(activity, rules, go, { hideDrift = false } = {}) {
  const sec = el("section", "", "block ov-block", { "aria-labelledby": "activity-title" });
  const head = el("div", "", "block-head");
  head.append(
    el("h2", "Activity", "block-title", { id: "activity-title" }),
    button("View audit log", "link-quiet", () => go("audit")),
  );
  const tabs = el("div", "", "ov-tabs");
  const tablist = el("div", "", "ov-tablist", { role: "tablist", "aria-label": "Activity views" });
  const driftCount = rules?.drift?.changes || 0;
  const tabRecent = button("Recent activity", "ov-tab", null, {
    role: "tab", id: "tab-activity", "aria-controls": "panel-activity", "aria-selected": "true",
  });
  const tabDrift = button("", "ov-tab", null, {
    role: "tab", id: "tab-drift", "aria-controls": "panel-drift", "aria-selected": "false", tabindex: "-1",
  });
  tabDrift.append("Drift queue ", el("span", String(driftCount), "tab-count mono"));
  tabDrift.hidden = hideDrift || !driftCount;
  const panelRecent = el("div", "", "ov-tabpanel", {
    role: "tabpanel", id: "panel-activity", "aria-labelledby": "tab-activity",
  });
  panelRecent.append(activity);
  const panelDrift = el("div", "", "ov-tabpanel", {
    role: "tabpanel", id: "panel-drift", "aria-labelledby": "tab-drift", hidden: "",
  });
  if (driftCount) {
    panelDrift.append(el("p", `${plural(driftCount, "licensed user")} would change signature. Nothing applies until you review.`, "meta"));
    panelDrift.append(button("Review drift", "btn", () => go("rules")));
  } else {
    panelDrift.append(el("p", "No drift waiting for review.", "meta"));
  }
  const select = (recent) => {
    tabRecent.setAttribute("aria-selected", recent ? "true" : "false");
    tabDrift.setAttribute("aria-selected", recent ? "false" : "true");
    tabRecent.tabIndex = recent ? 0 : -1;
    tabDrift.tabIndex = recent ? -1 : 0;
    panelRecent.hidden = !recent;
    panelDrift.hidden = recent;
  };
  tabRecent.addEventListener("click", () => select(true));
  tabDrift.addEventListener("click", () => select(false));
  tablist.append(tabRecent, tabDrift);
  tabs.append(tablist, panelRecent, panelDrift);
  sec.append(head, tabs);
  return sec;
}

export function setupBlock(items, go, onHide) {
  const done = items.filter((i) => i.done).length;
  const sec = el("section", "", "block ov-block", { "aria-labelledby": "setup-title" });
  const head = el("div", "", "block-head");
  head.append(
    el("h2", "Setup checklist", "block-title", { id: "setup-title" }),
    el("span", `${done} of ${items.length} done`, "mono block-meta"),
  );
  const list = el("ol", "", "checks");
  const next = items.find((i) => !i.done);
  for (const item of items) {
    const li = el("li", "", `check${item.done ? " is-done" : ""}${item === next ? " is-next" : ""}`);
    li.append(
      el("span", item.done ? "✓" : "", "check-mark", { "aria-hidden": "true" }),
      el("span", item.title, "check-label"),
    );
    if (item.done) li.append(el("span", "Done", "check-meta"));
    else if (item.href) li.append(el("a", item.action, item === next ? "link-btn" : "link-quiet", { href: item.href }));
    else if (item.route) li.append(button(item.action, item === next ? "link-btn" : "link-quiet", () => go(item.route)));
    else li.append(el("span", item.action, "check-meta"));
    list.append(li);
  }
  if (!next) head.append(button("Hide checklist", "link-quiet", () => { onHide(); sec.remove(); }));
  sec.append(head, list);
  return sec;
}

export function fillActivity(activity, events) {
  if (!events) {
    activity.replaceChildren(el("p", "Activity is unavailable.", "meta"));
    return;
  }
  if (!events.length) {
    activity.replaceChildren(el("p", "No admin activity yet.", "meta"));
    return;
  }
  const table = el("table", "", "table activity-table");
  const body = el("tbody");
  for (const e of events) {
    const tr = el("tr");
    const title = el("td", "", "ev");
    title.append(el("span", auditLabel(e.action), "ev-title"), el("span", e.actor || "—", "ev-actor"));
    const result = el("td");
    result.append(el("span", "Logged", "ov-badge"));
    const when = el("td", "", "num mono when");
    const d = parseTs(e.created_at);
    if (d) when.append(el("time", fmtAudit(e.created_at), "", { datetime: d.toISOString() }));
    else when.append(document.createTextNode("—"));
    tr.append(title, result, when);
    body.append(tr);
  }
  table.append(body);
  activity.replaceChildren(table);
}

export async function refreshLivePreview({
  panel, employeeId, variant, theme, generation, mine, templates,
}) {
  if (!panel) return;
  const mail = panel.querySelector(".ov-mail");
  if (!mail) return;
  mail.dataset.theme = theme;
  for (const group of panel.querySelectorAll(".ov-seg")) {
    const buttons = [...group.querySelectorAll(".ov-seg-btn")];
    const isVariant = group.getAttribute("aria-label") === "Message type";
    const current = isVariant ? variant : theme;
    const ids = isVariant ? ["full", "compact"] : ["light", "dark"];
    buttons.forEach((b, i) => b.setAttribute("aria-checked", ids[i] === current ? "true" : "false"));
  }
  mail.replaceChildren(el("p", "Loading preview…", "meta"));
  try {
    const tpl = templates.find((t) => t.is_default) || templates[0];
    const data = employeeId
      ? await api(`/api/employees/${employeeId}/signature?include_legal=1&variant=${encodeURIComponent(variant)}`)
      : tpl
        ? await api(`/api/templates/${tpl.id}/preview?include_legal=1&variant=${encodeURIComponent(variant)}`)
        : null;
    if (!data) {
      mail.replaceChildren(el("p", "Choose a default signature to preview Alex Sample.", "meta"));
      return;
    }
    if (mine !== generation()) return;
    const html = data.preview_html || data.html;
    const frame = sandboxFrame(
      theme === "dark" ? darkPreviewHtml(html) : html,
      "Live signature preview",
      `sandbox-frame ov-sig-frame${theme === "dark" ? " ov-sig-frame-dark" : ""}${variant === "compact" ? " ov-sig-frame-reply" : ""}`,
    );
    frame.setAttribute("scrolling", "no");
    mail.replaceChildren(frame);
    const meta = $("#ov-sig-meta");
    if (meta) {
      const name = templates.find((t) => t.is_default)?.name || templates[0]?.name;
      meta.textContent = name ? `Template: ${name}` : "Signature preview";
    }
  } catch (err) {
    if (mine !== generation()) return;
    mail.replaceChildren(el("p", `Preview unavailable: ${err.message}`, "meta err-text"));
  }
}
