"""Pre-launch Devin / Controls follow-ups: legal/photo sanitization, hex colors, HSTS, nbf."""

from __future__ import annotations

import pytest

from app.schemas import HEX_COLOR_ERROR, LegalCreate, OrgCreate, OrgUpdate
from app.security_headers import HSTS, header_pairs, want_hsts
from tests.rules_fixtures import AUTH


def test_legal_create_sanitizes_scripts_and_handlers():
    notice = LegalCreate(
        body_html='Safe <script>alert(1)</script><b onclick="x()">bit</b>'
        '<a href="javascript:evil()">x</a>'
    )
    assert "<script" not in notice.body_html.lower()
    assert "onclick" not in notice.body_html.lower()
    assert "javascript:" not in notice.body_html.lower()
    assert "bit" in notice.body_html


def test_legal_create_rejects_empty_after_sanitize():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="allowed content"):
        LegalCreate(body_html="<script>only</script>")


def test_hex_colors_validated_on_org_schemas():
    from pydantic import ValidationError

    OrgCreate(name="Acme", primary_color="#AbCdEf", accent_color="#000000")
    with pytest.raises(ValidationError, match="hex color"):
        OrgCreate(name="Acme", primary_color="red")
    with pytest.raises(ValidationError, match="hex color"):
        OrgUpdate(accent_color="#fff")
    assert HEX_COLOR_ERROR


def test_copy_html_and_export_strip_hostile_legal_and_photo(env):
    # Seed a person, then poison stored legal HTML and photo_url (predating validation).
    csv = (
        "email,first_name,last_name,job_title,department,phone,mobile,linkedin_url,x_url,photo_url\n"
        "alex@acme.example,Alex,Rivera,Eng,IT,,,,,https://cdn.acme.example/a.png\n"
    )
    r = env.post(
        "/api/employees/import",
        files={"file": ("people.csv", csv.encode(), "text/csv")},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text

    legal = env.post(
        "/api/legal",
        json={"body_html": "Confidential for external recipients."},
        headers=AUTH,
    )
    assert legal.status_code == 200

    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    try:
        emp = db.query(models.Employee).one()
        emp.photo_url = "javascript:alert(1)"
        notice = db.query(models.LegalNotice).filter(models.LegalNotice.is_active.is_(True)).one()
        notice.body_html = (
            'Leak <script>steal()</script><a href="javascript:x()" onclick="y()">x</a>'
            '<a href="http://insecure.example">h</a>'
        )
        tpl = db.query(models.SignatureTemplate).filter(
            models.SignatureTemplate.is_default.is_(True)
        ).one()
        tpl.show_photo = True
        db.commit()
        emp_id = emp.id
    finally:
        db.close()

    sig = env.get(f"/api/employees/{emp_id}/signature", headers=AUTH)
    assert sig.status_code == 200, sig.text
    html = sig.json()["html"]
    assert "<script" not in html.lower()
    assert "onclick" not in html.lower()
    assert "javascript:" not in html.lower()
    assert "http://insecure.example" not in html

    exported = env.get("/api/export/all", headers=AUTH).json()
    assert exported["count"] == 1
    out = exported["signatures"][0]["html"]
    assert "<script" not in out.lower() and "javascript:" not in out.lower()
    assert "http://insecure.example" not in out


def test_photo_url_rejected_on_employee_update_and_csv(env):
    csv_ok = (
        "email,first_name,last_name,job_title,department,phone,mobile,linkedin_url,x_url,photo_url\n"
        "alex@acme.example,Alex,Rivera,Eng,IT,,,,,\n"
    )
    assert env.post(
        "/api/employees/import",
        files={"file": ("people.csv", csv_ok.encode(), "text/csv")},
        headers=AUTH,
    ).status_code == 200
    emp_id = env.get("/api/employees", headers=AUTH).json()[0]["id"]

    bad = env.patch(
        f"/api/employees/{emp_id}",
        json={"photo_url": "http://cdn.example/a.png"},
        headers=AUTH,
    )
    assert bad.status_code == 422

    csv_bad = (
        "email,first_name,last_name,job_title,department,phone,mobile,linkedin_url,x_url,photo_url\n"
        "blake@acme.example,Blake,Lee,Eng,IT,,,,,javascript:alert(1)\n"
    )
    refused = env.post(
        "/api/employees/import",
        files={"file": ("people.csv", csv_bad.encode(), "text/csv")},
        headers=AUTH,
    )
    assert refused.status_code == 400
    assert "photo" in refused.json()["detail"].lower()


def test_csv_import_over_5mb_is_413(env):
    from app.upload_limit import MAX_CSV_UPLOAD_BYTES

    huge = b"email,first_name\n" + (b"a@b.c,x\n" * 900_000)
    assert len(huge) > MAX_CSV_UPLOAD_BYTES
    r = env.post(
        "/api/employees/import",
        files={"file": ("big.csv", huge, "text/csv")},
        headers=AUTH,
    )
    assert r.status_code == 413
    assert "CSV" in r.json()["detail"]


def test_want_hsts_and_header_pairs():
    assert want_hsts(scheme="https") is True
    assert want_hsts(scheme="http", public_base_url="https://signops.example") is True
    assert want_hsts(scheme="http", public_base_url="http://127.0.0.1:8742") is False
    pairs = dict(header_pairs("/api/health", https=True))
    assert pairs["Strict-Transport-Security"] == HSTS
    assert "Strict-Transport-Security" not in dict(header_pairs("/api/health", https=False))


def test_render_photo_url_uses_https_only():
    from app.render import RenderContext, render_signature

    ctx = RenderContext(
        org_name="Acme", primary_color="#0B3D2E", accent_color="#C45C26",
        font_stack="Arial", website_url="", logo_url="", show_logo=False, show_photo=True,
        cta_label="", cta_url="", social_linkedin=False, social_x=False, social_website=False,
        first_name="A", last_name="B", job_title="", department="", email="a@acme.example",
        phone="", mobile="", linkedin_url="", x_url="",
        photo_url="javascript:alert(1)", legal_html="", legal_marker="",
    )
    html = render_signature(ctx)
    assert "javascript:" not in html
    assert "<img" not in html  # hostile photo dropped entirely


def test_migrate_postgres_path_takes_advisory_lock(monkeypatch):
    """Postgres migrate() must take pg_advisory_xact_lock before writing app_meta."""
    from types import SimpleNamespace

    from app import db as dbmod

    statements = []

    class FakeConn:
        dialect = SimpleNamespace(name="postgresql")

        def execute(self, statement, params=None):
            statements.append(str(statement))
            return SimpleNamespace(first=lambda: None)

        def begin(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeEngine:
        def connect(self):
            return FakeConn()

    monkeypatch.setattr(dbmod, "_run_migrate_body", lambda conn: None)
    dbmod.migrate(FakeEngine())
    assert any("pg_advisory_xact_lock" in s for s in statements)
