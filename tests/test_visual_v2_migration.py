"""SignOps v1 designs migrate to schema 2 without losing content or audience rules."""

import json

import pytest

from app import models, services
from app.visual import compile_visual_html, parse_visual_json
from app.visual_assets import iter_blocks
from tests.rules_fixtures import AUTH, seed_world, session


def v1(blocks, root=None):
    return {"version": 1, "root": root or list(blocks), "blocks": blocks}


def tree(doc, name="newMessage"):
    return list(iter_blocks({name: doc[name]}))


def types(doc, name="newMessage"):
    return [b["type"] for b in tree(doc, name)]


def test_identity_photo_sits_beside_text_and_is_left_out_of_replies():
    doc = parse_visual_json(v1({"i": {"type": "identity", "props": {"show_photo": True}}}))
    left, right = doc["newMessage"][0]["columns"]
    assert [b["type"] for b in left["blocks"]] == ["photo"]
    assert [b["content"] for b in right["blocks"]] == ["{{display_name}}", "{{job_title}}", "{{department}}"]
    assert types(doc, "reply") == ["text"] * 3


def test_contact_defaults_match_v1_and_unknown_fields_are_skipped():
    (block,) = tree(parse_visual_json(v1({"c": {"type": "contact"}})))
    assert len(block["fields"]) == 7 and block["layout"] == "inline" and "|" in block["separator"]
    (block,) = tree(parse_visual_json(v1({"c": {"type": "contact", "props": {"fields": ["fax", "email", 3, "email"]}}})))
    assert block["fields"] == ["email"]


def test_cta_keeps_accent_and_drops_links_that_are_not_https():
    doc = parse_visual_json(v1({
        "a": {"type": "cta", "props": {"label": "Go", "url": "https://example.com/x"}},
        "b": {"type": "cta", "props": {"url": "mailto:a@example.com"}},
        "c": {"type": "cta", "props": {"url": "{{first_name}}"}},
    }))
    a, b, c = tree(doc)
    assert (a["background"], a["label"], a["href"]) == ("accent", "Go", "https://example.com/x")
    assert b["href"] == c["href"] == ""


def test_external_only_survives_on_blocks_columns_and_replies():
    doc = parse_visual_json(v1({
        "cols": {"type": "columns", "external_only": True, "props": {"columns": [{"children": ["c"]}, {"children": []}]}},
        "c": {"type": "contact", "props": {"fields": ["phone"]}},
        "d": {"type": "contact", "external_only": True, "props": {"fields": ["mobile"]}},
        "l": {"type": "divider_legal"},
    }, ["cols", "d", "l"]))
    assert all(b["external_only"] for b in tree(doc)[:2])
    assert types(doc, "reply") == ["contact", "contact", "legal"]
    for compact in (False, True):
        html = compile_visual_html(doc, audience="internal", compact=compact, include_legal_html="NOTICE")
        assert "{{phone}}" not in html and "{{mobile}}" not in html and "NOTICE" in html


@pytest.mark.parametrize("bid", ["has space", "x" * 200, "ünïcode"])
def test_any_v1_id_and_repeats_get_unique_safe_ids(bid):
    doc = parse_visual_json(v1({bid: {"type": "identity"}}, [bid, bid]))
    ids = [b["id"] for b in iter_blocks(doc)]
    assert len(ids) == len(set(ids)) == 12


def test_largest_v1_design_still_migrates():
    doc = parse_visual_json(v1({f"b{i}": {"type": "identity", "props": {"show_photo": True}} for i in range(80)}))
    assert len(tree(doc)) == 320
    assert parse_visual_json(json.dumps(doc)) == doc


def test_reply_without_contact_details_falls_back_and_odd_refs_migrate():
    doc = parse_visual_json(v1({"g": {"type": "logo", "props": {"logo_asset_id": "+3"}}, "l": {"type": "divider_legal"}}))
    assert tree(doc)[0]["logo_asset_id"] == 3 and tree(doc, "reply") == []
    assert "{{logo_url}}" in compile_visual_html(doc, compact=True)


def test_migration_is_stable():
    raw = v1({"i": {"type": "identity"}, "s": {"type": "social", "props": {"x": True}}})
    doc = parse_visual_json(raw)
    assert doc == parse_visual_json(raw) == parse_visual_json(doc)


def test_stored_v1_rows_are_served_as_schema2_and_rendered_from_the_design(env):
    world = seed_world()
    tid = world["tpl"]["default"]
    raw = json.dumps(v1({"s": {"type": "social", "props": {"linkedin": True}}, "l": {"type": "divider_legal"}}))
    db = session()
    tpl = db.get(models.SignatureTemplate, tid)
    tpl.editor_mode, tpl.visual_json, tpl.visual_snapshot_json, tpl.html_body = "visual", raw, raw, "<p>STALE</p>"
    emp = db.get(models.Employee, world["ids"]["g0@acme.example"])
    emp.linkedin_url = "https://www.linkedin.com/in/g0"
    db.commit()
    html = services.render_employee(db, db.get(models.Organization, world["org_id"]), emp, deploy=False)["html"]
    db.close()
    assert "STALE" not in html and "/static/designer/social/brand/linkedin.png" in html
    served = next(t for t in env.get("/api/templates", headers=AUTH).json() if t["id"] == tid)
    assert json.loads(served["visual_json"])["schemaVersion"] == 2
    assert json.loads(served["visual_snapshot_json"])["schemaVersion"] == 2
