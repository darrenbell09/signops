// Directory sync admin page. All directory data is rendered with textContent (never
// innerHTML) because names and group titles come from an external system.
import { sandboxFrame } from "./common.js";

const $ = (sel, root = document) => root.querySelector(sel);

let adminToken = ""; // memory only; never written to storage
let csrfToken = ""; // IT sign-in session (2e); the session cookie itself is HttpOnly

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

function el(tag, text = "", className = "") {
  const node = document.createElement(tag);
  if (text !== "") node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function fmt(ts) {
  return ts ? new Date(ts).toLocaleString() : "—";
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
    const btn = el("button", "Sync now", "btn primary");
    btn.type = "button";
    btn.disabled = !p.configured;
    btn.addEventListener("click", () => syncNow(p.provider, btn, Number(allow.value) || 0));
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
      r.skipped, r.conflicts, r.groups, fmt(r.finished_at), r.error,
    ]) tr.append(el("td", v ?? ""));
    body.append(tr);
  }
}

function renderGroups(groups) {
  const body = $("#groupsTable tbody");
  body.replaceChildren();
  for (const g of groups) {
    const tr = el("tr");
    for (const v of [g.source, g.kind, g.name, g.email, g.member_count]) tr.append(el("td", v ?? ""));
    body.append(tr);
  }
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

async function syncNow(provider, btn, allowDeactivations = 0) {
  btn.disabled = true;
  setStatus(`Syncing ${provider}…`);
  try {
    const qs = allowDeactivations > 0 ? `?allow_deactivations=${allowDeactivations}` : "";
    const run = await api(`/api/directory/sync/${encodeURIComponent(provider)}${qs}`, { method: "POST" });
    setStatus(
      run.status === "success"
        ? `Sync complete: ${run.created} created, ${run.updated} updated, ${run.deactivated} deactivated.`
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

// ---- Server-side legal notice (slice 3a) -----------------------------------------------------
// Admin-only and behind SERVER_RULE_ENABLED: a 404 (flag off) or 403 (viewer) hides the panel.
// The preview is shown only in a sandboxed iframe (no scripts, opaque origin), never innerHTML.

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
}

$("#serverRuleMarker").addEventListener("click", async (event) => {
  const rotate = !!event.target.dataset.rotate;
  if (rotate && !window.confirm("Rotate the legal marker? Run 30-update-rule.ps1 right after, or messages get the notice twice until you do.")) return;
  try {
    await api("/api/server-rule/marker", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rotate }),
    });
    setStatus(rotate ? "Marker rotated. Generate the scripts and run 30-update-rule.ps1." : "Marker generated.", "ok");
    await refreshServerRule();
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

// IT sign-in (2e): with a live session the page loads straight away; otherwise offer the
// provider buttons, and the token form only when the server still accepts the admin token.
async function startSignIn() {
  const res = await fetch("/auth/config", { cache: "no-store" });
  if (!res.ok) return;
  const config = await res.json();
  if (!config.enabled) return;
  if (!config.admin_token_accepted) $("#tokenForm").hidden = true;
  if (!config.ready) {
    setStatus("IT sign-in is misconfigured on this server. Check the server log.", "err");
    return;
  }
  const me = await fetch("/auth/me", { cache: "no-store" });
  if (me.ok) {
    const who = await me.json();
    csrfToken = who.csrf_token;
    $("#tokenForm").hidden = true;
    $("#signinBox").hidden = true;
    setStatus(`Signed in as ${who.email}${who.role === "admin" ? "" : " (read-only)"}.`, "ok");
    await refresh();
    return;
  }
  const buttons = $("#signinButtons");
  buttons.replaceChildren();
  for (const p of config.providers) {
    const link = el("a", `Sign in with ${p.label}`, "btn primary");
    link.href = `/auth/login/${encodeURIComponent(p.id)}`;
    buttons.append(link, " ");
  }
  $("#signinBox").hidden = false;
}

startSignIn().catch((err) => setStatus(err.message, "err"));
