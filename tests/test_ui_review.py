"""Regression tests for the post-build review findings."""

import json
import re

from tests.rules_fixtures import AUTH, seed_world
from tests.test_ui_dashboard import FULL
from tests.test_ui_designer import run, src
from tests.ui_helpers import code, needs_node, run_js


def test_social_icons_render_only_in_the_social_fieldset():
    text = src("components/RightInspector.jsx")
    contact = text[text.index('case "contact"'):text.index('case "social"')]
    social = text[text.index('case "social"'):text.index('case "cta"')]
    assert "{label}" not in contact and "sob-social-icon" not in contact
    assert "{label}" in social and "sob-social-icon" in social
    assert "<ErrorBoundary" in src("index.jsx")


@needs_node
def test_every_layout_keeps_one_legal_block_and_detaches_with_merge_fields(env, tmp_path):
    seed_world()
    payloads = run(tmp_path, 's.STARTER_LAYOUTS.map((l) => p.savePayload({}, {name: l.name, editorMode: "visual", doc: l.doc}))')
    for body in payloads:
        assert body["html_body"] is None and body["compact_html"] is None
        doc = json.loads(body["visual_json"])
        assert [b["type"] for b in doc["blocks"].values()].count("divider_legal") == 1
        assert "{{cta_" not in body["visual_json"]
        assert env.post("/api/templates/preview", headers=AUTH, json=body).status_code == 200
        saved = env.post("/api/templates", headers=AUTH, json=body).json()
        raw = {"name": saved["name"], "editor_mode": "raw_html", "html_body": saved["html_body"], "confirm_detach": True}
        r = env.patch(f"/api/templates/{saved['id']}", headers=AUTH, json=raw)
        assert r.status_code == 200, r.text
        stored = r.json()["html_body"]
        assert "{{display_name}}" in stored and "Alex Sample" not in stored and "(preview)" not in stored


@needs_node
def test_detach_saves_first_unless_stored_design_matches(tmp_path):
    expr = ('(() => { const doc = s.STARTER_LAYOUTS[0].doc;'
            ' const saved = {id: 1, editor_mode: "visual", html_body: "x", visual_json: JSON.stringify(doc)};'
            ' return [p.needsVisualSave({}, doc), p.needsVisualSave(saved, doc), p.needsVisualSave(saved, s.blankDocument()),'
            ' p.savePayload(saved, {name: "n", editorMode: "raw_html", rawHtml: "x"}).confirm_detach]; })()')
    assert run(tmp_path, expr) == [True, False, True, True]


def test_designer_saves_to_the_template_it_opened():
    app = code("app.js")
    handler = app[app.index("onSave: async"):app.index("onDirtyChange")]
    assert "form.id" not in handler and "session.id = saved.id" in handler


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
def test_restore_prefers_current_design_and_cta_carries_over(tmp_path):
    expr = ('[p.restorableJson({editor_mode: "visual", visual_json: "new", visual_snapshot_json: "old"}),'
            ' p.restorableJson({editor_mode: "raw_html", visual_snapshot_json: "old"}),'
            ' ...[{cta_label: "Go", cta_url: "https://example.com"}, {}].map((t) =>'
            ' s.withTemplateCta({blocks: {c: {type: "cta", props: {label: "Learn more"}}}}, t).blocks.c.props.label)]')
    assert run(tmp_path, expr) == ["new", "old", "{{cta_label}}", "Learn more"]


def test_preview_frame_is_never_hidden():
    assert "hidden=" not in src("components/CenterPreview.jsx")
