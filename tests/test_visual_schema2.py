"""Schema-2 visual parse, SignOps v1 migrate, and token-preserving compile."""

from __future__ import annotations

import json

import pytest

from tests.rules_fixtures import AUTH, seed_world

STARTERS = (
    "classic_logo_details",
    "headshot_brand_rail",
    "compact_reply",
    "minimal_text",
    "social_cta",
    "legal_heavy",
    "executive_multi_office",
)


def _auth_client(client, monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", "admin-token-for-tests-0123456789abcdef")
    from app.config import get_settings
    get_settings.cache_clear()
    return client


@pytest.fixture()
def api(client, monkeypatch):
    return _auth_client(client, monkeypatch)


def _schema2_doc(**overrides):
    doc = {
        "schemaVersion": 2,
        "id": "sig_test",
        "name": "Schema Two",
        "brandKitId": "",
        "newMessage": [{
            "id": "row1",
            "columns": [{
                "id": "col1",
                "width": 100,
                "blocks": [
                    {
                        "id": "name",
                        "type": "text",
                        "content": "{{display_name}}",
                        "style": {"color": "primary", "font": "brand", "fontSize": 16,
                                  "fontWeight": 700, "lineHeight": 1.4, "letterSpacing": 0,
                                  "align": "left", "bold": True, "paddingY": 2, "link": ""},
                        "spacing": {"padding": 0, "margin": 0},
                        "visibility": {"hideOnReply": False, "hideOnMobile": False},
                    },
                    {
                        "id": "social",
                        "type": "social",
                        "networks": [
                            {"id": "li", "network": "linkedin",
                             "link": {"kind": "token", "token": "linkedin_url"}},
                            {"id": "web", "network": "website",
                             "link": {"kind": "token", "token": "website_url"}},
                        ],
                        "iconStyle": "brand",
                        "size": 18,
                        "color": "primary",
                        "iconGap": 8,
                        "style": {"color": "ink", "font": "brand", "fontSize": 13,
                                  "fontWeight": 400, "lineHeight": 1.4, "letterSpacing": 0,
                                  "align": "left", "bold": False, "paddingY": 2, "link": ""},
                        "spacing": {"padding": 0, "margin": 0},
                        "visibility": {"hideOnReply": False, "hideOnMobile": False},
                    },
                    {
                        "id": "legal",
                        "type": "legal",
                        "content": "",
                        "style": {"color": "muted", "font": "brand", "fontSize": 11,
                                  "fontWeight": 400, "lineHeight": 1.4, "letterSpacing": 0,
                                  "align": "left", "bold": False, "paddingY": 2, "link": ""},
                        "spacing": {"padding": 0, "margin": 0},
                        "visibility": {"hideOnReply": False, "hideOnMobile": False},
                    },
                ],
                "spacing": {"padding": 0, "margin": 0},
                "background": "",
                "borderWidth": 0,
                "borderColor": "",
                "valign": "top",
            }],
            "valign": "top",
            "gap": 12,
            "spacing": {"padding": 0, "margin": 0},
            "background": "",
            "borderWidth": 0,
            "borderColor": "",
            "visibility": {"hideOnReply": False, "hideOnMobile": False},
        }],
        "reply": [{
            "id": "reply1",
            "columns": [{
                "id": "rcol",
                "width": 100,
                "blocks": [{
                    "id": "rname",
                    "type": "text",
                    "content": "{{display_name}}",
                    "style": {"color": "ink", "font": "brand", "fontSize": 13,
                              "fontWeight": 700, "lineHeight": 1.4, "letterSpacing": 0,
                              "align": "left", "bold": True, "paddingY": 1, "link": ""},
                    "spacing": {"padding": 0, "margin": 0},
                    "visibility": {"hideOnReply": False, "hideOnMobile": False},
                }],
                "spacing": {"padding": 0, "margin": 0},
                "background": "",
                "borderWidth": 0,
                "borderColor": "",
                "valign": "top",
            }],
            "valign": "top",
            "gap": 12,
            "spacing": {"padding": 0, "margin": 0},
            "background": "",
            "borderWidth": 0,
            "borderColor": "",
            "visibility": {"hideOnReply": False, "hideOnMobile": False},
        }],
        "updatedAt": "",
    }
    doc.update(overrides)
    return doc


@pytest.mark.parametrize("name", STARTERS)
def test_starters_migrate_to_schema2(name):
    from app.visual import starter_layout
    from app.visual_v2 import is_schema2

    doc = starter_layout(name)
    assert doc["schemaVersion"] == 2
    assert is_schema2(doc)
    assert isinstance(doc["newMessage"], list) and doc["newMessage"]
    assert isinstance(doc["reply"], list) and doc["reply"]


def test_merge_keeps_mid_line_contact_separators():
    from app.visual import merge_tokens

    html = (
        '<td>'
        '<span data-collapse="email">{{email}}</span>'
        '<span data-sep="1" style="color:#D0D5DD;padding:0 6px;">|</span>'
        '<span data-collapse="phone">{{phone}}</span>'
        '<span data-sep="1" style="color:#D0D5DD;padding:0 6px;">|</span>'
        '<span data-collapse="mobile">{{mobile}}</span>'
        '</td>'
    )
    base = {
        "primary_color": "#000", "accent_color": "#000", "font_stack": "Arial", "brand_name": "X",
    }
    filled, _ = merge_tokens(html, {**base, "email": "a@b.com", "phone": "+1", "mobile": "+2"})
    assert filled.count("|") == 2
    no_phone, _ = merge_tokens(html, {**base, "email": "a@b.com", "phone": "", "mobile": "+2"})
    assert no_phone.count("|") == 1
    assert 'data-collapse="phone"' not in no_phone
    no_email, _ = merge_tokens(html, {**base, "email": "", "phone": "+1", "mobile": "+2"})
    assert no_email.count("|") == 1
    assert 'data-collapse="email"' not in no_email
    assert no_email.strip().startswith("<td><span data-collapse=\"phone\"")


def test_compile_social_png_https_absolute(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test")
    from app.config import get_settings
    get_settings.cache_clear()
    from app.visual import compile_visual_html, parse_visual_json, starter_layout

    doc = parse_visual_json(starter_layout("classic_logo_details"))
    html = compile_visual_html(doc, public_base_url="https://example.test")
    assert "https://example.test/static/designer/social/brand/linkedin.png" in html
    assert "./assets/social" not in html
    assert "{{display_name}}" in html


def test_compile_legal_injects_notice_and_marker():
    from app.visual import compile_visual_html, parse_visual_json

    doc = parse_visual_json(_schema2_doc())
    html = compile_visual_html(
        doc,
        include_legal_html="<p>NOTICE-BODY-XYZ</p>",
        legal_marker="SIGNOPS-LEGAL",
        public_base_url="https://example.test",
    )
    assert "NOTICE-BODY-XYZ" in html
    assert "SIGNOPS-LEGAL" in html
    assert "{{display_name}}" in html


def test_unknown_block_type_refused():
    from app.visual import VisualValidationError, parse_visual_json

    bad = _schema2_doc()
    bad["newMessage"][0]["columns"][0]["blocks"].append({
        "id": "mystery",
        "type": "mystery",
        "style": {},
        "spacing": {},
        "visibility": {},
    })
    with pytest.raises(VisualValidationError) as exc:
        parse_visual_json(bad)
    assert exc.value.code in ("unknown_block", "visual_error")


def test_unknown_block_type_api_422(api):
    seed_world()
    bad = _schema2_doc()
    bad["newMessage"][0]["columns"][0]["blocks"][0]["type"] = "mystery"
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Unknown Schema2",
        "editor_mode": "visual",
        "visual_json": json.dumps(bad),
    })
    assert r.status_code == 422, r.text


def test_schema2_round_trip_preview(api, monkeypatch):
    # Keep the TestClient host; https origin so compiled social icons survive sanitizer.
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://testserver")
    from app.config import get_settings
    get_settings.cache_clear()
    seed_world()
    r = api.post("/api/templates", headers=AUTH, json={
        "name": "Schema2 Save",
        "editor_mode": "visual",
        "visual_json": json.dumps(_schema2_doc()),
    })
    assert r.status_code == 200, r.text
    body = r.json()
    saved = json.loads(body["visual_json"])
    assert saved["schemaVersion"] == 2
    assert "{{display_name}}" in (body.get("html_body") or "")
    assert "https://testserver/static/designer/social/brand/" in (body.get("html_body") or "")
    assert 'data-collapse="linkedin_url"' in (body.get("html_body") or "")
    prev = api.get(f"/api/templates/{body['id']}/preview", headers=AUTH)
    assert prev.status_code == 200, prev.text
    html = prev.json()["html"]
    assert html


def test_assets_path_rewritten_to_absolute_https():
    from app.visual import compile_visual_html, parse_visual_json

    doc = parse_visual_json(_schema2_doc())
    doc["newMessage"][0]["columns"][0]["blocks"].append({
        "id": "logo1",
        "type": "logo",
        "source": "custom",
        "src": "/assets/1/logo.png",
        "alt": "Logo",
        "width": 120,
        "href": "{{website_url}}",
        "style": {"color": "ink", "font": "brand", "fontSize": 13, "fontWeight": 400,
                  "lineHeight": 1.4, "letterSpacing": 0, "align": "left", "bold": False,
                  "paddingY": 2, "link": ""},
        "spacing": {"padding": 0, "margin": 0},
        "visibility": {"hideOnReply": False, "hideOnMobile": False},
    })
    html = compile_visual_html(parse_visual_json(doc), public_base_url="https://example.test")
    assert 'src="https://example.test/assets/1/logo.png"' in html
    assert 'src="/assets/1/logo.png"' not in html


@pytest.mark.parametrize("bad_src", [
    "javascript:alert(1)",
    "data:image/png;base64,AAAA",
    "http://evil.example/x.png",
])
def test_bad_image_urls_refused_on_parse(bad_src):
    from app.visual import VisualValidationError, parse_visual_json

    doc = _schema2_doc()
    doc["newMessage"][0]["columns"][0]["blocks"].append({
        "id": "logo1",
        "type": "logo",
        "source": "custom",
        "src": bad_src,
        "alt": "Logo",
        "width": 120,
        "href": "",
        "style": {"color": "ink", "font": "brand", "fontSize": 13, "fontWeight": 400,
                  "lineHeight": 1.4, "letterSpacing": 0, "align": "left", "bold": False,
                  "paddingY": 2, "link": ""},
        "spacing": {"padding": 0, "margin": 0},
        "visibility": {"hideOnReply": False, "hideOnMobile": False},
    })
    with pytest.raises(VisualValidationError):
        parse_visual_json(doc)


def test_gmail_push_uses_visual_html(api, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://testserver")
    from app.config import get_settings
    get_settings.cache_clear()
    seed_world()
    import app.db as dbmod
    from app import models, services
    from app.gmail_push import desired_signature

    created = api.post("/api/templates", headers=AUTH, json={
        "name": "Gmail Visual",
        "editor_mode": "visual",
        "visual_json": json.dumps(_schema2_doc()),
    })
    assert created.status_code == 200, created.text
    tpl_id = created.json()["id"]
    db = dbmod.SessionLocal()
    org = services.get_or_bootstrap_org(db)
    emp = db.query(models.Employee).filter(models.Employee.organization_id == org.id).first()
    assert emp is not None
    emp.template_id = tpl_id
    emp.linkedin_url = "https://www.linkedin.com/in/example"
    db.commit()
    clean = desired_signature(db, org, emp)
    db.close()
    assert clean.ok, clean.errors
    assert "https://testserver/static/designer/social/brand/linkedin.png" in clean.html
    assert "linkedin.com/in/example" in clean.html
    # Empty website_url collapses its icon wrapper.
    assert "social/brand/website.png" not in clean.html
