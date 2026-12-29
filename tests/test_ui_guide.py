"""Guided Easy and Advanced setup."""

import json

from tests.rules_fixtures import AUTH, seed_world
from tests.test_ui_dashboard import EMPTY, FULL
from tests.ui_helpers import code, needs_node, read, run_js

FULL_GUIDE = {**FULL, "rules": {"group_rules": [{}], "ou_rules": []},
              "state": {**FULL["state"], "assets": [{"id": 1, "filename": "logo.png"}],
                        "legal": [{"is_active": True, "title": "Notice", "version": 2}],
                        "org": {"name": "Acme", "logo_asset_id": 1, "internal_signature_mode": "compact"}}}
EMPTY_GUIDE = {**EMPTY, "rules": None, "state": {**EMPTY["state"], "assets": []}}


def js(expr):
    return run_js("setup-steps.js", expr)


@needs_node
def test_advanced_extends_easy():
    easy = js('m.stepsFor("easy").map((s) => s.id)')
    adv = js('m.stepsFor("advanced").map((s) => s.id)')
    assert len(adv) > len(easy) and [s for s in adv if s in easy] == easy
    assert easy[0] == "brand" and easy[-1] == adv[-1] == "finish"


@needs_node
def test_switching_modes_keeps_place():
    assert js('[m.stepAfterSwitch("people", "advanced"), m.stepAfterSwitch("rules", "easy")]') == ["people", "deliver"]


@needs_node
def test_required_steps_block_with_a_reason():
    expr = ('m.stepsFor("advanced").map((s) => [s.id, !!s.optional, m.blockedReason(s, m.stepFacts(s.id, %s))])')
    for _, _, reason in js(expr % json.dumps(FULL_GUIDE)):
        assert reason == ""
    reasons = {i: (opt, r) for i, opt, r in js(expr % json.dumps(EMPTY_GUIDE))}
    assert reasons["signature"] == (False, "Choose a default signature to continue.")
    assert reasons["people"][0] and reasons["people"][1]
    assert reasons["finish"][1] == ""


def test_guide_does_not_touch_the_setup_backend():
    src = code("guide.js") + code("setup-steps.js")
    assert "/api/" not in src and "password" not in src
    assert "main.shell" in read("styles.css")
    assert "clearGuide();" in code("app.js")


def test_partial_org_update_keeps_other_fields(env):
    seed_world()
    before = env.get("/api/org", headers=AUTH).json()
    r = env.patch("/api/org", headers=AUTH, json={"name": "New name", "website_url": "", "primary_color": "#112233",
                                                  "accent_color": "#445566"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "New name" and r.json()["font_stack"] == before["font_stack"]
