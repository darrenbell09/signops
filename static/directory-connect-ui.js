// Presentational helpers for /#connect. No API calls; textContent only for untrusted strings.

import { button, el } from "./common.js";

export const GOOGLE_DWD_WARNING =
  "Token Creator plus domain-wide delegation can change Gmail settings for every user in the domain. Grant Token Creator only to the SignOps runtime identity.";

export function clear(node) {
  node.replaceChildren();
}

export function para(text, className = "meta") {
  return el("p", text, className);
}

export function copyText(text, setStatus, label = "Copied.") {
  if (!text) return;
  navigator.clipboard.writeText(text).then(
    () => setStatus(label, "ok"),
    () => setStatus("Copy failed. Select the text and copy it manually.", "err"),
  );
}

export function downloadPs1(script, filename = "signops-m365-connect.ps1") {
  const blob = new Blob([script], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = el("a", "", "", { href: url, download: filename });
  document.body.append(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function progress(steps, current) {
  const list = el("ol", "", "connect-progress");
  steps.forEach((label, i) => {
    const n = i + 1;
    let state = "upcoming";
    if (n < current) state = "done";
    else if (n === current) state = "current";
    const item = el("li", "", `connect-progress-item is-${state}`);
    const mark = el("span", state === "done" ? "✓" : String(n), "connect-progress-num", {
      "aria-hidden": "true",
    });
    item.append(mark, el("span", label, "connect-progress-label"));
    list.append(item);
  });
  return list;
}

export function scriptBlock(script, setStatus, opts = {}) {
  const title = opts.title || "PowerShell script";
  const filename = opts.filename || "signops-m365-connect.ps1";
  const wrap = el("div", "", "connect-script");
  const head = el("div", "", "connect-script-head");
  head.append(
    el("span", title, "connect-script-title"),
    button("Copy", "btn ghost small connect-script-btn", () => copyText(script, setStatus, "Script copied.")),
  );
  if (opts.download !== false) {
    head.append(
      button("Download .ps1", "btn ghost small connect-script-btn", () => downloadPs1(script, filename)),
    );
  }
  wrap.append(head, el("pre", script, "connect-script-body"));
  return wrap;
}

export function commandBlock(text, setStatus) {
  const wrap = el("div", "", "connect-script");
  const head = el("div", "", "connect-script-head");
  head.append(
    el("span", "Cloud Shell command", "connect-script-title"),
    button("Copy", "btn ghost small connect-script-btn", () => copyText(text, setStatus, "Command copied.")),
  );
  wrap.append(head, el("pre", text, "connect-script-body connect-script-body-short"));
  return wrap;
}

export function warnCallout(text) {
  return el("p", text, "connect-callout");
}

export function readonlyMono(text, setStatus) {
  const row = el("div", "", "connect-readonly");
  row.append(
    el("code", text || "Not set on this host", "connect-mono"),
    button("Copy", "btn ghost small", () => copyText(text, setStatus), text ? {} : { disabled: true }),
  );
  return row;
}

export function failClosedBanner(go) {
  const banner = el("div", "", "connect-warn", { role: "status" });
  banner.append(para("This host can't store connection settings, so directory connect is off.", "connect-warn-text"));
  const actions = el("div", "", "connect-warn-actions");
  actions.append(
    button("Open setup guide", "btn primary", () => go("setup")),
    button("Use CSV instead", "btn", () => go("people")),
  );
  banner.append(actions);
  return banner;
}

export function disclosure(label, bodyNodes, className = "connect-advanced") {
  const details = el("details", "", className);
  const summary = el("summary", "", "connect-advanced-summary");
  summary.append(el("span", label, "connect-advanced-label"), el("span", "", "connect-advanced-chevron", { "aria-hidden": "true" }));
  details.append(summary);
  const body = el("div", "", "connect-advanced-body");
  for (const node of bodyNodes) body.append(node);
  details.append(body);
  return details;
}

export function advancedDisclosure() {
  return disclosure("Advanced", [
    el("strong", "Already configured on the server?"),
    para(
      "Set M365_TENANT_ID, M365_CLIENT_ID and M365_CLIENT_CERT_PATH (or the Google keyless variables) in the environment on a durable host. See docs/self-hosted-setup.md and docs/troubleshooting.md.",
    ),
    para("Ephemeral or serverless hosts need DATABASE_URL on durable storage before Connect can finish."),
  ]);
}

export function statusPill(label, kind = "") {
  const cls = kind ? `badge status-badge ${kind}` : "badge status-badge";
  return el("span", label, cls);
}
