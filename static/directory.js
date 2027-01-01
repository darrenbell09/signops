// Directory sync admin page. All directory data is rendered with textContent (never
// innerHTML) because names and group titles come from an external system.
import { endSession, reloadWhenRestored, sandboxFrame, SIGN_OUT_FAILED } from "./common.js";
import { confirmAction } from "./confirm.js";
import { emptyRow, initSections } from "./directory-nav.js?v=connect-3";
import { moveIndicator } from "./shell.js";

// Connect lives in the console shell at /#connect — keep legacy bookmarks working.
if (location.hash === "#connect") {
  location.replace("/#connect");
}

const $ = (sel, root = document) => root.querySelector(sel);

let adminToken = ""; // memory only; never written to storage
let csrfToken = ""; // session CSRF (IT sign-in or first-admin local); the cookie itself is HttpOnly
let localSession = false;

// The session ended while the page was open: reloading drops the loaded data.
function sessionLost(status) {
  if (status !== 401 || !csrfToken) return;
  csrfToken = "";
  $("#signOutBtn").hidden = true;
  if (document.body.classList.contains("is-ready")) window.location.reload();
}

function setStatus(message, kind = "") {
  const el = $("#status");
  el.hidden = !message;
  el.textContent = message || "";
  el.className = `status ${kind}`.trim();
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (adminToken) headers.Authorization = `Bearer ${adminToken}`;
  const method = String(options.method || "GET").toUpperCase();
  if (csrfToken && !["GET", "HEAD", "OPTIONS"].includes(method)) headers["X-CSRF-Token"] = csrfToken;
  const res = await fetch(path, { ...options, headers, cache: "no-store" });
  const text = await res.text();
  let data;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    sessionLost(res.status);
    const detail = data?.detail || res.statusText;
    if (detail && typeof detail === "object" && detail.message) {
      const err = new Error(detail.code ? `${detail.code}: ${detail.message}` : detail.message);
      err.detail = detail; // e.g. {code, message, run_id} for a run stopped mid-way
      throw err;
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

function el(tag, text = "", className = "", attrs = {}) {
  const node = document.createElement(tag);
  if (text !== "") node.textContent = String(text);
  if (className) node.className = className;
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k === "disabled") {
      node.disabled = Boolean(v);
      continue;
    }
    if (k === "checked") {
      node.checked = Boolean(v);
      continue;
    }
    node.setAttribute(k, v === true ? "" : String(v));
  }
  return node;
}

function fmt(ts) {
  if (!ts) return "—";
  const stamped = /[zZ]|[+-]\d\d:?\d\d$/.test(ts) ? ts : `${ts}Z`;
  const d = new Date(stamped);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function renderProviders(status) {
  const root = $("#providers");
  root.replaceChildren();
  for (const p of status.providers) {
    const card = el("div", "", "card");
    card.append(el("strong", `${p.label} — ${p.configured ? "configured" : "not configured"}`));
    card.append(el("div", `Auth: ${p.auth_method || "—"}`, "meta"));
    card.append(el("div", `Read-only permissions: ${p.permissions.join(", ")}`, "meta"));
    if (p.missing.length) card.append(el("div", `Missing env vars: ${p.missing.join(", ")}`, "meta"));
    for (const w of p.warnings) card.append(el("div", `Warning: ${w}`, "meta"));
    if (p.last_run) {
      const r = p.last_run;
      card.append(
        el("div", `Last run: ${r.status} at ${fmt(r.finished_at || r.started_at)}`, "meta"),
      );
    }
    const allow = el("input");
    allow.type = "number";
    allow.min = "0";
    allow.value = "0";
    allow.title = "Only raise this after confirming the removals are real.";
    const allowLabel = el("label", "Allow deactivations above the safety limit: ", "meta");
    allowLabel.append(allow);
    card.append(allowLabel);
    let allowShared = null;
    let allowDelegateRem = null;
    let confirmEx = null;
    if (p.provider === "m365") {
      allowShared = el("input");
      allowShared.type = "number";
      allowShared.min = "0";
      allowShared.value = "0";
      allowShared.title = "Raise when a first sync would create many new shared mailboxes.";
      const allowSharedLabel = el("label", "Allow shared mailbox creates above the limit: ", "meta");
      allowSharedLabel.append(allowShared);
      card.append(allowSharedLabel);
      allowDelegateRem = el("input");
      allowDelegateRem.type = "number";
      allowDelegateRem.min = "0";
      allowDelegateRem.value = "0";
      allowDelegateRem.title = "Raise when Exchange would remove many delegate mappings.";
      const allowDelLabel = el("label", "Allow Exchange delegate removals above the limit: ", "meta");
      allowDelLabel.append(allowDelegateRem);
      card.append(allowDelLabel);
      confirmEx = el("input", "", "", { type: "checkbox" });
      confirmEx.type = "checkbox";
      const confirmExLabel = el("label", "", "check meta");
      confirmExLabel.append(
        confirmEx,
        document.createTextNode(" Confirm Exchange delegate changes after reviewing a preview"),
      );
      card.append(confirmExLabel);
    }
    const btn = el("button", "Sync now", "btn primary");
    btn.type = "button";
    btn.disabled = !p.configured;
    btn.addEventListener("click", () => syncNow(p.provider, btn, {
      allowDeactivations: Number(allow.value) || 0,
      allowSharedCreates: Number(allowShared?.value) || 0,
      allowDelegateRemovals: Number(allowDelegateRem?.value) || 0,
      confirmExchangeDelegates: Boolean(confirmEx?.checked),
    }));
    card.append(btn);
    root.append(card);
  }
}

function renderRuns(runs) {
  const body = $("#runsTable tbody");
  body.replaceChildren();
  for (const r of runs) {
    const tr = el("tr");
    for (const v of [
      r.provider, r.status, r.created, r.updated, r.unchanged, r.deactivated,
      r.skipped, r.conflicts, r.groups, r.shared_created ?? 0, r.exchange_status || "off",
      r.skipped_unknown_delegates ?? 0, fmt(r.finished_at), r.error,
    ]) tr.append(el("td", v ?? ""));
    const actions = el("td", "", "actions");
    if (r.provider === "m365" && r.exchange_status === "preview") {
      const review = el("button", "Review delegates", "btn small");
      review.type = "button";
      review.addEventListener("click", () => openExchangePreview(r));
      actions.append(review);
    }
    tr.append(actions);
    body.append(tr);
  }
  if (!runs.length) emptyRow(body, "No sync runs yet.");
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
  renderRuns(runs);
  renderGroups(groups);
  await refreshGmail(groups);
  await refreshServerRule();
  initSections();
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

$("#serverRuleTabM365").addEventListener("click", () => showServerRulePlatform("m365"));
$("#serverRuleTabGoogle").addEventListener("click", () => {
  showServerRulePlatform("google");
  refreshServerRuleGoogle().catch((err) => setStatus(err.message, "err"));
});

async function refreshServerRule() {
  const panel = $("#serverRule");
  let status;
  try {
    status = await api("/api/server-rule/status");
  } catch {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  const root = $("#serverRuleStatus");
  root.replaceChildren();
  const card = el("div", "", "card");
  card.append(el("strong", `Rule: ${status.rule_name}`));
  const n = status.notice;
  card.append(el("div", n ? `Active legal notice: ${n.title} (version ${n.version})` : "No active legal notice.", "meta"));
  card.append(el("div", status.marker.state === "set"
    ? `Legal marker: set (ends ${status.marker.hint})`
    : "Legal marker: not set. Generate it before generating scripts.", "meta"));
  root.append(card);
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
  if (location.hash === "#serverRuleGoogle") {
    showServerRulePlatform("google");
    await refreshServerRuleGoogle();
  }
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
  const card = el("div", "", "card");
  card.append(el("strong", `Rule: ${data.rule_description}`));
  const n = data.notice;
  card.append(el("div", n ? `Active legal notice: ${n.title} (version ${n.version})` : "No active legal notice.", "meta"));
  card.append(el("div", data.marker.state === "set"
    ? `Legal marker: set (ends ${data.marker.hint})`
    : "Legal marker: not set. Generate it before downloading the runbook.", "meta"));
  if (data.scope) card.append(el("div", `Scope: ${data.scope.label}`, "meta"));
  if (data.zero_extra_permissions) {
    card.append(el("div", "SignOps needs zero extra Google Workspace permissions for this path.", "meta"));
  }
  for (const w of data.warnings || []) card.append(el("div", `Warning: ${w}`, "meta"));
  root.append(card);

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
    const headers = {};
    if (adminToken) headers.Authorization = `Bearer ${adminToken}`;
    const res = await fetch(`/api/server-rule/google/bundle${q ? `?${q}` : ""}`, {
      headers, cache: "no-store",
    });
    if (!res.ok) {
      sessionLost(res.status);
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

$("#tokenForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  adminToken = event.target.token.value;
  event.target.token.value = "";
  try {
    await refresh();
    setStatus("Unlocked.", "ok");
  } catch (err) {
    adminToken = "";
    setStatus(err.message, "err");
  }
});

$("#signOutBtn").addEventListener("click", async () => {
  try {
    window.location.replace(await endSession(localSession, csrfToken));
  } catch {
    setStatus(SIGN_OUT_FAILED, "err");
  }
});

// False when the session ended before the page loaded; the sign-in options are shown then.
async function openWithSession(who, label) {
  csrfToken = who.csrf_token;
  $("#signOutBtn").hidden = false;
  setStatus(label, "ok");
  try {
    await refresh();
  } catch (err) {
    if (csrfToken) throw err;
  }
  if (csrfToken) return true;
  localSession = false;
  setStatus("Your session ended. Sign in again.", "err");
  return false;
}

// Same admin session as the console, checked in the same order as the server gate.
// Without one, offer sign-in and the token form when the server still accepts the token.
async function start() {
  const health = await api("/api/health");
  if (health.local_login) {
    const res = await fetch("/api/local-session", { cache: "no-store" });
    if (res.ok) {
      const who = await res.json();
      localSession = true;
      if (await openWithSession(who, `Signed in as ${who.email}.`)) return;
    }
  }
  if (!health.sso_enabled) {
    $("#localLoginLink").hidden = !health.local_login;
    $("#tokenForm").hidden = false;
    return;
  }
  const config = await api("/auth/config");
  if (!config.ready) {
    $("#tokenForm").hidden = !config.admin_token_accepted;
    setStatus("IT sign-in is misconfigured on this server. Check the server log.", "err");
    return;
  }
  const me = await fetch("/auth/me", { cache: "no-store" });
  if (me.ok) {
    const who = await me.json();
    if (await openWithSession(who, `Signed in as ${who.email}${who.role === "admin" ? "" : " (read-only)"}.`)) return;
  }
  $("#tokenForm").hidden = !config.admin_token_accepted;
  $("#localLoginLink").hidden = !health.local_login;
  const buttons = $("#signinButtons");
  buttons.replaceChildren();
  for (const p of config.providers) {
    const link = el("a", `Sign in with ${p.label}`, "btn primary");
    link.href = `/auth/login/${encodeURIComponent(p.id)}`;
    buttons.append(link, " ");
  }
  $("#signinBox").hidden = false;
}

reloadWhenRestored();
start().catch((err) => setStatus(err.message, "err"));
