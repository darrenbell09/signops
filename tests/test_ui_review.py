"""Regression tests for the post-build review findings (console + designer host)."""

import json
import re

from tests.rules_fixtures import AUTH, seed_world
from tests.test_ui_dashboard import FULL
from tests.ui_helpers import code, needs_node, run_js


@needs_node
def test_designer_saves_schema2_json_without_client_html():
    payload = run_js("designer-model.js", 'm.visualPayload({ name: "T", html_body: "<p>x</p>" }, "{}")')
    assert payload == {"name": "T", "editor_mode": "visual", "visual_json": "{}", "html_body": None, "compact_html": None}
    renamed = run_js(
        "designer-model.js",
        'm.visualPayload({ name: "T" }, JSON.stringify({ schemaVersion: 2, name: "Desk card", newMessage: [], reply: [] }))',
    )
    assert renamed["name"] == "Desk card"
    host = code("designer-host.js")
    assert "tpl = saved;" in host and "templateForm" not in host
    assert 'setStatus("Template saved.", "ok")' not in host.split("async function saveVisual")[1].split("async function toVisual")[0]


def test_locked_console_does_not_render_screens():
    assert "if (!load || !state.org || !state.sessionUnlocked) return;" in code("app.js")
    assert "if (activeRoute() === \"audit\" || SCREENS[activeRoute()]) activateTab(activeRoute());" in code("app.js")
    assert "if (mine === generation) after();" in code("guide.js")


@needs_node
def test_footer_only_channels_do_not_count_as_delivery():
    data = {**FULL, "channels": [{"kind": "ok", "delivers": False}, {"kind": "", "delivers": True}]}
    assert run_js("overview.js", f"m.deliveryChannels({json.dumps(data['channels'])})") == {"live": 0, "total": 1}
    assert not run_js("overview.js", f'm.checklist({json.dumps(data)}).find((i) => i.id === "deliver").done')


@needs_node
def test_duplicating_a_detached_template_keeps_its_snapshot(env):
    seed_world()
    t = env.post("/api/templates", headers=AUTH, json={"name": "D", "editor_mode": "visual", "starter_layout": "classic_logo_details"}).json()
    t = env.patch(f"/api/templates/{t['id']}", headers=AUTH, json={"editor_mode": "raw_html", "confirm_detach": True}).json()
    create, detach = run_js("signatures.js", f"m.duplicateSteps({json.dumps(t)})")
    copy = env.post("/api/templates", headers=AUTH, json=create).json()
    r = env.patch(f"/api/templates/{copy['id']}", headers=AUTH, json=detach)
    assert r.status_code == 200, r.text
    for k in ("editor_mode", "visual_snapshot_json", "html_body", "compact_html"):
        assert r.json()[k] == t[k], k


def test_inspector_refreshes_after_brand_kit_change():
    assert re.search(r"Object\.assign\(emp, await api\(.*await load\(\);", code("inspector.js"), re.S)


@needs_node
def test_starters_compile_with_merge_fields_and_social_icons(env):
    seed_world()
    for name in ("classic_logo_details", "social_cta", "legal_heavy"):
        body = {"name": name, "editor_mode": "visual", "starter_layout": name}
        saved = env.post("/api/templates", headers=AUTH, json=body).json()
        assert saved["html_body"] and "{{display_name}}" in saved["html_body"]
        assert "Alex Sample" not in saved["html_body"]
        assert "Nia Voss" not in saved["html_body"] and "Bright Harbor" not in saved["html_body"]
        if name == "social_cta":
            assert "/static/designer/social/brand/" in saved["html_body"]
            assert "https://" in saved["html_body"]
        raw = {"name": saved["name"], "editor_mode": "raw_html", "html_body": saved["html_body"], "confirm_detach": True}
        r = env.patch(f"/api/templates/{saved['id']}", headers=AUTH, json=raw)
        assert r.status_code == 200, r.text
        assert "{{display_name}}" in r.json()["html_body"]
