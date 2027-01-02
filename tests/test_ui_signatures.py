"""Signatures list: usage, filters, duplication and blank designs."""

import json

import pytest

from tests.rules_fixtures import AUTH, seed_world
from tests.ui_helpers import code, needs_node, read, run_js

DATA = {"state": {"templates": [{"id": 1, "name": "Sales", "brand_kit_id": 5}, {"id": 2, "name": "Main", "is_default": True},
                                {"id": 3, "name": "Spare"}],
                  "employees": [{"template_id": 1}, {"template_id": None}, {"template_id": 3, "active": False}],
                  "brandKits": [{"id": 5, "name": "EMEA"}]},
        "rules": {"group_rules": [{"template_id": 1, "label": "Sales team"}], "ou_rules": []}}
ROWS = f"m.signatureRows({json.dumps(DATA)})"


def js(expr):
    return run_js("signatures.js", expr)


def test_list_is_the_signatures_landing_screen():
    assert 'class="tab" data-tab="signatures"' in read("index.html")
    assert "clearSignatures();" in code("app.js")
    src = code("signatures.js")
    assert "ctx.fillPreview(preview, tpl.id)" in src and "iframe" not in src
    assert "Start blank" not in src
    assert "Pexels" not in src and "Logoipsum" not in src
    for label in ("New signature", "Edit signature", "Edit rules"):
        assert f'button("{label}"' in src


@needs_node
def test_rows_count_usage_and_put_default_first():
    rows = js(f"{ROWS}.map((r) => [r.tpl.id, r.users, r.rules.length, r.kit, r.used])")
    assert rows == [[2, 1, 0, "Organization brand", True], [1, 1, 1, "EMEA", True], [3, 0, 0, "Organization brand", False]]


@needs_node
@pytest.mark.parametrize("view,ids", [({"q": " SAL"}, [1]), ({"filter": "used"}, [2, 1]), ({"filter": "unused"}, [3])])
def test_filters(view, ids):
    assert js(f"m.filterRows({ROWS}, {json.dumps(view)}).map((r) => r.tpl.id)") == ids


@needs_node
@pytest.mark.parametrize("extra", [
    {},
    {"editor_mode": "visual", "starter_layout": "classic_logo_details"},
    {"editor_mode": "raw_html", "html_body": "<p>Hello {{first_name}}</p>"},
])
def test_duplicate_is_accepted_and_never_default(env, extra):
    seed_world()
    src = env.post("/api/templates", headers=AUTH, json={"name": "Source", "cta_label": "Book", "is_default": True, **extra})
    assert src.status_code == 200, src.text
    src = src.json()
    body = js(f"m.duplicateBody({json.dumps(src)})")
    copy = env.post("/api/templates", headers=AUTH, json=body)
    assert copy.status_code == 200, copy.text
    copy = copy.json()
    assert copy["name"] == "Source (copy)" and not copy["is_default"]
    for k in ("cta_label", "editor_mode", "visual_json", "html_body", "legal_notice_id"):
        assert copy[k] == src[k], k


@needs_node
def test_blank_document_is_valid(env):
    seed_world()
    r = env.post("/api/templates", headers=AUTH, json={"name": "Blank", "editor_mode": "visual", "visual_json": js("m.blankDocument()")})
    assert r.status_code == 200, r.text
    doc = json.loads(r.json()["visual_json"])
    assert doc["schemaVersion"] == 2
    assert doc["newMessage"][0]["columns"][0]["blocks"] == []


def test_bootstrap_includes_the_designer_starter_set(env):
    seed_world()
    templates = env.get("/api/templates", headers=AUTH).json()
    names = [t["name"] for t in templates]
    assert names[0] == "Portrait and campaign"
    assert sum(1 for t in templates if t["is_default"]) == 1
    assert len(set(names)) >= 4
    assert {"Logo beside details", "Centered studio", "Short reply"} <= set(names)


def test_raw_html_preview_drops_scripts(env):
    seed_world()
    r = env.post("/api/templates", headers=AUTH, json={"name": "Raw", "editor_mode": "raw_html",
                                                       "html_body": "<p onclick='x()'>Hi</p><script>alert(1)</script>"})
    if r.status_code == 200:
        html = env.get(f"/api/templates/{r.json()['id']}/preview", headers=AUTH).json()["preview_html"]
        assert "<script" not in html and "onclick" not in html
    else:
        assert r.status_code == 422
