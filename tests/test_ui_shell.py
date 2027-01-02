"""Redesigned console: tokens, shell, navigation and the security rules every module follows."""

import json
import re

import pytest

from app.auth import PUBLIC_PATHS
from app.security_headers import CSP
from tests.rules_fixtures import AUTH, seed_world
from tests.test_console_ui import MODULES
from tests.ui_helpers import STATIC, code, css_rule, needs_node, read, run_js

LEGACY = {"app.js", "common.js", "rules.js", "audit.js"}
NEW_MODULES = [m for m in MODULES if m not in LEGACY]
SHEETS = sorted(p.name for p in STATIC.glob("*.css"))


def test_tokens_css_matches_json():
    css = read("styles.css")
    block = css[css.index("/* tokens:start"):css.index("/* tokens:end */")]
    assert dict(re.findall(r"--([\w-]+):\s*([^;]+);", block)) == json.loads(read("tokens.json"))


def test_every_css_variable_is_defined():
    # SignOps stylesheets only — Basecoat's compiled Tailwind uses internal vars we do not own.
    sheets = [s for s in SHEETS if s != "basecoat.css"]
    css = "\n".join(read(s) for s in sheets)
    defined = set(re.findall(r"(--[\w-]+)\s*:", css))
    assert set(re.findall(r"var\((--[\w-]+)\)", css)) <= defined


@pytest.mark.parametrize("path", ["/static/tokens.json", "/static/icons/audit.svg"] + [f"/static/{s}" for s in SHEETS])
def test_new_assets_carry_the_strict_csp(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert r.headers["content-security-policy"] == CSP
    assert "script-src 'self';" in CSP and "font-src 'self';" in CSP


@pytest.mark.parametrize("sheet", SHEETS)
def test_stylesheets_are_local(sheet):
    css = read(sheet)
    assert "@import" not in css
    # Compiled Basecoat/Tailwind must stay self-hosted (no remote urls).
    urls = re.findall(r"url\(\s*['\"]?([^'\")]+)", css)
    assert not any(u.startswith("http://") or u.startswith("https://") for u in urls)
    if sheet != "basecoat.css":
        assert all(u.startswith("/static/") or u.startswith("data:") for u in urls)


def test_v6_allows_pill_radii_in_tokens():
    tokens = json.loads(read("tokens.json"))
    assert tokens["so-radius-pill"] == "999px"
    assert tokens["so-accent"] == "#17191C"
    assert tokens["so-radius-card"] == "24px"
    assert tokens["so-radius-control"] == "999px"


@pytest.mark.parametrize("page", ["index.html", "directory.html"])
def test_pages_have_no_inline_script_or_handlers(page):
    html = read(page)
    for attrs, body in re.findall(r"<script([^>]*)>(.*?)</script>", html, re.S):
        assert 'src="/static/' in attrs and not body.strip()
    assert not re.search(r"\son[a-z]+\s*=", html)
    assert "javascript:" not in html


def test_badges_and_tabs_use_v6_radii():
    # Pills and soft radii are allowed in v6; badge text is no longer forced to #11181C.
    assert "border-radius" in css_rule(".badge")
    assert "tabular-nums" in css_rule("body")
    assert "console-nav" in read("index.html")
    assert 'class="sidebar"' not in read("index.html")
    assert 'id="navMenu"' in read("index.html")
    assert 'aria-controls="consoleNav"' in read("index.html")
    css = read("styles.css")
    assert "@media (max-width: 1024px)" in css
    assert ".shell.nav-open .console-nav" in css
    assert "overflow-x: auto" not in css[css.index("@media (max-width: 1024px)"):css.index("@media (max-width: 860px)")]


def test_every_nav_target_has_a_panel_and_icon():
    html = read("index.html")
    targets = set(re.findall(r'data-tab="([\w-]+)"', html))
    assert targets == set(re.findall(r'id="panel-([\w-]+)"', html))
    assert len(re.findall(r'class="panel active"', html)) == 1
    for icon in re.findall(r'data-icon="(\w+)"', html):
        svg = read(f"icons/{icon}.svg")
        assert "<script" not in svg and "href" not in svg
        assert f'[data-icon="{icon}"]' in read("styles.css")


def test_each_subnav_starts_at_a_sidebar_destination():
    html = read("index.html")
    primary = set(re.findall(r'class="tab[^"]*" data-tab="([\w-]+)"', html))
    for nav in re.findall(r'<nav class="subnav".*?</nav>', html, re.S):
        assert re.findall(r'data-tab="([\w-]+)"', nav)[0] in primary


@pytest.mark.parametrize("name", NEW_MODULES)
def test_new_modules_use_the_shared_auth_path(name):
    src = code(name)
    assert not re.search(r"(?<![\w.])fetch\(|window\.fetch|XMLHttpRequest|rawFetch|setToken|setCsrf", src)
    assert not re.search(r"localStorage|sessionStorage|indexedDB|document\.cookie", src)
    assert not re.search(r"\beval\(|new Function|window\.confirm|window\.alert", src)
    assert "seats" not in src.lower()


def test_public_paths_and_fail_closed_are_unchanged(client):
    assert {"/setup", "/login", "/api/health", "/favicon.ico"} <= PUBLIC_PATHS
    assert client.get("/api/org").status_code in (401, 503)


def test_preview_escapes_markup_in_person_fields(env):
    seed_world()
    csv = 'email,first_name,last_name,job_title\nx@acme.example,"<img src=x onerror=alert(1)>",Doe,"<script>alert(2)</script>"\n'
    r = env.post("/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}, headers=AUTH)
    assert r.status_code == 200, r.text
    emp = next(e for e in env.get("/api/employees", headers=AUTH).json() if e["email"] == "x@acme.example")
    for url in (f"/api/employees/{emp['id']}/signature", f"/api/templates/{emp['template_id']}/preview?employee_id={emp['id']}"):
        data = env.get(url, headers=AUTH).json()
        for html in (data["html"], data["preview_html"]):
            assert "<script" not in html and "<img src=x" not in html
            assert "&lt;" in html


@needs_node
def test_hash_routes_only_accept_known_panels():
    got = run_js("shell.js", '["#rules", "#/rules", "#nope", "", "#<img>", "#__proto__"]'
                             '.map((h) => m.routeFromHash(h, ["rules", "org"]))')
    assert got == ["rules", "rules", "", "", "", ""]
    known = '["sync", "serverRule"]'
    assert run_js("shell.js", f'm.routeFromHash("#serverRuleGoogle", {known})') == "serverRule"
    assert run_js("shell.js", f'm.hashForRoute("serverRule", "#serverRuleGoogle")') == "serverRuleGoogle"
    assert run_js("shell.js", f'm.hashForRoute("serverRule", "#serverRule")') == "serverRule"
    assert run_js("shell.js", f'm.hashForRoute("sync", "#directory")') == "sync"


def test_standalone_setup_pages_skip_the_sidebar_grid(client):
    for path in ("/setup", "/login"):
        html = client.get(path).text
        assert '<main class="login-main"' in html, path
    assert "main.shell { display: block;" in read("styles.css")
