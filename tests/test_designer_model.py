"""Pure helpers behind the designer host."""

import json

from app.main import SAMPLE_PERSON
from app.visual import parse_visual_json
from tests.rules_fixtures import AUTH, seed_world
from tests.ui_helpers import needs_node, run_js

pytestmark = needs_node


def js(expr):
    return run_js("designer-model.js", expr)


def design(*blocks, reply=()):
    def rows(items):
        return [{"columns": [{"blocks": list(items)}]}]
    return {"schemaVersion": 2, "newMessage": rows(blocks), "reply": rows(reply)}


def test_blank_design_is_valid_and_unreadable_designs_throw():
    assert parse_visual_json(js("m.blankSchema2()"))["schemaVersion"] == 2
    assert js("m.readDesign(null)") is None
    assert js('(() => { try { m.readDesign(\'{"version":1}\'); } catch (e) { return e.message; } })()')


def test_payloads_are_accepted_by_the_api(env):
    seed_world()
    tpl = {"name": "T"}
    body = js(f"m.visualPayload({json.dumps(tpl)}, JSON.stringify(m.blankSchema2()))")
    saved = env.post("/api/templates", headers=AUTH, json=body).json()
    url = f"/api/templates/{saved['id']}"
    assert env.patch(url, headers=AUTH, json=js("m.detachPayload()")).json()["editor_mode"] == "raw_html"
    raw = js(f'm.rawPayload({json.dumps(tpl)}, "<p>Hi</p>")')
    assert env.patch(url, headers=AUTH, json=raw).status_code == 200
    view = {"employeeId": None, "audience": "internal", "variant": "compact"}
    preview = js(f"m.previewPayload({json.dumps(saved)}, {json.dumps(raw)}, {json.dumps(view)})")
    assert js('m.previewPayload({ id: 1 }, {}, {}).include_legal') is False
    r = env.post("/api/templates/preview", headers=AUTH, json=preview)
    assert r.status_code == 200, r.text


def test_visual_payload_renames_template_from_doc_name(env):
    """Designer rename lives in visual_json.name; visualPayload must send it as the API name."""
    seed_world()
    created = env.post(
        "/api/templates",
        headers=AUTH,
        json={"name": "Original", "editor_mode": "visual", "starter_layout": "classic_logo_details"},
    ).json()
    doc = json.loads(created["visual_json"])
    doc["name"] = "  Partner desk  "
    payload = js(f"m.visualPayload({json.dumps({'name': created['name']})}, {json.dumps(json.dumps(doc))})")
    assert payload["name"] == "Partner desk"
    saved = env.patch(f"/api/templates/{created['id']}", headers=AUTH, json=payload).json()
    assert saved["name"] == "Partner desk"
    listed = {t["id"]: t["name"] for t in env.get("/api/templates", headers=AUTH).json()}
    assert listed[created["id"]] == "Partner desk"
    # Placeholder / empty doc names keep the existing template name.
    doc["name"] = "Signature"
    keep = js(f"m.visualPayload({json.dumps({'name': 'Keep me'})}, {json.dumps(json.dumps(doc))})")
    assert keep["name"] == "Keep me"
    doc["name"] = "x" * 250
    assert len(js(f"m.visualPayload({json.dumps({'name': 'T'})}, {json.dumps(json.dumps(doc))})")["name"]) == 200


def test_design_key_ignores_the_name():
    a, b = {**design(), "name": "a"}, {**design(), "name": "b"}
    assert js(f"[m.designKey({json.dumps(json.dumps(a))}), m.designKey({json.dumps(json.dumps(b))})].every((k, _, all) => k === all[0])")


def test_legal_warning():
    text, legal = {"type": "text"}, {"type": "legal"}
    replies = {"compact_reply_enabled": True, "compact_include_legal": True}
    cases = [
        (design(), {}, {}),
        (design(text), {}, None),
        (design(text, legal), replies, {}),
        (design(text), {}, {}),
        (design(text, {**legal, "external_only": True}), {}, {}),
        (design(text, legal, reply=[text]), replies, {}),
    ]
    expr = "[" + ",".join(f"m.legalWarning({json.dumps(d)}, {json.dumps(t)}, {json.dumps(n)})" for d, t, n in cases) + "]"
    assert [bool(w) for w in js(expr)] == [False, False, False, True, True, True]


def test_notice_choice_matches_the_server():
    notices = json.dumps([{"id": 1, "is_active": True}, {"id": 2, "is_active": True}, {"id": 3, "is_active": False}])
    assert js(f"m.noticeFor({{}}, {notices}).id") == 2
    assert js(f"m.noticeFor({{ id: 9, legal_notice_id: 1 }}, {notices}).id") == 1
    assert js(f"m.noticeFor({{ id: 9, legal_notice_id: 3 }}, {notices})") is None


def test_plain_text_and_assets():
    assert js('m.plainText("<p>A &amp; B</p><p>&#67;&#x44;&nbsp;&bogus;</p>")') == "A & B CD &bogus;"
    assert js('m.assetSrc({ provider: "local", provider_ref: "1/a.png" })') == "/assets/1/a.png"
    assert js('m.assetSrc({ provider: "url", public_url: "https://e.com/a.png" })') == "https://e.com/a.png"


def test_canvas_uses_real_person_data():
    assert {k: v for k, v in SAMPLE_PERSON.items() if v} == js("m.SAMPLE")
    person = js('m.canvasPerson({ id: 4, email: "a@b.c" })')
    assert person["display_name"] == "a@b.c" and person["job_title"] == ""


def test_canvas_brand_follows_server_precedence():
    data = {
        "tpl": {"brand_kit_id": 1},
        "org": {"name": "Org", "website_url": "https://org.example", "logo_asset_id": 7},
        "kits": [{"id": 1, "brand_name": "One"}, {"id": 2, "brand_name": "Two", "email_domains": ["two.example"]}],
        "assets": [{"id": 7, "provider": "local", "provider_ref": "1/a.png"}],
        "emp": None, "notice": {"body_html": "<p>Notice</p>"},
    }
    brand = js(f"m.canvasBrand({json.dumps(data)})")
    assert (brand["name"], brand["websiteUrl"], brand["logoUrl"], brand["disclaimer"]) == ("One", "", "/assets/1/a.png", "Notice")
    assert brand["logoDarkOnTransparent"] is True
    data["emp"] = {"email": "x@two.example"}
    assert js(f"m.canvasBrand({json.dumps(data)})")["name"] == "Two"
