"""Runs the console and /directory session code in Node against a fake DOM and fetch."""

import json
import re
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
const $$ = () => [];
const el = () => node(false);
const document = { body: node() };
const window = {
  addEventListener: (e, f) => { win[e] = f; },
  location: { replace: (u) => nav.push(u), assign: (u) => nav.push(u), reload: () => nav.push("reload") },
};
async function fetch(path, o = {}) {
  const h = o.headers || {};
  calls.push([o.method || "GET", path, h["X-CSRF-Token"] || h.Authorization || ""]);
  let r = ROUTES[path] ?? [401, { detail: "Admin token required" }];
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

CONSOLE = r"""
let state = { sessionUnlocked: false, localSession: false, localLogin: false };
const SCREENS = {};
const noop = () => {};
const [closePalette, clearDashboard, clearGuide, clearSignatures, clearAccess, closeInspector,
       closeVisualDesigner, discardDraft, activateTab, activeRoute] = Array(9).fill(noop);
const leaveDesigner = async () => true;
let drafts = 0, confirmed = true;
const draftChanges = () => ({ count: drafts });
const confirmAction = async () => confirmed;
let loads = 0;
const loadAll = async () => { await api("/api/org"); loads++; document.body.classList.remove("is-locked"); };
"""

DIRECTORY = r"""
let loads = 0;
const refresh = async () => { await api("/api/directory/status"); loads++; document.body.classList.add("is-ready"); };
"""

REPORT = """({ calls, nav, status, loads, shown: Object.keys(nodes).filter((k) => !nodes[k].hidden),
  locked: document.body.classList.contains("is-locked") })"""


def cut(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


def run(page, routes, steps=""):
    common = cut(read("common.js"), "let adminToken", "const DATE_FMT").replace("export ", "")
    if page == "console":
        app = read("app.js")
        body = CONSOLE + cut(app, "onAuthLost(", "function normalizeHex") + cut(app, "async function startSignIn", "\nstart().catch")
    else:
        js = read("directory.js")
        names = "endSession, reloadWhenRestored, SIGN_OUT_FAILED"
        common = f"const {{ {names} }} = (() => {{ {common} return {{ {names} }}; }})();"
        body = DIRECTORY + cut(js, "let adminToken", "function setStatus") + cut(js, "async function api", "function el(")
        body += cut(js, '$("#tokenForm").addEventListener', "\nstart().catch")
    script = (f"const ROUTES = {json.dumps(routes)};\n{HARNESS}\n{common}\n{body}\n"
              f"await start().catch((e) => setStatus(e.message));\n{steps}\n"
              f"console.log(JSON.stringify({REPORT}));")
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


HEALTH = {"admin_required": True, "sso_enabled": False, "admin_token_configured": True,
          "admin_token_accepted": True, "local_login": True}
ME = [200, {"email": "it@example.org", "csrf_token": "c1", "role": "admin"}]
SSO_CONFIG = [200, {"enabled": True, "ready": True, "providers": [{"id": "entra", "label": "Microsoft"}],
                    "admin_token_accepted": False}]
FORM = {"console": "#authForm", "directory": "#tokenForm"}
PAGES = ["console", "directory"]


def local(**extra):
    return {"/api/health": [200, HEALTH], "/api/local-session": ME, "/api/org": [200, {}],
            "/api/directory/status": [200, {}], "/api/local-logout": [200, {"ok": True}], **extra}


def sso(**extra):
    health = {**HEALTH, "sso_enabled": True, "admin_token_accepted": False, "local_login": False}
    return {"/api/health": [200, health], "/auth/config": SSO_CONFIG, "/auth/me": ME, "/api/org": [200, {}],
            "/api/directory/status": [200, {}], "/auth/logout": [204], **extra}


def signed_out(**extra):
    return {"/api/health": [200, HEALTH], **extra}


@pytest.mark.parametrize("page", PAGES)
def test_local_session_opens_the_page_and_sign_out_ends_it(page):
    got = run(page, local(), 'await api("/api/org", { method: "POST" }); await fire("#signOutBtn");')
    assert got["loads"] == 1 and FORM[page] not in got["shown"]
    assert ["POST", "/api/org", "c1"] in got["calls"]
    assert got["calls"][-1] == ["POST", "/api/local-logout", "c1"]
    assert got["nav"] == ["/login"]


@pytest.mark.parametrize("page", PAGES)
def test_sso_session_still_works(page):
    got = run(page, sso(), 'await fire("#signOutBtn");')
    assert got["loads"] == 1
    assert got["calls"][-1] == ["POST", "/auth/logout", "c1"] and got["nav"] == ["/"]
    assert not any(c[1] == "/api/local-session" for c in got["calls"])


@pytest.mark.parametrize("page", PAGES)
def test_break_glass_local_session_wins_like_the_server_gate(page):
    routes = sso(**{"/api/health": [200, {**HEALTH, "sso_enabled": True}], "/api/local-session": ME,
                    "/api/local-logout": [200, {"ok": True}]})
    got = run(page, routes, 'await fire("#signOutBtn");')
    assert got["calls"][-1][1] == "/api/local-logout" and got["nav"] == ["/login"]


@pytest.mark.parametrize("page", PAGES)
@pytest.mark.parametrize("failure", [[502, "bad gateway"], [0], [200, "<html>proxy</html>"], [403, {}]])
def test_failed_sign_out_stays_and_says_so(page, failure):
    got = run(page, local(**{"/api/local-logout": failure}), 'await fire("#signOutBtn");')
    assert got["nav"] == [] and "still be signed in" in got["status"]
    assert not got["locked"]


@pytest.mark.parametrize("page", PAGES)
def test_stale_csrf_is_refreshed_once(page):
    routes = local(**{"/api/local-session": [ME, [200, {"csrf_token": "c2"}]],
                      "/api/local-logout": [[403, {}], [200, {"ok": True}]]})
    got = run(page, routes, 'await fire("#signOutBtn");')
    assert [c[2] for c in got["calls"] if c[1] == "/api/local-logout"] == ["c1", "c2"]
    assert got["nav"] == ["/login"]


@pytest.mark.parametrize("page", PAGES)
def test_no_session_stays_closed_and_token_still_unlocks(page):
    got = run(page, signed_out())
    assert got["loads"] == 0 and {FORM[page], "#localLoginLink"} <= set(got["shown"])
    routes = signed_out(**{"/api/org": [200, {}], "/api/directory/status": [200, {}]})
    got = run(page, routes, f'$("{FORM[page]}").token.value = "tok"; await fire("{FORM[page]}", "submit");')
    assert got["loads"] == 1 and got["calls"][-1][2] == "Bearer tok"


@pytest.mark.parametrize("page", PAGES)
def test_restored_page_reloads(page):
    assert run(page, local(), "win.pageshow({ persisted: false }); win.pageshow({ persisted: true });")["nav"] == ["reload"]


def test_console_toggle_only_for_token_and_lock_shares_sign_out():
    assert "#sessionToggle" not in run("console", local())["shown"]
    got = run("console", local(), 'await fire("#sessionToggle");')
    assert got["calls"][-1] == ["POST", "/api/local-logout", "c1"] and got["nav"] == ["/login"]
    unlock = '$("#authForm").token.value = "tok"; await fire("#authForm", "submit");'
    routes = signed_out(**{"/api/org": [200, {}]})
    assert "#sessionToggle" in run("console", routes, unlock)["shown"]
    got = run("console", routes, unlock + 'await fire("#sessionToggle");')
    assert "#authForm" in got["shown"] and got["nav"] == []


def test_console_settles_unsaved_drafts_before_logout():
    got = run("console", local(), 'drafts = 1; confirmed = false; await fire("#signOutBtn");')
    assert got["nav"] == [] and not any(c[1] == "/api/local-logout" for c in got["calls"])


def test_console_expired_session_offers_sign_in_again():
    lost = 'await api("/gone").catch(noop); await api("/gone").catch(noop);'
    got = run("console", local(), lost)
    assert got["locked"] and "#whoami" not in got["shown"]
    assert {"#authForm", "#localLoginLink"} <= set(got["shown"]) and "session ended" in got["status"]
    kept = run("console", local(**{"/other": [403, {"detail": "no"}]}),
               'await api("/other").catch(noop); await fire("#signOutBtn");')
    assert kept["calls"][-1] == ["POST", "/api/local-logout", "c1"]


def test_directory_drops_data_when_the_session_ends():
    assert run("directory", local(), 'await api("/gone").catch(() => {});')["nav"] == ["reload"]
    got = run("directory", local(**{"/api/directory/status": [401, {}]}))
    assert got["loads"] == 0 and "#tokenForm" in got["shown"] and "#signOutBtn" not in got["shown"]


def test_directory_stays_closed_when_config_fails():
    got = run("directory", local(**{"/api/health": [500, {}]}))
    assert got["loads"] == 0 and "#tokenForm" not in got["shown"]
    assert re.search(r'id="tokenForm"[^>]*hidden', read("directory.html"))
