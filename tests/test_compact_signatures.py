"""Full vs compact signature variants (new mail vs reply/forward)."""

from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from app import services
from app.db import Base, migrate
from app.render import RenderContext, plain_text_fallback, render_signature
from app.signature_html import sanitize_signature
from tests.rules_fixtures import AUTH


def _ctx(**overrides) -> RenderContext:
    base = dict(
        org_name="Acme",
        primary_color="#0B3D2E",
        accent_color="#C45C26",
        font_stack="Arial, Helvetica, sans-serif",
        website_url="https://acme.example",
        logo_url="https://cdn.example/logo.png",
        show_logo=True,
        show_photo=True,
        cta_label="Learn more",
        cta_url="https://acme.example/campaign",
        social_linkedin=True,
        social_x=False,
        social_website=True,
        first_name="Alex",
        last_name="Rivera",
        job_title="Head of IT",
        department="IT",
        email="alex@acme.example",
        phone="+1-555-0100",
        mobile="+1-555-0199",
        linkedin_url="https://www.linkedin.com/in/alex",
        x_url="",
        photo_url="https://cdn.example/photo.jpg",
        legal_html="Confidential. Do not forward.",
        legal_marker="SIGNOPS-LEGAL",
        include_legal=True,
        compact_include_legal=False,
    )
    base.update(overrides)
    return RenderContext(**base)


def test_compact_omits_logo_photo_cta_and_visible_legal_by_default():
    html = render_signature(_ctx(), variant="compact")
    assert "Alex Rivera" in html
    assert "Head of IT" in html and "IT" in html
    assert "alex@acme.example" in html
    assert "+1-555-0100" in html
    assert "cdn.example/logo.png" not in html
    assert "cdn.example/photo.jpg" not in html
    assert "Learn more" not in html
    assert "LinkedIn" not in html
    assert "Confidential" not in html
    assert "SIGNOPS-LEGAL" in html  # hidden dedup marker kept
    assert 'border-top:1px solid #EAECF0' in html
    assert "<script" not in html.lower()


def test_compact_include_legal_shows_visible_notice_and_marker():
    html = render_signature(_ctx(compact_include_legal=True), variant="compact")
    assert "Confidential. Do not forward." in html
    assert "SIGNOPS-LEGAL" in html


def test_full_variant_unchanged_when_compact_flags_set():
    html = render_signature(_ctx(compact_include_legal=True), variant="full")
    assert "cdn.example/logo.png" in html
    assert "Learn more" in html
    assert "Confidential" in html


def test_compact_escapes_xss_in_name_and_title():
    html = render_signature(
        _ctx(first_name='<img src=x onerror=alert(1)>', job_title='<script>alert(1)</script>'),
        variant="compact",
    )
    assert "<script>" not in html
    assert "<img " not in html
    assert "&lt;img" in html and "&lt;script&gt;" in html
    clean = sanitize_signature(html, hard_limit=30000)
    assert clean.ok
    assert "<script>" not in clean.html


def test_compact_plain_text_omits_legal_unless_included():
    text = plain_text_fallback(_ctx(), variant="compact")
    assert "Alex Rivera" in text
    assert "Head of IT" in text
    assert "Confidential" not in text
    text2 = plain_text_fallback(_ctx(compact_include_legal=True), variant="compact")
    assert "Confidential" in text2


def test_migrate_adds_compact_columns_to_existing_templates_table(tmp_path):
    """Additive migration: older DBs without the columns pick them up with False defaults."""
    path = tmp_path / "legacy.db"
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    # Create a pre-feature schema without the compact columns.
    with eng.begin() as conn:
        conn.execute(text(
            "CREATE TABLE organizations ("
            "id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL, "
            "primary_color VARCHAR(20), accent_color VARCHAR(20), font_stack VARCHAR(200), "
            "website_url VARCHAR(500), logo_asset_id INTEGER, legal_marker VARCHAR(28), "
            "created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE signature_templates ("
            "id INTEGER PRIMARY KEY, organization_id INTEGER NOT NULL, name VARCHAR(200) NOT NULL, "
            "layout VARCHAR(50), show_photo BOOLEAN, show_logo BOOLEAN, cta_label VARCHAR(120), "
            "cta_url VARCHAR(500), social_linkedin BOOLEAN, social_x BOOLEAN, social_website BOOLEAN, "
            "locked BOOLEAN, legal_notice_id INTEGER, is_default BOOLEAN, created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE app_meta (key VARCHAR(100) PRIMARY KEY, value TEXT, created_at DATETIME)"
        ))
        conn.execute(text(
            "INSERT INTO organizations (id, name, primary_color, accent_color, font_stack, "
            "website_url, created_at) VALUES (1, 'Acme', '#0B3D2E', '#C45C26', 'Arial', '', "
            "'2024-01-01')"
        ))
        conn.execute(text(
            "INSERT INTO signature_templates (id, organization_id, name, layout, show_photo, "
            "show_logo, cta_label, cta_url, social_linkedin, social_x, social_website, locked, "
            "is_default, created_at) VALUES (1, 1, 'Standard', 'classic', 0, 1, '', '', 1, 0, 1, "
            "1, 1, '2024-01-01')"
        ))
    # Register remaining tables then migrate.
    from app import models as _models  # noqa: F401

    Base.metadata.create_all(bind=eng)
    migrate(eng)
    insp = inspect(eng)
    cols = {c["name"] for c in insp.get_columns("signature_templates")}
    assert "compact_reply_enabled" in cols
    assert "compact_include_legal" in cols
    with eng.connect() as conn:
        row = conn.execute(
            text(
                "SELECT compact_reply_enabled, compact_include_legal "
                "FROM signature_templates WHERE id = 1"
            )
        ).one()
    assert int(row[0]) == 0 and int(row[1]) == 0


def test_templates_default_compact_flags_false(env):
    tpl = env.get("/api/templates", headers=AUTH).json()[0]
    assert tpl["compact_reply_enabled"] is False
    assert tpl["compact_include_legal"] is False


def test_patch_template_compact_flags(env):
    tpl = env.get("/api/templates", headers=AUTH).json()[0]
    r = env.patch(
        f"/api/templates/{tpl['id']}",
        json={"compact_reply_enabled": True, "compact_include_legal": True},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    assert r.json()["compact_reply_enabled"] is True
    assert r.json()["compact_include_legal"] is True


def test_employee_signature_variant_compact(env):
    people = env.post(
        "/api/employees/import",
        headers=AUTH,
        files={"file": (
            "p.csv",
            b"email,first_name,last_name,job_title,department,phone\n"
            b"alex@acme.example,Alex,Rivera,Engineer,IT,+1-555-0100\n",
            "text/csv",
        )},
    )
    assert people.status_code == 200, people.text
    emp = env.get("/api/employees", headers=AUTH).json()[0]
    full = env.get(f"/api/employees/{emp['id']}/signature?variant=full", headers=AUTH)
    compact = env.get(f"/api/employees/{emp['id']}/signature?variant=compact", headers=AUTH)
    assert full.status_code == 200 and compact.status_code == 200
    assert full.json()["variant"] == "full"
    assert compact.json()["variant"] == "compact"
    assert "Alex Rivera" in compact.json()["html"]
    # Full may include logo/legal; compact must not include the CTA row style from full brand block
    # when default template has empty CTA — compare legal / structure instead.
    assert compact.json()["html"] != full.json()["html"]
    bad = env.get(f"/api/employees/{emp['id']}/signature?variant=nope", headers=AUTH)
    assert bad.status_code == 200 and bad.json()["variant"] == "full"


def test_draft_preview_variant_compact(env):
    r = env.post(
        "/api/templates/preview",
        json={
            "name": "Draft",
            "show_logo": True,
            "cta_label": "Book a demo",
            "cta_url": "https://example.com/demo",
            "include_legal": True,
            "variant": "compact",
            "compact_include_legal": False,
        },
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["variant"] == "compact"
    assert "Julia" in data["html"]
    assert "Book a demo" not in data["html"]
    assert "Unauthorized use is prohibited" not in data["html"]
    assert "SIGNOPS-LEGAL" in data["html"]


def test_signature_variant_for_compose_helpers():
    class T:
        compact_reply_enabled = False

    t = T()
    assert services.signature_variant_for_compose(t, "reply") == "full"
    t.compact_reply_enabled = True
    assert services.signature_variant_for_compose(t, "reply") == "compact"
    assert services.signature_variant_for_compose(t, "forward") == "compact"
    assert services.signature_variant_for_compose(t, "new") == "full"
    assert services.signature_variant_for_compose(t, "weird") == "full"
    assert services.signature_variant_for_compose(None, "reply") == "full"


def test_console_template_ui_has_compact_toggles(env):
    html = env.get("/", headers=AUTH).text
    assert 'name="compact_reply_enabled"' in html
    assert 'name="compact_include_legal"' in html
    assert "Use compact signature on replies" in html
    assert "Compact reply" in html
    assert "licensed users" in html.lower() or "licensed user" in html.lower()
    assert "seats" not in html.lower()
    js = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text()
    assert "compact_reply_enabled" in js
    assert "templatePreviewVariant" in js
    assert "setTemplatePreviewVariant" in js
