"""Phase 5 Visual Signature Designer — mandatory security tests S1–S12."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from tests.rules_fixtures import AUTH, seed_world, session

ROOT = Path(__file__).resolve().parents[1]


def _auth_client(client, monkeypatch):
    from tests.session_fixtures import enable_admin_session

    enable_admin_session(client, monkeypatch)
    return client


@pytest.fixture()
def api(client, monkeypatch):
    return _auth_client(client, monkeypatch)


def _visual_doc(**overrides):
    from app.visual import starter_layout, dumps_visual_json
    doc = starter_layout("social_cta")
    doc.update(overrides)
    return dumps_visual_json(doc)


# ---- S1: sanitize html_body on save -----------------------------------------------------------

def test_s1_script_and_handlers_stripped_or_422(api):
    seed_world()
    # Script tags are stripped by sanitizer; empty after sanitize → 422
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Raw XSS",
        "editor_mode": "raw_html",
        "html_body": '<script>alert(1)</script><img src=x onerror=alert(1)>'
                     '<a href="javascript:alert(1)">x</a>',
    })
    # Sanitizer removes script/handlers/js href; img without https src errors → 422
    assert r.status_code == 422, r.text

    # Surviving safe HTML is stored without script/onerror/javascript:
    r2 = api.post("/api/templates", headers=AUTH, json={
        "name": "Raw Safe",
        "editor_mode": "raw_html",
        "html_body": '<p>Hello <b>world</b></p><a href="https://example.com">link</a>',
    })
    assert r2.status_code == 200, r2.text
    body = r2.json()["html_body"]
    assert "<script" not in body.lower()
    assert "onerror" not in body.lower()
    assert "javascript:" not in body.lower()


# ---- S2: block-html / unknown → 422 -----------------------------------------------------------

def test_s2_block_html_and_unknown_422(api):
    seed_world()
    bad = json.dumps({
        "version": 1,
        "root": ["h"],
        "blocks": {"h": {"type": "block-html", "props": {"contents": "<b>x</b>"}}},
    })
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Bad Html Block", "editor_mode": "visual", "visual_json": bad,
    })
    assert r.status_code == 422
    assert r.json()["detail"]["code"] in ("forbidden_block", "visual_error")

    unknown = json.dumps({
        "version": 1,
        "root": ["u"],
        "blocks": {"u": {"type": "mystery", "props": {}}},
    })
    r2 = api.post("/api/templates", headers=AUTH, json={
        "name": "Unknown Block", "editor_mode": "visual", "visual_json": unknown,
    })
    assert r2.status_code == 422


# ---- S3: merge escapes XSS --------------------------------------------------------------------

def test_s3_merge_escapes_xss_in_text_and_attrs(api):
    seed_world()
    from app import models
    db = session()
    emp = db.query(models.Employee).filter_by(email="g0@acme.example").one()
    emp.first_name = '<img src=x onerror=alert(1)>'
    emp.last_name = "Test"
    db.commit()
    emp_id = emp.id
    db.close()

    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Visual Escape",
        "editor_mode": "visual",
        "starter_layout": "classic_logo_details",
    })
    assert r.status_code == 200, r.text
    tid = r.json()["id"]

    # Assign template to employee via override isn't needed — preview with employee_id
    prev = api.get(
        f"/api/templates/{tid}/preview?employee_id={emp_id}",
        headers=AUTH,
    )
    assert prev.status_code == 200, prev.text
    html = prev.json()["html"]
    assert "<img src=x onerror" not in html
    assert "&lt;img" in html or "&#" in html or "&lt;img src=x" in html
    # Sandbox preview present
    assert prev.json()["preview_html"]


# ---- S4: data:/http: img blocked --------------------------------------------------------------

def test_s4_data_and_http_img_blocked(api):
    seed_world()
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Data Img",
        "editor_mode": "raw_html",
        "html_body": '<img src="data:image/png;base64,AAAA" alt="x"/>',
    })
    assert r.status_code == 422

    r2 = api.post("/api/templates", headers=AUTH, json={
        "name": "Http Img",
        "editor_mode": "raw_html",
        "html_body": '<img src="http://evil.example/x.png" alt="x"/>',
    })
    assert r2.status_code == 422


# ---- S5: cross-org employee preview → 404 -----------------------------------------------------

def test_s5_cross_org_employee_preview_404(api, tmp_path, monkeypatch):
    seed_world()
    from app import models, services
    import app.db as dbmod

    db = session()
    other = models.Organization(name="Other Org")
    db.add(other)
    db.flush()
    foreign = models.Employee(
        organization_id=other.id, email="spy@other.example",
        first_name="Spy", last_name="Other", active=True,
    )
    db.add(foreign)
    db.commit()
    foreign_id = foreign.id
    db.close()

    tpl = api.get("/api/templates", headers=AUTH).json()[0]
    r = api.get(
        f"/api/templates/{tpl['id']}/preview?employee_id={foreign_id}",
        headers=AUTH,
    )
    assert r.status_code == 404


# ---- S6: cross-org brand_kit / logo in JSON ---------------------------------------------------

def test_s6_cross_org_refs_refused(api):
    seed_world()
    from app import models
    db = session()
    other = models.Organization(name="Other Org 2")
    db.add(other)
    db.flush()
    kit = models.BrandKit(
        organization_id=other.id, name="Foreign", brand_name="Foreign",
        primary_color="#111111", accent_color="#222222",
    )
    db.add(kit)
    db.commit()
    kit_id = kit.id
    db.close()

    doc = {
        "version": 1,
        "root": ["logo"],
        "blocks": {
            "logo": {"type": "logo", "props": {"brand_kit_id": kit_id}},
        },
    }
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Cross Kit",
        "editor_mode": "visual",
        "visual_json": json.dumps(doc),
    })
    assert r.status_code == 422


# ---- S7: CSP on / and /static/designer --------------------------------------------------------

def test_s7_csp_strict_no_cdn(api):
    r = api.get("/")
    csp = r.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "unsafe-eval" not in csp
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert "cdn.jsdelivr" not in csp
    assert "fonts.googleapis" not in csp
    assert "font-src 'self'" in csp

    r2 = api.get("/static/designer/designer.js")
    assert r2.status_code == 200
    csp2 = r2.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp2


# ---- S8: detach preserves snapshot; restore works ---------------------------------------------

def test_s8_detach_and_restore(api):
    seed_world()
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Detach Me",
        "editor_mode": "visual",
        "starter_layout": "classic_logo_details",
    })
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    snap = r.json()["visual_json"]
    assert snap

    det = api.patch(f"/api/templates/{tid}", headers=AUTH, json={
        "editor_mode": "raw_html",
        "confirm_detach": True,
        "html_body": r.json()["html_body"],
    })
    assert det.status_code == 200, det.text
    body = det.json()
    assert body["editor_mode"] == "raw_html"
    assert body["visual_snapshot_json"]
    assert body["visual_json"] is None

    rest = api.patch(f"/api/templates/{tid}", headers=AUTH, json={
        "editor_mode": "visual",
        "restore_visual": True,
    })
    assert rest.status_code == 200, rest.text
    assert rest.json()["editor_mode"] == "visual"
    assert rest.json()["visual_json"]


# ---- S9: external_only CTA absent from internal -----------------------------------------------

def test_s9_external_only_stripped_internally(api):
    seed_world()
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "CTA External",
        "editor_mode": "visual",
        "visual_json": json.dumps({
            "schemaVersion": 2,
            "newMessage": [{"columns": [{"width": 100, "blocks": [{
                "type": "banner", "label": "Learn more", "href": "https://example.com/more",
                "external_only": True,
            }]}]}],
            "reply": [],
        }),
    })
    assert r.status_code == 200, r.text
    tid = r.json()["id"]

    ext = api.get(f"/api/templates/{tid}/preview?audience=external", headers=AUTH)
    assert ext.status_code == 200
    assert "Learn more" in ext.json()["html"]

    inn = api.get(f"/api/templates/{tid}/preview?audience=internal", headers=AUTH)
    assert inn.status_code == 200
    assert "Learn more" not in inn.json()["html"]


def test_s9_compact_internal_recompiles_not_reuse_compact_html(api):
    """Stored compact_html is external-compiled; compact+internal must recompile (S9)."""
    from app import models, services
    from app.visual import dumps_visual_json

    seed_world()
    doc = {
        "version": 1,
        "root": ["identity", "contact", "cta"],
        "blocks": {
            "identity": {"type": "identity", "external_only": False, "props": {}},
            # external_only contact is included in stored compact_html (audience=external)
            # but must vanish for audience=internal even when kind=compact.
            "contact": {
                "type": "contact",
                "external_only": True,
                "props": {"fields": ["email", "phone"]},
            },
            "cta": {
                "type": "cta",
                "external_only": True,
                "props": {"label": "EXTERNAL_ONLY_CTA", "url": "https://example.com/promo"},
            },
        },
    }
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Compact Internal Strip",
        "editor_mode": "visual",
        "visual_json": dumps_visual_json(doc),
        "compact_reply_enabled": True,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    tid = body["id"]
    assert body["compact_html"]
    assert "{{email}}" in body["compact_html"]  # external compact kept contact tokens

    db = session()
    org = db.query(models.Organization).first()
    emp = db.query(models.Employee).filter_by(email="g0@acme.example").one()
    emp.template_id = tid
    emp.template_source = "override"
    db.commit()

    compact_ext = services.render_employee(
        db, org, emp, variant="compact", audience="external", deploy=False,
    )
    compact_int = services.render_employee(
        db, org, emp, variant="compact", audience="internal", deploy=False,
    )
    db.close()

    assert "g0@acme.example" in compact_ext["html"]
    assert "g0@acme.example" not in compact_int["html"]


def test_s9_outlook_internal_html_compact_strips_external_only(api):
    """Outlook internal_html path (compact + audience=internal) strips external_only blocks."""
    from app import models, outlook_addin
    from app.visual import dumps_visual_json

    seed_world()
    doc = {
        "version": 1,
        "root": ["identity", "contact"],
        "blocks": {
            "identity": {"type": "identity", "external_only": False, "props": {}},
            "contact": {
                "type": "contact",
                "external_only": True,
                "props": {"fields": ["email"]},
            },
        },
    }
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Outlook Compact Internal",
        "editor_mode": "visual",
        "visual_json": dumps_visual_json(doc),
        "compact_reply_enabled": True,
    })
    assert r.status_code == 200, r.text
    tid = r.json()["id"]

    assert api.patch(
        "/api/org",
        headers=AUTH,
        json={"internal_signature_mode": "compact", "internal_domains": ["acme.example"]},
    ).status_code == 200

    db = session()
    org = db.query(models.Organization).first()
    emp = db.query(models.Employee).filter_by(email="g0@acme.example").one()
    emp.template_id = tid
    emp.template_source = "override"
    db.commit()

    # Same calls outlook_addin.signature() uses when internal_signature_mode == "compact".
    external_html = outlook_addin.render_for(
        db, org, emp, variant="full", audience="external",
    )
    internal_html = outlook_addin.render_for(
        db, org, emp, variant="compact", audience="internal",
    )
    emp_email = emp.email
    db.close()

    assert external_html and emp_email in external_html
    assert internal_html is not None
    assert emp_email not in internal_html


def test_cta_label_breakout_escaped_on_compile():
    """Literal text around {{tokens}} must always be html-escaped (no skip-on-token)."""
    from app.visual import compile_visual_html, parse_visual_json

    evil = 'Hi {{first_name}}</a><a href=https://evil.example>phish'
    doc = parse_visual_json({
        "version": 1,
        "root": ["cta"],
        "blocks": {
            "cta": {
                "type": "cta",
                "external_only": False,
                "props": {"label": evil, "url": "https://example.com/ok"},
            },
        },
    })
    html = compile_visual_html(doc)
    assert "</a><a href=https://evil.example>" not in html
    assert "&lt;/a&gt;" in html
    assert "{{first_name}}" in html  # token preserved through escape


def test_javascript_merge_token_url_rejected_422(api):
    seed_world()
    doc = {
        "version": 1,
        "root": ["cta"],
        "blocks": {
            "cta": {
                "type": "cta",
                "external_only": False,
                "props": {"label": "Click", "url": "javascript:{{first_name}}"},
            },
        },
    }
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "JS Token URL",
        "editor_mode": "visual",
        "visual_json": json.dumps(doc),
    })
    assert r.status_code == 422, r.text


def test_confirm_detach_required_for_visual_to_raw(api):
    seed_world()
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Detach Gate",
        "editor_mode": "visual",
        "starter_layout": "minimal_text",
    })
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    html_body = r.json()["html_body"]

    denied = api.patch(f"/api/templates/{tid}", headers=AUTH, json={
        "editor_mode": "raw_html",
        "html_body": html_body,
    })
    assert denied.status_code == 422, denied.text

    ok = api.patch(f"/api/templates/{tid}", headers=AUTH, json={
        "editor_mode": "raw_html",
        "confirm_detach": True,
        "html_body": html_body,
    })
    assert ok.status_code == 200, ok.text
    assert ok.json()["editor_mode"] == "raw_html"


def test_visual_json_size_depth_and_block_limits(api):
    seed_world()

    huge = {"version": 1, "root": ["a"], "blocks": {"a": {"type": "identity", "props": {}}}}
    # Inflate encoded size past 200 KB with a large props string (still valid JSON structure).
    huge["blocks"]["a"]["props"]["pad"] = "x" * 210_000
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Too Big",
        "editor_mode": "visual",
        "visual_json": json.dumps(huge),
    })
    assert r.status_code == 422, r.text

    deep = {"version": 1, "root": ["r"], "blocks": {"r": {"type": "identity", "props": {}}}}
    node = deep["blocks"]["r"]["props"]
    for i in range(10):
        node["n"] = {}
        node = node["n"]
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Too Deep",
        "editor_mode": "visual",
        "visual_json": json.dumps(deep),
    })
    assert r.status_code == 422, r.text

    blocks = {f"b{i}": {"type": "identity", "props": {}} for i in range(81)}
    many = {"version": 1, "root": list(blocks.keys())[:1], "blocks": blocks}
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Too Many Blocks",
        "editor_mode": "visual",
        "visual_json": json.dumps(many),
    })
    assert r.status_code == 422, r.text


# ---- S10: compact_html used for reply when set ------------------------------------------------

def test_s10_compact_html_for_reply(api):
    seed_world()
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Compact Body",
        "editor_mode": "raw_html",
        "html_body": "<p>FULL SIGNATURE MARKER</p>",
        "compact_html": "<p>COMPACT SIGNATURE MARKER</p>",
        "compact_reply_enabled": True,
    })
    assert r.status_code == 200, r.text
    tid = r.json()["id"]

    # Assign to employee
    from app import models
    db = session()
    emp = db.query(models.Employee).filter_by(email="g0@acme.example").one()
    emp.template_id = tid
    emp.template_source = "override"
    db.commit()
    emp_id = emp.id
    db.close()

    full = api.get(f"/api/employees/{emp_id}/signature?variant=full", headers=AUTH)
    assert "FULL SIGNATURE MARKER" in full.json()["html"]

    compact = api.get(f"/api/employees/{emp_id}/signature?variant=compact", headers=AUTH)
    assert "COMPACT SIGNATURE MARKER" in compact.json()["html"]


# ---- S11: Gmail push hash stable after sanitize -----------------------------------------------

def test_s11_gmail_hash_stable_after_sanitize(api):
    from app.signature_html import content_hash, normalize_for_compare, sanitize_signature

    seed_world()
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Hash Stable",
        "editor_mode": "visual",
        "starter_layout": "minimal_text",
    })
    assert r.status_code == 200
    tid = r.json()["id"]

    from app import models, services
    db = session()
    org = db.query(models.Organization).first()
    emp = db.query(models.Employee).filter_by(email="g0@acme.example").one()
    emp.template_id = tid
    emp.template_source = "override"
    db.commit()
    a = services.render_employee(db, org, emp, deploy=False)
    b = services.render_employee(db, org, emp, deploy=False)
    db.close()
    assert content_hash(normalize_for_compare(a["html"])) == content_hash(
        normalize_for_compare(b["html"])
    )
    # Double sanitize is idempotent
    s1 = sanitize_signature(a["html"])
    s2 = sanitize_signature(s1.html)
    assert s1.html == s2.html


# ---- S12: designer-bundle CI workflow ---------------------------------------------------------

def test_s12_designer_bundle_workflow():
    path = ROOT / ".github/workflows/designer-bundle.yml"
    assert path.is_file(), "designer-bundle.yml must exist"
    wf = yaml.safe_load(path.read_text())
    on = wf[True]
    assert "pull_request" in on and "push" in on
    assert on["pull_request"] is None
    paths = on["push"].get("paths") or []
    assert any("static/designer" in p for p in paths)
    assert wf["permissions"] == {"contents": "read"}
    text = path.read_text()
    assert "static/designer/build.sh" in text
    build_sh = (ROOT / "static/designer" / "build.sh").read_text()
    pin_line = (ROOT / "static/designer" / "PIN.txt").read_text().splitlines()[0]
    assert pin_line.startswith("signops-designer ")
    sha = pin_line.split(" ", 1)[1]
    assert len(sha) == 40 and set(sha) <= set("0123456789abcdef")
    assert sha in (ROOT / "static/designer" / "PIN.txt").read_text()
    assert f'SHA="{sha}"' in build_sh
    assert "rebuild-and-diff" in wf["jobs"]
    job = wf["jobs"]["rebuild-and-diff"]
    steps = job["steps"]
    assert not any("continue-on-error" in s for s in steps)
    scope = steps[1]
    assert scope["id"] == "scope" and "if" not in scope
    assert r"^(static/designer/|\.github/workflows/designer-bundle\.yml$)" in scope["run"]
    assert all(s["if"] == "steps.scope.outputs.code == 'true'" for s in steps[2:])
    assert "secrets." not in text
    fetch, build = steps[-2:]
    assert fetch["env"]["DESIGNER_SHA"] == sha
    assert "https://github.com/darrenbell09/signops-designer" in fetch["run"]
    assert build["env"]["SIGNOPS_DESIGNER_SRC"] and build["run"] == "bash static/designer/build.sh"
    assert "/static/designer/social/" in (ROOT / "static/designer" / "designer.js").read_text()
    assert not (ROOT / "static" / "builder").exists()
    assert not (ROOT / ".github" / "workflows" / "builder-bundle.yml").exists()


def test_classic_template_create_unchanged(api):
    """Existing classic path stays backward-compatible (four-eyes / signops-pro)."""
    seed_world()
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Classic Only",
        "show_logo": True,
        "show_photo": False,
        "cta_label": "Go",
        "cta_url": "https://example.com/go",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["editor_mode"] == "classic"
    assert body.get("visual_json") is None
    assert body.get("html_body") is None


def test_audit_labels_include_phase5():
    text = (ROOT / "static/audit.js").read_text()
    for action in ("template_visual_save", "template_detach_raw", "template_restore_visual"):
        assert action in text
