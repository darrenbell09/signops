"""Settings sub-tabs and the read-only sign-in and hosting view."""

import json
import re

from tests.rules_fixtures import AUTH, seed_world
from tests.ui_helpers import code, needs_node, read, run_js


def panel(name):
    html = read("index.html")
    start = html.index(f'id="panel-{name}"')
    nxt = html.find('<section class="panel"', start)
    return html[start:nxt]


def sections(state, dir_status=None, **extra):
    extra = {"config": None, "providers": {"assets": "local"}, "origin": "https://signops.example", "signedInAs": "", **extra}
    data = {"state": state, "dirStatus": dir_status}
    out = run_js("access.js", f"m.accessSections({json.dumps(data)}, {json.dumps(extra)})")
    return {i["title"]: i for _, items in out for i in items}


def test_settings_subtabs_and_split_forms():
    nav = re.search(r'aria-label="Settings and brand".*?</nav>', read("index.html"), re.S).group(0)
    assert re.findall(r'data-tab="(\w+)"', nav) == ["org", "kits", "internal", "assets", "legal", "access"]
    assert 'id="brandKitForm"' in panel("kits") and 'id="brandKitForm"' not in panel("org")
    assert 'name="internal_domains"' in panel("internal") and 'name="internal_domains"' not in panel("org")


def test_access_view_is_read_only():
    src = code("access.js")
    assert "jsonBody" not in src and "method" not in src
    assert "clearAccess();" in code("app.js") and "if (mine !== generation) return;" in src


@needs_node
def test_token_only_install():
    s = sections({"sso": False, "tokenConfigured": True, "tokenAccepted": True}, origin="http://localhost:8000")
    assert s["IT sign-in"]["label"] == "Off" and s["Admin token"]["label"] == "Accepted"
    assert s["This session"]["label"] == "Admin token"
    assert s["Directory sync"]["label"] == "Unknown"
    assert s["Console address"]["kind"] == "warn" and s["Asset storage"]["label"] == "local"


@needs_node
def test_sso_install():
    s = sections({"sso": True, "tokenConfigured": True, "tokenAccepted": False},
                 {"providers": [{"label": "Google Workspace", "configured": True}]},
                 config={"providers": [{"id": "google", "label": "Google"}]}, signedInAs="it@acme.example · Admin")
    assert s["IT sign-in"]["detail"] == "Google" and s["Admin token"]["label"] == "Refused"
    assert s["This session"]["detail"] == "it@acme.example · Admin"
    assert s["Google Workspace"]["label"] == "Connected"


@needs_node
def test_local_admin_session():
    s = sections({"sso": False, "tokenConfigured": True, "localSession": True}, signedInAs="it@acme.example · Admin")
    assert s["This session"]["label"] == "Email and password"
    assert s["This session"]["detail"] == "it@acme.example · Admin"


def test_split_forms_do_not_overwrite_each_other(env):
    seed_world()
    r = env.patch("/api/org", headers=AUTH, json={"internal_signature_mode": "compact", "internal_domains": ["acme.example"]})
    assert r.status_code == 200, r.text
    r = env.patch("/api/org", headers=AUTH, json={"name": "Renamed"})
    assert r.json()["internal_domains"] == ["acme.example"] and r.json()["internal_signature_mode"] == "compact"
    assert env.get("/api/providers", headers=AUTH).json()["assets"]
    assert all("label" in p for p in env.get("/api/directory/status", headers=AUTH).json()["providers"])
