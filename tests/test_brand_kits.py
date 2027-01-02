"""Multi-brand kits per tenant: model, precedence, validation, authz, UI contracts."""

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text

from app.db import Base, migrate
from app.schemas import BrandKitCreate, BrandKitUpdate
from tests.rules_fixtures import AUTH, session
from tests.test_it_signin import idp, sso_client  # noqa: F401  (fixtures)
from tests.test_outlook_addin import (  # noqa: F401
    SIG,
    FakeJwks,
    add_employee,
    bearer,
    claims,
    configure as configure_addin,
    make_jwt,
)

STATIC = Path(__file__).resolve().parent.parent / "static"


def _kit(env, **overrides):
    body = {
        "name": "Subsidiary A",
        "brand_name": "Acme Subsidiary",
        "website_url": "https://sub.example",
        "primary_color": "#112233",
        "accent_color": "#AABBCC",
        "font_stack": None,
        "logo_asset_id": None,
        "email_domains": ["sub.example"],
    }
    body.update(overrides)
    r = env.post("/api/brand-kits", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def _import_person(env, email="ada@acme.example", first="Ada"):
    r = env.post(
        "/api/employees/import",
        headers=AUTH,
        files={"file": ("p.csv", f"email,first_name\n{email},{first}\n".encode(), "text/csv")},
    )
    assert r.status_code == 200, r.text
    people = env.get("/api/employees", headers=AUTH).json()
    return next(p for p in people if p["email"] == email)


# ---- zero-kit byte identity + additive migration ---------------------------------------


def test_zero_kit_org_renders_byte_identically(env):
    """No brand kits → Organization fields only; HTML matches today's single-brand path."""
    emp = _import_person(env)
    assert env.get("/api/brand-kits", headers=AUTH).json() == []
    before = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()
    assert before["html"]
    # Creating and deleting an unused kit must not change renders for unassigned people.
    kit = _kit(env, email_domains=["other.example"])
    mid = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()
    assert mid["html"] == before["html"]
    assert env.delete(f"/api/brand-kits/{kit['id']}", headers=AUTH).status_code == 204
    after = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()
    assert after["html"] == before["html"]
    assert after["preview_html"] == before["preview_html"]


def test_migrate_adds_brand_kit_columns_to_existing_db(tmp_path):
    path = tmp_path / "legacy-brand.db"
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    with eng.begin() as conn:
        conn.execute(text(
            "CREATE TABLE organizations ("
            "id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL, "
            "primary_color VARCHAR(20), accent_color VARCHAR(20), font_stack VARCHAR(200), "
            "website_url VARCHAR(500), logo_asset_id INTEGER, legal_marker VARCHAR(28), "
            "internal_domains TEXT DEFAULT '[]', internal_signature_mode VARCHAR(10) DEFAULT 'same', "
            "created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE employees ("
            "id INTEGER PRIMARY KEY, organization_id INTEGER NOT NULL, email VARCHAR(320) NOT NULL, "
            "first_name VARCHAR(120), last_name VARCHAR(120), job_title VARCHAR(200), "
            "department VARCHAR(200), phone VARCHAR(80), mobile VARCHAR(80), "
            "linkedin_url VARCHAR(500), x_url VARCHAR(500), photo_url VARCHAR(1000), "
            "template_id INTEGER, active BOOLEAN, display_name VARCHAR(256), office VARCHAR(200), "
            "company VARCHAR(200), source VARCHAR(20), external_id VARCHAR(128), "
            "created_at DATETIME, template_source VARCHAR(10), template_rule_id INTEGER, "
            "template_assigned_at DATETIME, is_shared_mailbox BOOLEAN DEFAULT 0)"
        ))
        conn.execute(text(
            "CREATE TABLE signature_templates ("
            "id INTEGER PRIMARY KEY, organization_id INTEGER NOT NULL, name VARCHAR(200) NOT NULL, "
            "layout VARCHAR(50), show_photo BOOLEAN, show_logo BOOLEAN, cta_label VARCHAR(120), "
            "cta_url VARCHAR(500), social_linkedin BOOLEAN, social_x BOOLEAN, social_website BOOLEAN, "
            "locked BOOLEAN, legal_notice_id INTEGER, is_default BOOLEAN, "
            "compact_reply_enabled BOOLEAN DEFAULT 0, compact_include_legal BOOLEAN DEFAULT 0, "
            "created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE app_meta (key VARCHAR(100) PRIMARY KEY, value TEXT, created_at DATETIME)"
        ))
        conn.execute(text(
            "INSERT INTO organizations (id, name, primary_color, accent_color, font_stack, "
            "website_url, created_at) VALUES (1, 'Acme', '#0B3D2E', '#C45C26', 'Arial', '', "
            "'2024-01-01')"
        ))
    from app import models as _models  # noqa: F401

    Base.metadata.create_all(bind=eng)
    migrate(eng)
    assert "brand_kits" in inspect(eng).get_table_names()
    emp_cols = {c["name"] for c in inspect(eng).get_columns("employees")}
    tpl_cols = {c["name"] for c in inspect(eng).get_columns("signature_templates")}
    assert "brand_kit_id" in emp_cols
    assert "brand_kit_id" in tpl_cols
    kit_cols = {c["name"] for c in inspect(eng).get_columns("brand_kits")}
    for needed in (
        "id", "organization_id", "name", "brand_name", "website_url",
        "primary_color", "accent_color", "font_stack", "logo_asset_id",
        "email_domains", "created_at", "updated_at",
    ):
        assert needed in kit_cols


# ---- precedence ----------------------------------------------------------------------


def test_precedence_employee_over_domain_over_template_over_org(env):
    emp = _import_person(env, email="ada@acme.example")
    templates = env.get("/api/templates", headers=AUTH).json()
    tpl_id = templates[0]["id"]

    org_kit_color = env.get("/api/org", headers=AUTH).json()["primary_color"]
    emp_kit = _kit(
        env, name="EmpKit", brand_name="Employee Brand",
        primary_color="#111111", email_domains=[],
    )
    domain_kit = _kit(
        env, name="DomainKit", brand_name="Domain Brand",
        primary_color="#222222", email_domains=["acme.example"],
    )
    tpl_kit = _kit(
        env, name="TplKit", brand_name="Template Brand",
        primary_color="#333333", email_domains=[],
    )
    assert env.patch(
        f"/api/templates/{tpl_id}", json={"brand_kit_id": tpl_kit["id"]}, headers=AUTH
    ).status_code == 200

    # Domain match wins over template (step 2 > 3). Brand name is logo alt only;
    # colours are the reliable HTML signal when no logo is set.
    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "#222222" in html
    assert "#333333" not in html

    # Clear domain kit domains so template wins.
    assert env.patch(
        f"/api/brand-kits/{domain_kit['id']}", json={"email_domains": []}, headers=AUTH
    ).status_code == 200
    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "#333333" in html
    assert "#222222" not in html

    # Employee assignment wins over everything.
    assert env.put(
        f"/api/employees/{emp['id']}/brand-kit",
        json={"brand_kit_id": emp_kit["id"]},
        headers=AUTH,
    ).status_code == 200
    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "#111111" in html
    assert "#333333" not in html
    assert org_kit_color not in html or org_kit_color == "#111111"


def test_dangling_and_cross_org_brand_kit_falls_through(env):
    from app import models

    emp = _import_person(env)
    kit = _kit(env, name="Local", brand_name="Local Brand", primary_color="#ABCDEF", email_domains=[])
    assert env.put(
        f"/api/employees/{emp['id']}/brand-kit",
        json={"brand_kit_id": kit["id"]},
        headers=AUTH,
    ).status_code == 200

    db = session()
    other = models.Organization(name="Other Co")
    db.add(other)
    db.flush()
    foreign = models.BrandKit(
        organization_id=other.id,
        name="Foreign",
        brand_name="Foreign Brand",
        primary_color="#0000FF",
        accent_color="#00FF00",
        website_url="",
        email_domains="[]",
    )
    db.add(foreign)
    db.flush()
    # Point employee at a cross-org kit id (direct write) — must fall through.
    row = db.get(models.Employee, emp["id"])
    row.brand_kit_id = foreign.id
    db.commit()
    foreign_id = foreign.id
    db.close()

    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "Foreign Brand" not in html
    assert "#0000FF" not in html

    # Dangling id also falls through.
    db = session()
    row = db.get(models.Employee, emp["id"])
    row.brand_kit_id = foreign_id + 9999
    db.commit()
    db.close()
    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "Foreign Brand" not in html


def test_exact_domain_match_no_suffix_and_punycode(env):
    emp = _import_person(env, email="user@acme.example")
    _kit(
        env, name="Acme", brand_name="Acme Exact",
        primary_color="#101010", email_domains=["acme.example"],
    )
    _kit(
        env, name="Evil", brand_name="Evil Brand",
        primary_color="#202020", email_domains=["evil-acme.example"],
    )
    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "#101010" in html
    assert "#202020" not in html

    # Punycode / IDN domain on a kit matches the sender domain after normalization.
    idn = _import_person(env, email="user@xn--bcher-kva.example", first="Idn")
    _kit(
        env, name="Books", brand_name="Bücher Brand",
        primary_color="#303030", email_domains=["bücher.example"],
    )
    html = env.get(f"/api/employees/{idn['id']}/signature", headers=AUTH).json()["html"]
    assert "#303030" in html


def test_duplicate_domain_across_kits_is_409(env):
    _kit(env, name="One", email_domains=["shared.example"])
    r = env.post(
        "/api/brand-kits",
        json={
            "name": "Two",
            "brand_name": "Two",
            "primary_color": "#111111",
            "accent_color": "#222222",
            "email_domains": ["Shared.Example"],
        },
        headers=AUTH,
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "domain_in_use"


# ---- Outlook sender / shared mailbox / preferred_username ------------------------------


@pytest.fixture()
def addin_brand(env, monkeypatch):
    """Outlook add-in harness with Ada linked and a shared mailbox on brands.example."""
    import httpx

    from app import models, outlook_addin, services, sso

    fake = FakeJwks()
    monkeypatch.setattr(
        sso, "http_client_factory", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle))
    )
    sso.jwks_cache.clear()
    outlook_addin.signature_cache.clear()
    configure_addin(monkeypatch)
    ada_id = add_employee()
    db = session()
    org = services.get_or_bootstrap_org(db)
    support = models.Employee(
        organization_id=org.id,
        email="support@brands.example",
        first_name="Support",
        last_name="Desk",
        is_shared_mailbox=True,
        active=True,
    )
    db.add(support)
    db.flush()
    services.replace_shared_mailbox_delegates(db, org, support, [ada_id])
    db.commit()
    db.close()
    headers = bearer(make_jwt(claims()))
    yield env, headers, outlook_addin
    sso.jwks_cache.clear()
    outlook_addin.signature_cache.clear()


def test_shared_mailbox_from_uses_mailbox_brand(addin_brand):
    env, headers, outlook_addin = addin_brand
    outlook_addin.signature_cache.clear()
    _kit(
        env, name="SupportBrand", brand_name="Support Brand Kit",
        primary_color="#445566", email_domains=["brands.example"],
    )
    _kit(
        env, name="AdaBrand", brand_name="Ada Personal Kit",
        primary_color="#778899", email_domains=["contoso.example"],
    )
    res = env.get(SIG + "?from_email=support@brands.example", headers=headers)
    assert res.status_code == 200, res.text
    assert "#445566" in res.json()["html"]
    assert "#778899" not in res.json()["html"]


def test_preferred_username_on_other_domain_gets_that_brand(addin_brand):
    env, _headers, outlook_addin = addin_brand
    outlook_addin.signature_cache.clear()
    _kit(
        env, name="AliasBrand", brand_name="Alias Domain Brand",
        primary_color="#99AABB", email_domains=["alias.example"],
    )
    _kit(
        env, name="PrimaryBrand", brand_name="Primary Domain Brand",
        primary_color="#CCDDEE", email_domains=["contoso.example"],
    )
    tok = make_jwt(claims(preferred_username="ada@alias.example"))
    # from_email = preferred_username on alias.example → that domain's brand.
    res = env.get(SIG + "?from_email=ada@alias.example", headers=bearer(tok))
    assert res.status_code == 200, res.text
    assert "#99AABB" in res.json()["html"]
    assert "#CCDDEE" not in res.json()["html"]


# ---- compact / internal / gmail / preview ----------------------------------------------


def test_compact_and_preview_preserve_resolved_brand(env):
    tpl = env.get("/api/templates", headers=AUTH).json()[0]
    assert env.patch(f"/api/templates/{tpl['id']}", headers=AUTH, json={"editor_mode": "classic"}).status_code == 200
    emp = _import_person(env, email="ada@brand.example")
    kit = _kit(
        env, name="CompactKit", brand_name="Compact Brand",
        primary_color="#121212", email_domains=["brand.example"],
    )
    templates = env.get("/api/templates", headers=AUTH).json()
    tpl_id = templates[0]["id"]
    assert env.patch(
        f"/api/templates/{tpl_id}",
        json={"compact_reply_enabled": True, "compact_include_legal": False},
        headers=AUTH,
    ).status_code == 200

    full = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()
    compact = env.get(
        f"/api/employees/{emp['id']}/signature?variant=compact", headers=AUTH
    ).json()
    assert "#121212" in full["html"]
    assert "#121212" in compact["html"]
    assert full["preview_html"] and "#121212" in full["preview_html"]

    # Template preview (sample person) uses template kit when sample domain does not match.
    assert env.patch(
        f"/api/templates/{tpl_id}", json={"brand_kit_id": kit["id"]}, headers=AUTH
    ).status_code == 200
    # Clear domain so template kit is what applies for the sample (example.com).
    assert env.patch(
        f"/api/brand-kits/{kit['id']}", json={"email_domains": []}, headers=AUTH
    ).status_code == 200
    preview = env.get(f"/api/templates/{tpl_id}/preview", headers=AUTH).json()
    assert "#121212" in preview["html"]


def test_gmail_push_uses_resolved_brand(env):
    from app import models, services
    from app.gmail_push import desired_signature

    emp = _import_person(env, email="g0@acme.example")
    _kit(
        env, name="GmailKit", brand_name="Gmail Brand",
        primary_color="#565656", email_domains=["acme.example"],
    )
    db = session()
    org = services.get_or_bootstrap_org(db)
    person = db.get(models.Employee, emp["id"])
    clean = desired_signature(db, org, person)
    db.close()
    assert clean.ok
    assert "#565656" in clean.html


# ---- validation ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"primary_color": "#fff"},
        {"primary_color": "red"},
        {"accent_color": "#GGGGGG"},
        {"website_url": "http://insecure.example"},
        {"website_url": "javascript:alert(1)"},
        {"website_url": "data:text/html,hi"},
        {"email_domains": ["*.acme.com"]},
        {"email_domains": ["user@acme.com"]},
        {"email_domains": ["acme.com:443"]},
        {"email_domains": ["127.0.0.1"]},
        {"unknown_field": "x"},
        {"name": None},
        {"brand_name": None},
        {"website_url": None},
        {"email_domains": None},
    ],
)
def test_create_rejects_invalid_inputs(env, payload):
    body = {
        "name": "Valid",
        "brand_name": "Valid Brand",
        "primary_color": "#0B3D2E",
        "accent_color": "#C45C26",
        "email_domains": [],
    }
    body.update(payload)
    r = env.post("/api/brand-kits", json=body, headers=AUTH)
    assert r.status_code == 422, payload


def test_cross_org_logo_and_kit_are_400(env):
    from app import models

    emp = _import_person(env)
    kit = _kit(env, name="Ours", email_domains=[])
    db = session()
    other = models.Organization(name="Other")
    db.add(other)
    db.flush()
    asset = models.Asset(
        organization_id=other.id,
        provider="url",
        provider_ref="https://cdn.other.example/x.png",
        filename="x.png",
        content_type="image/png",
        public_url="https://cdn.other.example/x.png",
    )
    foreign = models.BrandKit(
        organization_id=other.id,
        name="Theirs",
        brand_name="Theirs",
        primary_color="#010101",
        accent_color="#020202",
        website_url="",
        email_domains="[]",
    )
    db.add_all([asset, foreign])
    db.commit()
    asset_id, foreign_id = asset.id, foreign.id
    db.close()

    r = env.post(
        "/api/brand-kits",
        json={
            "name": "BadLogo",
            "brand_name": "Bad",
            "primary_color": "#0B3D2E",
            "accent_color": "#C45C26",
            "logo_asset_id": asset_id,
            "email_domains": [],
        },
        headers=AUTH,
    )
    assert r.status_code == 400 and r.json()["detail"]["code"] == "unknown_asset"

    r = env.put(
        f"/api/employees/{emp['id']}/brand-kit",
        json={"brand_kit_id": foreign_id},
        headers=AUTH,
    )
    assert r.status_code == 400 and r.json()["detail"]["code"] == "unknown_brand_kit"

    templates = env.get("/api/templates", headers=AUTH).json()
    r = env.patch(
        f"/api/templates/{templates[0]['id']}",
        json={"brand_kit_id": foreign_id},
        headers=AUTH,
    )
    assert r.status_code == 400 and r.json()["detail"]["code"] == "unknown_brand_kit"
    del kit


def test_fifty_kit_cap(env):
    for i in range(50):
        r = env.post(
            "/api/brand-kits",
            json={
                "name": f"Kit{i}",
                "brand_name": f"Brand {i}",
                "primary_color": "#0B3D2E",
                "accent_color": "#C45C26",
                "email_domains": [],
            },
            headers=AUTH,
        )
        assert r.status_code == 200, r.text
    r = env.post(
        "/api/brand-kits",
        json={
            "name": "Kit50",
            "brand_name": "Brand 50",
            "primary_color": "#0B3D2E",
            "accent_color": "#C45C26",
            "email_domains": [],
        },
        headers=AUTH,
    )
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "brand_kit_limit"


def test_case_insensitive_name_unique(env):
    _kit(env, name="Alpha", email_domains=[])
    r = env.post(
        "/api/brand-kits",
        json={
            "name": "alpha",
            "brand_name": "Other",
            "primary_color": "#0B3D2E",
            "accent_color": "#C45C26",
            "email_domains": [],
        },
        headers=AUTH,
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "name_in_use"


# ---- render-time defense ---------------------------------------------------------------


def test_render_time_fallback_for_corrupted_kit_fields(env):
    from app import models

    emp = _import_person(env, email="ada@safe.example")
    kit = _kit(
        env, name="Corruptible", brand_name="Safe Brand",
        primary_color="#ABCDEF", accent_color="#123456",
        email_domains=["safe.example"],
        font_stack="Arial, Helvetica, sans-serif",
    )
    org = env.get("/api/org", headers=AUTH).json()
    db = session()
    row = db.get(models.BrandKit, kit["id"])
    row.primary_color = "not-a-color"
    row.accent_color = "also-bad"
    row.font_stack = "url(https://evil.example/x)"
    row.email_domains = json.dumps(["safe.example", "*.bad.com", "ok.example"])
    db.commit()
    db.close()

    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    # Bad colors fall back to org colors; bad font falls back to safe default.
    assert org["primary_color"] in html
    assert "not-a-color" not in html
    assert "url(https://evil.example" not in html
    assert "#ABCDEF" not in html  # corrupted kit primary must not leak


def test_brand_name_is_html_escaped(env):
    from tests.image_fixtures import png

    tpl = env.get("/api/templates", headers=AUTH).json()[0]
    assert env.patch(f"/api/templates/{tpl['id']}", headers=AUTH, json={"editor_mode": "classic"}).status_code == 200
    emp = _import_person(env, email="x@escape.example")
    # brand_name is logo alt text — need a logo for it to appear in HTML.
    up = env.post(
        "/api/assets?set_as_logo=false",
        headers=AUTH,
        files={"file": ("logo.png", png(), "image/png")},
    )
    assert up.status_code == 200, up.text
    _kit(
        env,
        name="Esc",
        brand_name='<img src=x onerror=alert(1)>',
        primary_color="#010203",
        logo_asset_id=up.json()["id"],
        email_domains=["escape.example"],
    )
    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "<img src=x" not in html
    assert "&lt;img" in html or "&#" in html
    assert "#010203" in html


# ---- delete / in-use -----------------------------------------------------------------


def test_delete_rejects_while_referenced_then_succeeds(env):
    emp = _import_person(env)
    kit = _kit(env, name="InUse", email_domains=[])
    templates = env.get("/api/templates", headers=AUTH).json()
    tpl_id = templates[0]["id"]
    assert env.put(
        f"/api/employees/{emp['id']}/brand-kit",
        json={"brand_kit_id": kit["id"]},
        headers=AUTH,
    ).status_code == 200
    assert env.patch(
        f"/api/templates/{tpl_id}", json={"brand_kit_id": kit["id"]}, headers=AUTH
    ).status_code == 200

    r = env.delete(f"/api/brand-kits/{kit['id']}", headers=AUTH)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "brand_kit_in_use"
    assert detail["employees"] == 1
    assert detail["templates"] == 1

    assert env.put(
        f"/api/employees/{emp['id']}/brand-kit",
        json={"brand_kit_id": None},
        headers=AUTH,
    ).status_code == 200
    assert env.patch(
        f"/api/templates/{tpl_id}", json={"brand_kit_id": None}, headers=AUTH
    ).status_code == 200
    assert env.delete(f"/api/brand-kits/{kit['id']}", headers=AUTH).status_code == 204
    assert env.get(f"/api/brand-kits/{kit['id']}", headers=AUTH).status_code == 404


# ---- authz / CSRF / audit / console ----------------------------------------------------


def test_viewer_cannot_mutate_brand_kits(sso_client, idp):
    from tests.test_it_signin import add_user, sign_in, csrf

    add_user("viewer@contoso.example", "viewer")
    assert sign_in(
        sso_client, idp, preferred_username="viewer@contoso.example", oid="oid-v"
    ).status_code == 303
    h = csrf(sso_client)
    assert sso_client.get("/api/brand-kits").status_code == 200
    r = sso_client.post(
        "/api/brand-kits",
        json={
            "name": "Nope",
            "brand_name": "Nope",
            "primary_color": "#0B3D2E",
            "accent_color": "#C45C26",
            "email_domains": [],
        },
        headers=h,
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "read_only"


def test_csrf_enforced_on_brand_kit_session_writes(sso_client, idp):
    from tests.test_it_signin import sign_in

    assert sign_in(sso_client, idp).status_code == 303
    r = sso_client.post(
        "/api/brand-kits",
        json={
            "name": "CSRF",
            "brand_name": "CSRF",
            "primary_color": "#0B3D2E",
            "accent_color": "#C45C26",
            "email_domains": [],
        },
    )
    assert r.status_code in (403, 401)


def test_brand_kit_mutations_are_audited(env):
    kit = _kit(env, name="Audited", email_domains=["audit.example"])
    assert env.patch(
        f"/api/brand-kits/{kit['id']}",
        json={"brand_name": "Renamed Brand"},
        headers=AUTH,
    ).status_code == 200
    emp = _import_person(env)
    assert env.put(
        f"/api/employees/{emp['id']}/brand-kit",
        json={"brand_kit_id": kit["id"]},
        headers=AUTH,
    ).status_code == 200
    assert env.put(
        f"/api/employees/{emp['id']}/brand-kit",
        json={"brand_kit_id": None},
        headers=AUTH,
    ).status_code == 200
    assert env.delete(f"/api/brand-kits/{kit['id']}", headers=AUTH).status_code == 204

    events = env.get("/api/audit", headers=AUTH).json()
    actions = {e["action"] for e in events}
    assert "brand_kit_create" in actions
    assert "brand_kit_update" in actions
    assert "brand_kit_delete" in actions
    assert "employee_brand_kit" in actions
    update = next(e for e in events if e["action"] == "brand_kit_update")
    detail = json.loads(update["detail"])
    assert "before" in detail and "after" in detail


def test_console_has_brand_kits_section_without_innerhtml():
    html = (STATIC / "index.html").read_text()
    assert 'id="brandKitsTitle"' in html
    assert 'id="brandKitForm"' in html
    assert 'id="templateBrandKit"' in html
    js = (STATIC / "app.js").read_text()
    assert "innerHTML" not in "\n".join(
        line for line in js.splitlines() if not line.strip().startswith("//")
    )
    assert "/api/brand-kits" in js
    assert "brand-kit" in (STATIC / "styles.css").read_text()
    # Squared badges (no pill radius).
    assert re.search(r"\.badge\s*\{[^}]*border-radius:\s*4px", (STATIC / "styles.css").read_text())


def test_schema_extra_forbid_and_null_rules():
    with pytest.raises(ValidationError):
        BrandKitCreate.model_validate({
            "name": "X", "brand_name": "Y", "primary_color": "#0B3D2E",
            "accent_color": "#C45C26", "extra": True,
        })
    with pytest.raises(ValidationError):
        BrandKitUpdate.model_validate({"name": None})
    with pytest.raises(ValidationError):
        BrandKitUpdate.model_validate({"email_domains": None})
    # Nullable columns accept explicit null.
    BrandKitUpdate.model_validate({"font_stack": None, "logo_asset_id": None})


def test_null_font_and_logo_inherit_org(env):
    org = env.get("/api/org", headers=AUTH).json()
    assert env.patch(
        "/api/org",
        json={"font_stack": "Georgia, 'Times New Roman', serif", "website_url": "https://org.example"},
        headers=AUTH,
    ).status_code == 200
    emp = _import_person(env, email="ada@inherit.example")
    kit = _kit(
        env,
        name="Inherit",
        brand_name="Inherit Brand",
        primary_color="#ABCDEF",
        website_url="",  # empty = no website (does not inherit)
        font_stack=None,
        logo_asset_id=None,
        email_domains=["inherit.example"],
    )
    html = env.get(f"/api/employees/{emp['id']}/signature", headers=AUTH).json()["html"]
    assert "Georgia" in html
    assert "https://org.example" not in html  # empty kit website wins
    assert "#ABCDEF" in html
    del kit, org
