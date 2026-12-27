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
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", "admin-token-for-tests-0123456789abcdef")
    from app.config import get_settings
    get_settings.cache_clear()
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


# ---- S7: CSP on / and /static/builder ---------------------------------------------------------

def test_s7_csp_strict_no_cdn(api):
    r = api.get("/")
    csp = r.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "unsafe-eval" not in csp
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert "cdn.jsdelivr" not in csp
    assert "fonts.googleapis" not in csp
    assert "font-src 'self'" in csp

    # Builder assets (may 404 if not yet built — still check CSP on a static path)
    r2 = api.get("/static/styles.css")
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
        "starter_layout": "social_cta",
    })
    assert r.status_code == 200, r.text
    tid = r.json()["id"]

    ext = api.get(f"/api/templates/{tid}/preview?audience=external", headers=AUTH)
    assert ext.status_code == 200
    assert "Learn more" in ext.json()["html"]

    inn = api.get(f"/api/templates/{tid}/preview?audience=internal", headers=AUTH)
    assert inn.status_code == 200
    assert "Learn more" not in inn.json()["html"]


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


# ---- S12: builder-bundle CI workflow ----------------------------------------------------------

def test_s12_builder_bundle_workflow():
    path = ROOT / ".github/workflows/builder-bundle.yml"
    assert path.is_file(), "builder-bundle.yml must exist"
    wf = yaml.safe_load(path.read_text())
    on = wf[True]
    assert "pull_request" in on and "push" in on
    paths = on["pull_request"].get("paths") or []
    assert any("static/builder" in p for p in paths)
    assert wf["permissions"] == {"contents": "read"}
    text = path.read_text()
    # Workflow rebuilds via build.sh (which runs npm ci + node build.mjs).
    assert "static/builder/build.sh" in text or ("npm ci" in text and "npm run build" in text)
    assert "static/builder/dist" in text
    build_sh = (ROOT / "static/builder/build.sh").read_text()
    assert "npm ci" in build_sh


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
