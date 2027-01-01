"""Runs console session code in Node against a fake DOM and fetch (Phase 6 IT sign-in)."""

import json
import subprocess

import pytest

from tests.ui_helpers import NODE, needs_node, read

pytestmark = needs_node

HARNESS = r"""
const nodes = {};
const calls = [], nav = [], win = {};
let status = "";
function node(hidden = true) {
  const cls = new Set(), on = {};
  return {
    hidden, textContent: "", children: [], token: { value: "" }, on,
    classList: { add: (c) => cls.add(c), remove: (c) => cls.delete(c), contains: (c) => cls.has(c),
                 toggle: (c, v) => (v ? cls.add(c) : cls.delete(c)) },
    setAttribute() {}, append(...c) { this.children.push(...c); }, replaceChildren() { this.children = []; },
    addEventListener: (e, f) => { on[e] = f; }, scrollIntoView() {}, querySelector: () => null,
  };
}
const $ = (sel) => (nodes[sel] ||= node());
const document = { body: node() };
const window = {
  addEventListener: (e, f) => { win[e] = f; },
  location: { replace: (u) => nav.push(u), assign: (u) => nav.push(u), reload: () => nav.push("reload") },
};
async function fetch(path, o = {}) {
  const h = o.headers || {};
  calls.push([o.method || "GET", path, h["X-CSRF-Token"] || h.Authorization || ""]);
  let r = ROUTES[path] ?? [401, { detail: { code: "signin_required" } }];
  if (Array.isArray(r[0])) r = r.length > 1 ? r.shift() : r[0];
  if (r[0] === 0) throw new TypeError("network");
  const body = r[1] === undefined ? null : typeof r[1] === "string" ? r[1] : JSON.stringify(r[1]);
  return new Response(body, { status: r[0] });
}
const setStatus = (m) => { status = m; };
const fire = async (sel, e = "click") => {
  await $(sel).on[e]({ preventDefault() {}, target: $(sel) });
  await new Promise((r) => setTimeout(r, 5));
};
"""

APP_BOOT = r"""
let state = { sessionUnlocked: false, sso: false, adminRequired: true };
let loads = 0;
function setSessionUnlocked(unlocked) {
  state.sessionUnlocked = !!unlocked;
  document.body.classList.toggle("is-locked", !unlocked);
}
async function loadAll() { await api("/api/org"); loads++; document.body.classList.remove("is-locked"); }
async function startSignIn() {
  const config = await api("/auth/config");
  if (!config.ready) { window.location.replace("/login?reason=misconfigured"); return false; }
  const res = await rawFetch("/auth/me");
  if (res.ok) {
    const me = await res.json();
    setCsrf(me.csrf_token);
    $("#whoami").hidden = false;
    setSessionUnlocked(true);
    await loadAll();
    return true;
  }
  window.location.replace("/login");
  return false;
}
async function endServerSession() {
  try { window.location.replace(await endSession()); }
  catch (err) { setStatus(err.message, "err"); }
}
$("#signOutBtn").addEventListener("click", endServerSession);
async function start() {
  const health = await api("/api/health");
  state.adminRequired = health.admin_required;
  state.sso = !!health.sso_enabled;
  if (!state.adminRequired) { setSessionUnlocked(true); return loadAll(); }
  if (!state.sso) { window.location.replace("/login?reason=not_configured"); return; }
  await startSignIn();
}
"""

REPORT = """({ calls, nav, status, loads, shown: Object.keys(nodes).filter((k) => !nodes[k].hidden),
  locked: document.body.classList.contains("is-locked") })"""


def run(routes, steps=""):
    chunk = read("common.js")
    lib = chunk[chunk.index("let csrfToken"):chunk.index("const DATE_FMT")].replace("export ", "")
    script = (f"const ROUTES = {json.dumps(routes)};\n{HARNESS}\n{lib}\n{APP_BOOT}\n"
              f"await start().catch((e) => setStatus(e.message));\n{steps}\n"
              f"console.log(JSON.stringify({REPORT}));")
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


HEALTH = {"admin_required": True, "sso_enabled": True, "setup_required": False}
CONFIG = [200, {"enabled": True, "ready": True, "providers": [{"id": "google", "label": "Google"}]}]
ME = [200, {"email": "it@example.org", "csrf_token": "c1", "role": "admin"}]


def signed_in(**extra):
    return {
        "/api/health": [200, HEALTH],
        "/auth/config": CONFIG,
        "/auth/me": ME,
        "/api/org": [200, {}],
        "/auth/logout": [204],
        **extra,
    }


def signed_out(**extra):
    return {
        "/api/health": [200, HEALTH],
        "/auth/config": CONFIG,
        "/auth/me": [401, {"detail": {"code": "signin_required"}}],
        **extra,
    }


def test_signed_in_session_loads_and_sign_out_redirects():
    got = run(signed_in(), 'await fire("#signOutBtn");')
    assert got["loads"] == 1 and "#whoami" in got["shown"]
    assert got["calls"][-1] == ["POST", "/auth/logout", "c1"]
    assert got["nav"] == ["/login?reason=signed_out"]


def test_unsigned_console_redirects_to_login():
    got = run(signed_out())
    assert got["loads"] == 0
    assert got["nav"] == ["/login"]


@pytest.mark.parametrize("failure", [[502, "bad gateway"], [0], [200, "<html>proxy</html>"], [403, {}]])
def test_failed_sign_out_stays_on_page(failure):
    got = run(signed_in(**{"/auth/logout": failure}), 'await fire("#signOutBtn");')
    assert got["nav"] == []
    if failure == [0]:
        assert got["status"] == "network"
    else:
        assert "still be signed in" in got["status"]


def test_stale_csrf_is_refreshed_once_on_logout():
    routes = signed_in(**{
        "/auth/logout": [[403, {"detail": {"code": "csrf"}}], [204]],
        "/auth/me": [ME, [200, {"csrf_token": "c2", "email": "it@example.org", "role": "admin"}]],
    })
    got = run(routes, 'await fire("#signOutBtn");')
    assert [c[2] for c in got["calls"] if c[1] == "/auth/logout"] == ["c1", "c2"]
    assert got["nav"] == ["/login?reason=signed_out"]


def test_directory_redirect_keeps_legacy_bookmarks():
    html = read("directory.html")
    js = read("directory-redirect.js")
    assert "directory-redirect.js" in html
    assert 'location.replace("/#sync")' in js
    assert 'location.replace("/#connect")' in js