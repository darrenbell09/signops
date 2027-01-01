// Directory sync, Gmail push, and server-side notice in the console shell.
// Directory data is rendered with textContent (never innerHTML).
import { $, api, el, fmtAudit, rawFetch, sandboxFrame, setStatus } from "./common.js";
import { confirmAction } from "./confirm.js";
import { statusPill } from "./directory-connect-ui.js";
import { emptyRow } from "./directory-nav.js";
import { moveIndicator } from "./shell.js";
import { chosenDirectoryProvider, priorProviderNote, providerAttention } from "./overview.js";

export async function syncServerRuleNav() {
  await refreshServerRule();
}

export async function loadDirectory() {
  try {
    await refresh();
  } catch (err) {
    setStatus(err.message, "err");
  }
}

function fmt(ts) {
  return fmtAudit(ts);
}

function runStamp(run) {
  return run?.finished_at || run?.started_at || "";
}

function permissionSummary(provider, permissions) {
  if (!permissions?.length) return "—";
  if (provider === "google") return "Read-only Admin SDK scopes";
  return permissions.join(", ");
}

function scopeUrls(permissions) {
  return (permissions || []).filter((p) => /^https?:\/\//i.test(p));
}

function limitInput(title) {
  const input = el("input", "", "", { type: "number", min: "0", value: "0", title });
  return input;
}

function renderProviders(status) {
  const root = $("#providers");
  root.replaceChildren();
  const p = chosenDirectoryProvider(status);
  if (!p) {
    root.append(el(
      "p",
      "Connect Microsoft 365 or Google Workspace on Setup → Connect, then return here to sync.",
      "meta",
    ));
    return;
  }

  const attention = providerAttention(p);
  const card = el("div", "", "provider-card");
  const head = el("div", "", "provider-card-head");
  head.append(
    el("h2", p.label || runProviderLabel(p.provider)),
    statusPill(attention.pillLabel, attention.pillKind),
  );
  card.append(head);

  const facts = el("dl", "", "provider-facts");
  const last = p.configured && p.last_run
    ? `${p.last_run.status} at ${fmt(runStamp(p.last_run))}`
    : "—";
  facts.append(
    el("dt", "Auth"), el("dd", p.auth_method || "—"),
    el("dt", "Permissions"), el("dd", permissionSummary(p.provider, p.permissions)),
    el("dt", "Last run"), el("dd", last),
  );
  card.append(facts);

  if (attention.certUnreadable) {
    const callout = el("div", "", "provider-warn", { role: "status" });
    callout.append(
      el(
        "p",
        "The Microsoft certificate file can't be read, so the next sync will fail.",
        "provider-warn-text",
      ),
      el("a", "Replace the Microsoft certificate", "link", { href: "/#connect" }),
    );
    card.append(callout);
  }

  const urls = scopeUrls(p.permissions);
  const hasTech = p.missing.length || urls.length || p.warnings.length
    || (!p.configured && p.last_run);
  if (hasTech) {
    const tech = el("details", "", "provider-tech");
    const summary = el("summary", "", "connect-advanced-summary");
    summary.append(
      el("span", "Technical details", "connect-advanced-label"),
      el("span", "", "connect-advanced-chevron", { "aria-hidden": "true" }),
    );
    tech.append(summary);
    const body = el("div", "", "provider-tech-body");
    if (p.missing.length) {
      body.append(el("div", "Missing env vars", "meta"));
      const list = el("ul");
      for (const item of p.missing) list.append(el("li", item));
      body.append(list);
    }
    if (urls.length) {
      body.append(el("div", "Scope URLs", "meta"));
      const list = el("ul");
      for (const item of urls) list.append(el("li", item));
      body.append(list);
    }
    for (const w of p.warnings) body.append(el("div", `Warning: ${w}`));
    if (!p.configured && p.last_run) {
      body.append(el(
        "div",
        `Previous run while credentials were present: ${p.last_run.status} at ${fmt(runStamp(p.last_run))}`,
      ));
    }
    tech.append(body);
    card.append(tech);
  }

  const limits = el("div", "", "provider-limits");
  limits.append(el("p", "Safety limits", "meta"));
  const row = el("div", "", "provider-limits-row");
  const allow = limitInput("Only raise this after confirming the removals are real.");
  const allowLabel = el("label", "Allow deactivations above the safety limit");
  allowLabel.append(allow);
  row.append(allowLabel);
  let allowShared = null;
  let allowDelegateRem = null;
  let confirmEx = null;
  if (p.provider === "m365") {
    allowShared = limitInput("Raise when a first sync would create many new shared mailboxes.");
    const allowSharedLabel = el("label", "Allow shared mailbox creates above the limit");
    allowSharedLabel.append(allowShared);
    row.append(allowSharedLabel);
    allowDelegateRem = limitInput("Raise when Exchange would remove many delegate mappings.");
    const allowDelLabel = el("label", "Allow delegate removals above the limit");
    allowDelLabel.append(allowDelegateRem);
    row.append(allowDelLabel);
  }
  limits.append(row);
  if (p.provider === "m365") {
    confirmEx = el("input", "", "", { type: "checkbox" });
    const confirmExLabel = el("label", "", "check");
    confirmExLabel.append(
      confirmEx,
      document.createTextNode(" Confirm Exchange delegate changes after reviewing a preview"),
    );
    limits.append(confirmExLabel);
  }
  card.append(limits);

  const syncRow = el("div", "", "provider-sync");
  const btn = el("button", "Sync now", "btn primary");
  btn.type = "button";
  btn.disabled = !p.configured;
  if (!p.configured) {
    syncRow.append(el("p", "Connect this directory on Setup → Connect before syncing.", "provider-sync-reason"));
  }
  btn.addEventListener("click", () => syncNow(p.provider, btn, {
    allowDeactivations: Number(allow.value) || 0,
    allowSharedCreates: Number(allowShared?.value) || 0,
    allowDelegateRemovals: Number(allowDelegateRem?.value) || 0,
    confirmExchangeDelegates: Boolean(confirmEx?.checked),
  }));
  syncRow.append(btn);
  card.append(syncRow);
  root.append(card);
}

const RUN_FIELDS = [
  ["created", "Created"],
  ["updated", "Updated"],
  ["unchanged", "Unchanged"],
  ["deactivated", "Deactivated"],
  ["skipped", "Skipped"],
  ["conflicts", "Conflicts"],
  ["groups", "Groups"],
  ["shared_created", "Shared mailboxes added"],
  ["exchange_status", "Exchange"],
  ["skipped_unknown_delegates", "Unknown delegates skipped"],
];

function runProviderLabel(provider) {
  return { m365: "Microsoft 365", google: "Google Workspace" }[provider] || provider;
}

function runSummary(r, currentProvider = "") {
  const bits = [
    `${r.created ?? 0} created`,
    `${r.updated ?? 0} updated`,
    `${r.unchanged ?? 0} unchanged`,
  ];
  if (r.shared_created) bits.push(`${r.shared_created} shared mailbox${r.shared_created === 1 ? "" : "es"} added`);
  if (r.skipped_unknown_delegates) bits.push(`${r.skipped_unknown_delegates} unknown delegate${r.skipped_unknown_delegates === 1 ? "" : "s"} skipped`);
  const provider = runProviderLabel(r.provider);
  return `${provider}${priorProviderNote(r.provider, currentProvider)} · ${r.status} · ${bits.join(", ")} · ${fmt(r.finished_at)}`;
}

function renderRuns(runs, status) {
  const root = $("#runsList");
  root.replaceChildren();
  if (!runs.length) {
    root.append(el("p", "No sync runs yet.", "empty"));
    return;
  }
  const currentProvider = chosenDirectoryProvider(status)?.provider || "";
  for (const r of runs) {
    const row = el("details", "", "run-row");
    const summary = el("summary", "", "run-summary");
    summary.append(el("span", runSummary(r, currentProvider), "run-summary-text"));
    if (r.error) summary.append(el("span", r.error, "run-error"));
    row.append(summary);
    const facts = el("dl", "", "facts run-facts");
    for (const [key, label] of RUN_FIELDS) {
      const value = key === "exchange_status" ? (r.exchange_status || "off") : (r[key] ?? 0);
      if (key === "exchange_status" && value === "off") continue;
      facts.append(el("dt", label), el("dd", String(value)));
    }
    if (r.error) facts.append(el("dt", "Error"), el("dd", r.error));
    row.append(facts);
    if (r.provider === "m365" && r.exchange_status === "preview") {
      const review = el("button", "Review delegates", "btn small");
      review.type = "button";
      review.addEventListener("click", () => openExchangePreview(r));
      row.append(review);
    }
    root.append(row);
  }
}

function permissionPill(raw) {
  const label = String(raw || "Send As");
  const kind = /behalf/i.test(label) ? "Send on Behalf" : "Send As";
  return el("span", kind, "badge exchange-preview-perm");
}

function listPairs(items, emptyLabel) {
  const wrap = el("div", "", "exchange-preview-list");
  if (!items.length) {
    wrap.append(el("p", emptyLabel, "exchange-preview-empty"));
    return wrap;
  }
  const ul = el("ul", "", "exchange-preview-ul");
  for (const item of items) {
    const li = el("li", "", "exchange-preview-row");
    const line = el("span", "", "exchange-preview-line");
    // textContent only — emails come from directory/Exchange.
    line.textContent = `${item.delegate_email} can send as ${item.mailbox_email}`;
    li.append(line, permissionPill(item.permission));
    ul.append(li);
  }
  wrap.append(ul);
  return wrap;
}

function previewSummary(preview, skipped) {
  const adds = Number(preview?.delegate_adds) || 0;
  const removes = Number(preview?.delegate_removes) || 0;
  const unknown = Number(skipped) || 0;
  return `${adds} to add · ${removes} to remove · ${unknown} unknown skipped`;
}

async function openExchangePreview(_run) {
  setStatus("Loading Exchange delegate preview…");
  let data;
  try {
    data = await api("/api/directory/exchange/preview");
  } catch (err) {
    setStatus(err.message, "err");
    return;
  }
  setStatus("");
  const dlg = el("dialog", "", "modal exchange-preview-dialog", {
    "aria-labelledby": "exchangePreviewTitle",
  });
  const preview = data.preview || {};
  dlg.append(el("h2", "Review Exchange delegates", "", { id: "exchangePreviewTitle" }));
  dlg.append(el("p", previewSummary(preview, data.skipped_unknown_delegates), "exchange-preview-summary"));
  dlg.append(el("h3", "Adds", "exchange-preview-h"));
  dlg.append(listPairs(data.adds || [], "No adds."));
  dlg.append(el("h3", "Removes", "exchange-preview-h"));
  dlg.append(listPairs(data.removes || [], "No removes."));
  if (!data.confirm_available) {
    dlg.append(el(
      "p",
      data.fingerprint_matches_stored_preview
        ? "Confirm is not available for this preview."
        : "This live plan no longer matches the stored preview. Run Sync now again to refresh the preview, then confirm.",
      "exchange-preview-summary",
    ));
  }
  const foot = el("div", "", "modal-foot");
  const cancel = el("button", "Cancel", "btn");
  cancel.type = "button";
  cancel.addEventListener("click", () => dlg.close());
  const confirm = el("button", "Confirm", "btn primary");
  confirm.type = "button";
  confirm.disabled = !data.confirm_available;
  confirm.addEventListener("click", async () => {
    confirm.disabled = true;
    cancel.disabled = true;
    try {
      // Existing confirm path: same Origin/CSRF as other POSTs via api().
      const fp = (data.preview_fingerprint || "").trim();
      if (!fp) throw new Error("Missing preview fingerprint; reload Review delegates.");
      const params = new URLSearchParams({
        confirm_exchange_delegates: "1",
        exchange_preview_fingerprint: fp,
      });
      const run = await api(`/api/directory/sync/m365?${params.toString()}`, { method: "POST" });
      dlg.close();
      let msg;
      let level = "ok";
      if (run.status !== "success") {
        msg = `Sync failed: ${run.error || "unknown error"}`;
        level = "err";
      } else if (
        run.exchange_status === "error"
        || run.exchange_status === "blocked"
        || run.exchange_status === "unavailable"
      ) {
        msg = run.error
          ? `Exchange ${run.exchange_status}: ${run.error}`
          : `Exchange ${run.exchange_status}.`;
        level = "err";
      } else if (run.exchange_status === "preview") {
        msg = run.error
          ? `Exchange preview refreshed: ${run.error}`
          : "Exchange preview refreshed; review again before confirming.";
        level = "err";
      } else if (run.exchange_status === "connected") {
        msg = "Sync complete: Exchange connected.";
      } else {
        msg = `Sync complete: Exchange ${run.exchange_status || "—"}.`;
      }
      setStatus(msg, level);
      await refresh();
    } catch (err) {
      setStatus(err.message, "err");
      confirm.disabled = !data.confirm_available;
      cancel.disabled = false;
    }
  });
  foot.append(cancel, confirm);
  dlg.append(foot);
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}

function renderGroups(groups) {
  const body = $("#groupsTable tbody");
  body.replaceChildren();
  for (const g of groups) {
    const tr = el("tr");
    for (const v of [g.source, g.kind, g.name, g.email, g.member_count]) tr.append(el("td", v ?? ""));
    body.append(tr);
  }
  if (!groups.length) emptyRow(body, "No groups or OUs synced yet.");
}

async function refresh() {
  const [status, runs, groups] = await Promise.all([
    api("/api/directory/status"),
    api("/api/directory/runs"),
    api("/api/directory/groups"),
  ]);
  renderProviders(status);
  renderRuns(runs, status);
  renderGroups(groups);
  await refreshGmail(groups);
  await refreshServerRule();
}

function factsCard(title, rows) {
  const card = el("div", "", "card");
  card.append(el("strong", title));
  const facts = el("dl", "", "provider-facts");
  for (const [label, value] of rows) {
    facts.append(el("dt", label), el("dd", value));
  }
  card.append(facts);
  return card;
}

// ---- Gmail signature push (slice 2b) ----------------------------------------

let gmailRun = null; // the current preview run

function option(value, label) {
  const o = el("option", label);
  o.value = String(value);
  return o;
}

async function refreshGmail(groups) {
  const [status, runs, employees] = await Promise.all([
    api("/api/gmail/status"),
    api("/api/gmail/runs"),
    api("/api/employees"),
  ]);
  const root = $("#gmailStatus");
  root.replaceChildren();
  const card = el("div", "", "card");
  card.append(el("strong", `${status.label} — ${status.configured ? "configured" : "not configured"}`));
  card.append(el("div", `Scope: ${status.permissions.join(", ")} (domain-wide delegation)`, "meta"));
  if (status.key_env) card.append(el("div", `Key from: ${status.key_env}`, "meta"));
  card.append(el("div", `Eligible licensed users: ${status.eligible_users} · concurrency ${status.concurrency} · stops at ${status.max_failure_pct}% failures (min 3)`, "meta"));
  if (status.missing.length) card.append(el("div", `Missing env vars: ${status.missing.join(", ")}`, "meta"));
  for (const w of status.warnings) card.append(el("div", `Warning: ${w}`, "meta"));
  root.append(card);

  const form = $("#gmailPreviewForm");
  form.querySelector("button").disabled = !status.configured;
  const gsel = form.group_id;
  gsel.replaceChildren(option("", "—"));
  for (const g of groups.filter((g) => g.source === "google")) {
    gsel.append(option(g.id, `${g.kind}: ${g.name} (${g.member_count})`));
  }
  const usel = form.employee_id;
  usel.replaceChildren(option("", "—"));
  for (const e of employees.filter((e) => e.source === "google" && e.active)) {
    usel.append(option(e.id, e.email));
  }

  const body = $("#gmailRuns tbody");
  body.replaceChildren();
  for (const r of runs) {
    const tr = el("tr");
    for (const v of [
      r.id, `${r.target_kind}${r.target_ref ? ` #${r.target_ref}` : ""}`, r.status, r.targeted,
      r.planned_updates, r.updated, r.unchanged, r.blocked, r.failed, r.not_attempted,
      fmt(r.created_at), r.error_code ? `${r.error_code}: ${r.error}` : "",
    ]) tr.append(el("td", v ?? ""));
    body.append(tr);
  }
  if (!runs.length) emptyRow(body, "No pushes yet.");
}

const WARNING_TEXT = {
  logo_left_out: "logo left out (not a valid https link / not an image type)",
};

function renderPreview(preview) {
  gmailRun = preview.run;
  const r = preview.run;
  $("#gmailPreview").hidden = false;
  $("#gmailSummary").textContent =
    `Run ${r.id}: ${r.targeted} targeted · ${r.planned_updates} to update · ${r.unchanged} unchanged · ` +
    `${r.blocked} blocked · ${r.read_errors} could not be read. Expires ${fmt(r.expires_at)}.`;
  const body = $("#gmailItems tbody");
  body.replaceChildren();
  for (const item of preview.items) {
    const tr = el("tr");
    tr.append(el("td", item.email), el("td", item.action));
    const issues = [item.error_code, ...item.warnings.map((w) => (Object.hasOwn(WARNING_TEXT, w) ? WARNING_TEXT[w] : w))].filter(Boolean).join(", ");
    tr.append(el("td", issues || "—"));
    const cell = el("td");
    if (item.diff.length) {
      const details = el("details");
      details.append(el("summary", `${item.diff.length} diff lines`));
      details.append(el("pre", item.diff.join("\n"))); // textContent: never rendered as HTML
      cell.append(details);
    } else {
      cell.textContent = "—";
    }
    tr.append(cell);
    body.append(tr);
  }
  const pushForm = $("#gmailPushForm");
  pushForm.confirm.value = "";
  pushForm.querySelector("button").disabled = true;
}

$("#gmailPreviewForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const f = event.target;
  const payload = { target: f.target.value };
  if (payload.target === "group") payload.group_id = Number(f.group_id.value) || null;
  if (payload.target === "user") payload.employee_id = Number(f.employee_id.value) || null;
  setStatus("Reading current Gmail signatures…");
  try {
    const preview = await api("/api/gmail/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    renderPreview(preview);
    setStatus(`Preview ready: ${preview.confirm_required} signature(s) would change. Nothing has been written.`, "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#gmailPushForm").addEventListener("input", (event) => {
  const form = event.currentTarget;
  form.querySelector("button").disabled =
    !gmailRun || gmailRun.planned_updates === 0 || Number(form.confirm.value) !== gmailRun.planned_updates;
});

function renderPushResults(detail) {
  const wrap = $("#gmailResults");
  wrap.hidden = false;
  const r = detail.run;
  $("#gmailResultsSummary").textContent =
    `Run ${r.id} ${r.status}: ${r.updated} updated, ${r.unchanged} unchanged, ${r.failed} failed, ` +
    `${r.skipped} skipped, ${r.not_attempted} not attempted.`;
  const body = $("#gmailResultsTable tbody");
  body.replaceChildren();
  for (const row of detail.results.filter((x) => x.action === "update")) {
    const tr = el("tr");
    for (const v of [row.email, row.outcome, row.error_code || "—", fmt(row.finished_at)]) {
      tr.append(el("td", v ?? ""));
    }
    body.append(tr);
  }
}

$("#gmailPushForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!gmailRun) return;
  const btn = event.target.querySelector("button");
  btn.disabled = true;
  setStatus(`Pushing ${gmailRun.planned_updates} signature(s) to Gmail…`);
  try {
    const out = await api(`/api/gmail/runs/${gmailRun.id}/push`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: Number(event.target.confirm.value) }),
    });
    renderPushResults(out);
    const r = out.run;
    setStatus(
      `Push ${r.status}: ${r.updated} updated, ${r.unchanged} unchanged, ${r.failed} failed, ` +
        `${r.skipped} skipped, ${r.not_attempted} not attempted.${r.error ? ` ${r.error}` : ""}`,
      r.status === "completed" && r.failed === 0 ? "ok" : "err",
    );
  } catch (err) {
    setStatus(err.message, "err");
    // A run stopped mid-way (e.g. dwd_not_authorized) still has partial results to show.
    const runId = err.detail?.run_id;
    if (runId) {
      try {
        renderPushResults(await api(`/api/gmail/runs/${encodeURIComponent(runId)}`));
      } catch {
        /* status line already shows the error */
      }
    }
  } finally {
    gmailRun = null;
    $("#gmailPreview").hidden = true;
    await refresh().catch(() => {});
  }
});

async function syncNow(provider, btn, opts = {}) {
  const {
    allowDeactivations = 0,
    allowSharedCreates = 0,
    allowDelegateRemovals = 0,
    confirmExchangeDelegates = false,
  } = opts;
  btn.disabled = true;
  setStatus(`Syncing ${provider}…`);
  try {
    const params = new URLSearchParams();
    if (allowDeactivations > 0) params.set("allow_deactivations", String(allowDeactivations));
    if (allowSharedCreates > 0) params.set("allow_shared_creates", String(allowSharedCreates));
    if (allowDelegateRemovals > 0) params.set("allow_delegate_removals", String(allowDelegateRemovals));
    if (confirmExchangeDelegates) {
      params.set("confirm_exchange_delegates", "1");
      try {
        const preview = await api("/api/directory/exchange/preview");
        const fp = (preview.preview_fingerprint || "").trim();
        if (fp) params.set("exchange_preview_fingerprint", fp);
      } catch {
        /* sync POST will fail closed if fingerprint is missing */
      }
    }
    const qs = params.toString() ? `?${params.toString()}` : "";
    const run = await api(`/api/directory/sync/${encodeURIComponent(provider)}${qs}`, { method: "POST" });
    const exLine = run.exchange_status && run.exchange_status !== "off"
      ? ` Exchange: ${run.exchange_status}.`
      : "";
    setStatus(
      run.status === "success"
        ? `Sync complete: ${run.created} created, ${run.updated} updated, ${run.deactivated} deactivated, `
          + `${run.shared_created ?? 0} shared created.${exLine}`
        : `Sync failed: ${run.error}`,
      run.status === "success" ? "ok" : "err",
    );
    await refresh();
  } catch (err) {
    setStatus(err.message, "err");
  } finally {
    btn.disabled = false;
  }
}

// ---- Server-side legal notice (slice 3a M365 + 3b Google Workspace) -------------------------
// Admin-only and behind SERVER_RULE_ENABLED: a 404 (flag off) or 403 (viewer) hides the panel.
// The preview is shown only in a sandboxed iframe (no scripts, opaque origin), never innerHTML.

let googleFooter = null; // last successful /api/server-rule/google payload for copy buttons

function showServerRulePlatform(platform) {
  const m365 = platform === "m365";
  $("#serverRuleM365").hidden = !m365;
  $("#serverRuleGoogle").hidden = m365;
  $("#serverRuleTabM365").classList.toggle("active", m365);
  $("#serverRuleTabGoogle").classList.toggle("active", !m365);
  moveIndicator($(".server-rule-platform-tabs"));
  $("#serverRuleTabM365").setAttribute("aria-selected", m365 ? "true" : "false");
  $("#serverRuleTabGoogle").setAttribute("aria-selected", m365 ? "false" : "true");
}

$("#serverRuleTabM365").addEventListener("click", () => {
  showServerRulePlatform("m365");
  if (location.hash !== "#serverRule") history.replaceState(null, "", "#serverRule");
});
$("#serverRuleTabGoogle").addEventListener("click", () => {
  showServerRulePlatform("google");
  if (location.hash !== "#serverRuleGoogle") history.replaceState(null, "", "#serverRuleGoogle");
  refreshServerRuleGoogle().catch((err) => setStatus(err.message, "err"));
});

function setServerRuleAvailable(on) {
  const panel = $("#panel-serverRule");
  const tab = $('[data-tab="serverRule"]');
  if (panel) panel.hidden = !on;
  if (tab) tab.hidden = !on;
  if (!on && (location.hash === "#serverRule" || location.hash === "#serverRuleGoogle")) {
    location.hash = "#rollout";
  }
}

async function refreshServerRule() {
  let status;
  try {
    status = await api("/api/server-rule/status");
  } catch {
    // 404 (flag off) or 403 (viewer): hide the panel and its tab, same as the old Directory page.
    setServerRuleAvailable(false);
    return;
  }
  setServerRuleAvailable(true);
  const google = location.hash === "#serverRuleGoogle";
  showServerRulePlatform(google ? "google" : "m365");
  const root = $("#serverRuleStatus");
  root.replaceChildren();
  const n = status.notice;
  root.append(factsCard(`Rule: ${status.rule_name}`, [
    ["Legal notice", n ? `${n.title} (version ${n.version})` : "No active legal notice"],
    ["Legal marker", status.marker.state === "set"
      ? `Set (ends ${status.marker.hint})`
      : "Not set. Generate it before generating scripts."],
  ]));
  const btn = $("#serverRuleMarker");
  btn.textContent = status.marker.state === "set" ? "Rotate marker" : "Generate marker";
  btn.dataset.rotate = status.marker.state === "set" ? "1" : "";
  $("#serverRuleMarkerNote").textContent = status.marker.state === "set"
    ? "Rotate only if the marker leaked, then run 30-update-rule.ps1 right away."
    : "";
  const preview = $("#serverRulePreview");
  preview.replaceChildren();
  $("#serverRulePreviewNote").textContent = status.preview_error ? status.preview_error.message : "";
  if (status.preview_html) {
    preview.append(sandboxFrame(status.preview_html, "Legal notice preview"));
  }
  if (google) await refreshServerRuleGoogle();
}

async function rotateOrGenerateMarker(rotate, afterOk) {
  if (rotate && !(await confirmAction({
    title: "Rotate the legal marker?",
    message: "Update Microsoft 365 scripts (30-update-rule.ps1) and the Google Content compliance Not contains expressions right after, or messages get the notice twice until you do.",
    action: "Rotate marker",
    danger: true,
  }))) return;
  try {
    await api("/api/server-rule/marker", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rotate }),
    });
    setStatus(rotate
      ? "Marker rotated. Update Exchange scripts and the Google Not contains expressions."
      : "Marker generated.", "ok");
    await afterOk();
  } catch (err) {
    setStatus(err.message, "err");
  }
}

$("#serverRuleMarker").addEventListener("click", async (event) => {
  await rotateOrGenerateMarker(!!event.target.dataset.rotate, async () => {
    await refreshServerRule();
    if (!$("#serverRuleGoogle").hidden) await refreshServerRuleGoogle();
  });
});

$("#serverRuleGoogleMarker").addEventListener("click", async (event) => {
  await rotateOrGenerateMarker(!!event.target.dataset.rotate, async () => {
    await refreshServerRule();
    await refreshServerRuleGoogle();
  });
});

function googleQuery() {
  const f = $("#serverRuleGoogleForm");
  const params = new URLSearchParams();
  const ou = (f.pilot_ou.value || "").trim();
  if (ou) params.set("pilot_ou", ou);
  params.set("legacy_marker_exception", f.legacy_marker_exception.checked ? "true" : "false");
  return params.toString();
}

function setGoogleCopyEnabled(on) {
  for (const id of ["serverRuleGoogleCopyHtml", "serverRuleGoogleCopyPlain", "serverRuleGoogleCopyMarker"]) {
    $(`#${id}`).disabled = !on;
  }
}

async function copyText(value, label) {
  try {
    await navigator.clipboard.writeText(value);
    setStatus(`Copied ${label}.`, "ok");
  } catch {
    setStatus(`Couldn't copy ${label}. Select and copy from the preview instead.`, "err");
  }
}

async function refreshServerRuleGoogle() {
  const q = googleQuery();
  const data = await api(`/api/server-rule/google${q ? `?${q}` : ""}`);
  googleFooter = data.footer_html ? data : null;
  const root = $("#serverRuleGoogleStatus");
  root.replaceChildren();
  const n = data.notice;
  const rows = [
    ["Legal notice", n ? `${n.title} (version ${n.version})` : "No active legal notice"],
    ["Legal marker", data.marker.state === "set"
      ? `Set (ends ${data.marker.hint})`
      : "Not set. Generate it before downloading the runbook."],
  ];
  if (data.scope) rows.push(["Scope", data.scope.label]);
  if (data.zero_extra_permissions) {
    rows.push(["Permissions", "SignOps needs zero extra Google Workspace permissions for this path."]);
  }
  for (const w of data.warnings || []) rows.push(["Warning", w]);
  root.append(factsCard(`Rule: ${data.rule_description}`, rows));

  const btn = $("#serverRuleGoogleMarker");
  btn.textContent = data.marker.state === "set" ? "Rotate marker" : "Generate marker";
  btn.dataset.rotate = data.marker.state === "set" ? "1" : "";
  $("#serverRuleGoogleMarkerNote").textContent = data.marker.state === "set"
    ? "Rotate only if the marker leaked, then update the Google Not contains expressions."
    : "";

  const preview = $("#serverRuleGooglePreview");
  preview.replaceChildren();
  $("#serverRuleGooglePreviewNote").textContent = data.preview_error ? data.preview_error.message : "";
  const plainWrap = $("#serverRuleGooglePlainWrap");
  const plain = $("#serverRuleGooglePlain");
  if (data.footer_html) {
    preview.append(sandboxFrame(data.footer_html, "Google Append footer preview"));
    plainWrap.hidden = false;
    plain.textContent = data.footer_plain || "";
    setGoogleCopyEnabled(true);
  } else {
    plainWrap.hidden = true;
    plain.textContent = "";
    setGoogleCopyEnabled(false);
  }

  const config = $("#serverRuleGoogleConfig");
  config.replaceChildren();
  if (data.dedup_expressions?.length) {
    const dedup = el("div", "", "card");
    dedup.append(el("strong", "Dedup expressions (Content compliance)"));
    dedup.append(el("div", 'If ALL of the following match → Advanced content match', "meta"));
    for (const expr of data.dedup_expressions) {
      dedup.append(el("div", `${expr.location} → ${expr.match_type}: ${expr.content}`, "meta"));
    }
    config.append(dedup);
  }
  if (data.checklist?.length) {
    const steps = el("div", "", "card");
    steps.append(el("strong", "Setup / pilot checklist"));
    const ol = document.createElement("ol");
    ol.className = "meta";
    for (const step of data.checklist) {
      const li = document.createElement("li");
      li.textContent = step;
      ol.append(li);
    }
    steps.append(ol);
    config.append(steps);
  }
  if (data.rollback?.length) {
    const rb = el("div", "", "card");
    rb.append(el("strong", "Rollback"));
    const ol = document.createElement("ol");
    ol.className = "meta";
    for (const step of data.rollback) {
      const li = document.createElement("li");
      li.textContent = step;
      ol.append(li);
    }
    rb.append(ol);
    config.append(rb);
  }
}

$("#serverRuleGoogleCopyHtml").addEventListener("click", () => {
  if (googleFooter?.footer_html) copyText(googleFooter.footer_html, "footer HTML");
});
$("#serverRuleGoogleCopyPlain").addEventListener("click", () => {
  if (googleFooter?.footer_plain) copyText(googleFooter.footer_plain, "plain-text footer");
});
$("#serverRuleGoogleCopyMarker").addEventListener("click", () => {
  const marker = googleFooter?.dedup_expressions?.[0]?.content;
  if (marker) copyText(marker, "dedup marker");
});

$("#serverRuleGoogleForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await refreshServerRuleGoogle();
    setStatus("Google Workspace preview updated.", "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#serverRuleGoogleBundle").addEventListener("click", async () => {
  try {
    const q = googleQuery();
    const res = await rawFetch(`/api/server-rule/google/bundle${q ? `?${q}` : ""}`);
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const data = await res.json();
        detail = data?.detail?.message || data?.detail || detail;
      } catch { /* keep statusText */ }
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    const text = await res.text();
    downloadText("signops-google-legal-notice.md", text);
    setStatus("Downloaded Google Workspace runbook.", "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// datetime-local gives "YYYY-MM-DDTHH:MM" with no zone. The field is labelled UTC and the
// digits are sent as typed: the server and the script both read yyyyMMddHHmm as UTC.
function expiryDigits(value) {
  const digits = String(value || "").replace(/\D/g, "");
  return digits ? digits.slice(0, 12) : null;
}

function downloadText(name, content) {
  const url = URL.createObjectURL(new Blob([content], { type: "text/plain;charset=utf-8" }));
  const a = el("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  // Some browsers start the download after click() returns; revoking at once can cancel it.
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

$("#serverRuleForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const f = event.target;
  const list = $("#serverRuleFiles");
  list.replaceChildren();
  try {
    const data = await api("/api/server-rule/scripts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        group: f.group.value,
        priority: Number(f.priority.value),
        expiry: expiryDigits(f.expiry.value),
        clear_expiry: f.clear_expiry.checked,
        legacy_marker_exception: f.legacy_marker_exception.checked,
      }),
    });
    for (const file of data.files) {
      const li = el("li", "", "card");
      li.append(el("strong", file.name), " ");
      const b = el("button", "Download", "btn");
      b.type = "button";
      b.addEventListener("click", () => downloadText(file.name, file.content));
      li.append(b);
      list.append(li);
    }
    setStatus(`Generated ${data.files.length} scripts for notice version ${data.notice_version}. Run them in order.`, "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

