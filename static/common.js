// Shared console helpers. Directory data (names, emails, group labels, OU paths, audit
// detail) comes from outside SignOps: render it with textContent only (el(), never innerHTML).
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export function el(tag, text = "", className = "", attrs = {}) {
  const node = document.createElement(tag);
  if (text !== "" && text !== null && text !== undefined) node.textContent = String(text);
  if (className) node.className = className;
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v === null || v === undefined) continue;
    node.setAttribute(k, v === true ? "" : String(v));
  }
  return node;
}

export function button(label, className = "btn", onClick = null, attrs = {}) {
  const b = el("button", label, className, { type: "button", ...attrs });
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

export function option(value, label, selected = false) {
  const o = el("option", label);
  o.value = String(value ?? "");
  if (selected) o.selected = true;
  return o;
}

export function badge(source) {
  const label = { google: "Google", m365: "M365", csv: "CSV" }[source] || source || "—";
  return el("span", label, "badge");
}

// Success messages without an action become a brief toast; everything else stays inline.
export function isToast(message, kind, action) {
  return !!message && kind === "ok" && !action;
}
let toastTimer = null;

// The single #status line. An optional action renders as a button inside it.
export function setStatus(message, kind = "", action = null) {
  const node = $("#status");
  clearTimeout(toastTimer);
  node.hidden = !message;
  node.replaceChildren();
  if (message) node.append(document.createTextNode(message));
  if (action) {
    node.append(" ");
    node.append(button(action.label, "btn ghost", action.onClick));
  }
  node.className = `status ${kind}`.trim();
  if (isToast(message, kind, action)) {
    node.classList.add("toast");
    toastTimer = setTimeout(() => setStatus(""), 5000);
  }
}

let adminToken = ""; // memory only; never written to storage
let csrfToken = ""; // IT sign-in session (2e): sent on unsafe requests; the cookie itself is HttpOnly
let authLost = null;
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

export function setToken(token) {
  adminToken = token || "";
}
export function hasToken() {
  return !!adminToken;
}
export function onAuthLost(fn) {
  authLost = fn;
}
export function setCsrf(token) {
  csrfToken = token || "";
}

// A 401, or a 403 that isn't "your role is read-only" / "reload for a fresh CSRF token", means
// the credential is gone: ask for sign-in again. Drafts stay in memory.
function credentialLost(status, code) {
  return status === 401 || (status === 403 && code !== "read_only" && code !== "csrf");
}

export class ApiError extends Error {
  constructor(message, status, code = "", detail = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export async function rawFetch(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (adminToken) headers.Authorization = `Bearer ${adminToken}`;
  const method = String(options.method || "GET").toUpperCase();
  if (csrfToken && !SAFE_METHODS.has(method)) headers["X-CSRF-Token"] = csrfToken;
  return fetch(path, { ...options, headers, cache: "no-store" });
}

export const SIGN_OUT_FAILED = "Couldn't sign out, so you may still be signed in. Try again.";

// Ends this browser's server session and returns where to sign in again. Throws unless the
// server confirms the session is gone, so a failed logout never looks like a successful one.
export async function endSession(local, csrf = csrfToken) {
  const [logoutPath, sessionPath, next] = local
    ? ["/api/local-logout", "/api/local-session", "/login"]
    : ["/auth/logout", "/auth/me", "/"];
  const opts = { cache: "no-store", redirect: "error" };
  const post = (token) => fetch(logoutPath, {
    ...opts, method: "POST", headers: token ? { "X-CSRF-Token": token } : {},
  });
  let res = await post(csrf);
  if (res.status === 403) {
    // Stale CSRF token, for example after signing in again in another tab. Retry once.
    const me = await fetch(sessionPath, opts);
    if (me.ok) res = await post((await me.json()).csrf_token);
    else if (me.status === 401) res = await post("");
  }
  const ended = local
    ? res.status === 200 && (await res.json().catch(() => null))?.ok === true
    : res.status === 204;
  if (!ended) throw new ApiError(SIGN_OUT_FAILED, res.status);
  return next;
}

// A page restored from the back/forward cache may predate a sign-out: load it again.
export function reloadWhenRestored() {
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) window.location.reload();
  });
}

// Field names in the API → the labels the console shows for them.
const FIELD_LABELS = {
  website_url: "Website URL",
  cta_url: "CTA URL",
  linkedin_url: "LinkedIn URL",
  x_url: "X URL",
};

// A FastAPI 422 body is a list of {loc, msg}; show "Website URL must be an https:// link …".
export function validationMessage(errors) {
  return errors
    .map((e) => {
      const field = Array.isArray(e.loc) ? e.loc[e.loc.length - 1] : "";
      const label = FIELD_LABELS[field] || (typeof field === "string" ? field.replaceAll("_", " ") : "");
      const msg = String(e.msg).replace(/^Value error, /, "");
      return label ? `${label} ${msg}` : msg;
    })
    .join("; ");
}

export async function api(path, options = {}) {
  const res = await rawFetch(path, options);
  const text = await res.text();
  let data;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data?.detail ?? data ?? res.statusText;
    let message;
    let code = "";
    if (detail && typeof detail === "object" && !Array.isArray(detail) && detail.message) {
      message = detail.message;
      code = detail.code || "";
    } else if (typeof detail === "string") {
      message = detail;
    } else if (Array.isArray(detail) && detail.length && detail.every((e) => e && e.msg)) {
      message = validationMessage(detail);
    } else {
      message = JSON.stringify(detail);
    }
    if (credentialLost(res.status, code) && authLost) authLost(res.status);
    throw new ApiError(message, res.status, code, detail);
  }
  return data;
}

export function jsonBody(method, body) {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

// Downloads that need the admin token (a plain link can't send the Authorization header).
export async function download(path, filename) {
  const res = await rawFetch(path);
  if (!res.ok) {
    if (res.status === 401 && authLost) authLost(401);
    throw new ApiError(`Download failed (${res.status})`, res.status);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = el("a", "", "", { href: url, download: filename });
  document.body.append(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

const DATE_FMT = { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" };

// Server timestamps are naive UTC ISO strings; read them as UTC, then show the viewer's local zone.
export function parseTs(ts) {
  if (!ts) return null;
  const s = /[zZ]|[+-]\d\d:?\d\d$/.test(ts) ? ts : `${ts}Z`;
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}
export function fmt(ts) {
  const d = parseTs(ts);
  return d ? d.toLocaleString(undefined, DATE_FMT) : "—";
}
export function fmtAudit(ts) {
  const d = parseTs(ts);
  if (!d) return "—";
  const zone = new Intl.DateTimeFormat(undefined, { timeZoneName: "short" })
    .formatToParts(d)
    .find((part) => part.type === "timeZoneName")?.value;
  const when = d.toLocaleString(undefined, DATE_FMT);
  return zone ? `${when} ${zone}` : when;
}
export function fmtTime(ts) {
  const d = parseTs(ts);
  return d ? d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }) : "—";
}
export function num(n) {
  return Number(n || 0).toLocaleString();
}
export function plural(n, one, many = `${one}s`) {
  return `${num(n)} ${n === 1 ? one : many}`;
}

// Live region for screen-reader announcements (reorder etc.).
export function announce(message) {
  const region = $("#liveRegion");
  if (!region) return;
  region.textContent = "";
  requestAnimationFrame(() => {
    region.textContent = message;
  });
}

export function debounce(fn, ms) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

// Stored HTML (signatures, templates, legal notices) is shown only inside an iframe with
// sandbox="" (no scripts, no forms, opaque origin) via srcdoc: never via innerHTML.
export function sandboxFrame(html, title, className = "sandbox-frame") {
  const frame = el("iframe", "", className, { sandbox: "", title, loading: "lazy" });
  frame.srcdoc = html || "";
  return frame;
}
