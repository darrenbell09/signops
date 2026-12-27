"""Internal vs. external signature rules: org settings, migration, Outlook add-in payload."""

import json

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text

from app.db import Base, migrate
from app.schemas import (
    OrgUpdate,
    normalize_internal_domain,
    normalize_internal_domains,
)
from tests.rules_fixtures import AUTH


# ---- domain validation -----------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "acme.com",
        "mail.acme.com",
        "a.co",
        "xn--bcher-kva.example",  # already punycode
    ],
)
def test_normalize_internal_domain_accepts(raw):
    assert normalize_internal_domain(raw) == raw.lower()


def test_normalize_internal_domain_idn_to_punycode():
    # bücher.example → punycode
    assert normalize_internal_domain("bücher.example") == "xn--bcher-kva.example"
    assert normalize_internal_domain("Bücher.Example") == "xn--bcher-kva.example"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "nodot",
        "acme.com.",  # trailing dot
        "*.acme.com",  # wildcard
        "user@acme.com",
        "https://acme.com",
        "http://acme.com",
        "acme.com:443",
        "acme.com/path",
        "acme.com?x=1",
        "acme.com#frag",
        "127.0.0.1",
        "::1",
        "[::1]",
        "acme .com",  # internal whitespace
        "acme\u200b.com",  # zero-width space (Cf)
        "-" + "a" * 62 + ".com",  # label starts with hyphen after trim? use bad label
        "acme..com",
        ".acme.com",
        "a" * 254,  # too long, and may lack a valid label shape
        None,
        123,
        {"d": "acme.com"},
    ],
)
def test_normalize_internal_domain_rejects(raw):
    with pytest.raises((ValueError, TypeError, AttributeError)):
        if raw is None or isinstance(raw, (int, dict)):
            normalize_internal_domain(raw)  # type: ignore[arg-type]
        else:
            normalize_internal_domain(raw)


def test_evil_acme_is_not_acme():
    """Exact match only: suffix/spoof domains normalize independently and never collide."""
    assert normalize_internal_domain("evil-acme.com") == "evil-acme.com"
    assert normalize_internal_domain("acme.com") == "acme.com"
    assert normalize_internal_domain("acme.com.evil.net") == "acme.com.evil.net"
    domains = normalize_internal_domains(["acme.com"])
    assert "evil-acme.com" not in domains
    assert "acme.com.evil.net" not in domains


def test_normalize_internal_domains_dedupes_and_caps():
    assert normalize_internal_domains(["Acme.COM", "acme.com", "other.example"]) == [
        "acme.com",
        "other.example",
    ]
    with pytest.raises(ValueError, match="at most 50"):
        normalize_internal_domains([f"d{i}.example" for i in range(51)])


def test_org_update_rejects_null_and_bad_mode():
    with pytest.raises(ValidationError):
        OrgUpdate.model_validate({"internal_domains": None})
    with pytest.raises(ValidationError):
        OrgUpdate.model_validate({"internal_signature_mode": None})
    with pytest.raises(ValidationError):
        OrgUpdate.model_validate({"internal_signature_mode": "full"})
    with pytest.raises(ValidationError):
        OrgUpdate.model_validate({"internal_domains": ["evil@acme.com"]})


# ---- API + migration -----------------------------------------------------------------


def test_org_defaults_and_patch_roundtrip(env):
    org = env.get("/api/org", headers=AUTH).json()
    assert org["internal_domains"] == []
    assert org["internal_signature_mode"] == "same"

    r = env.patch(
        "/api/org",
        json={
            "internal_signature_mode": "compact",
            "internal_domains": ["Acme.COM", "bücher.example", "acme.com"],
        },
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["internal_signature_mode"] == "compact"
    assert body["internal_domains"] == ["acme.com", "xn--bcher-kva.example"]

    # Explicit null → 422; omit leaves unchanged.
    assert env.patch("/api/org", json={"internal_domains": None}, headers=AUTH).status_code == 422
    assert env.patch("/api/org", json={"internal_signature_mode": None}, headers=AUTH).status_code == 422
    after = env.get("/api/org", headers=AUTH).json()
    assert after["internal_domains"] == ["acme.com", "xn--bcher-kva.example"]
    assert after["internal_signature_mode"] == "compact"

    # Audit records field names only (never domain values).
    events = env.get("/api/audit", headers=AUTH).json()
    org_updates = [e for e in events if e.get("action") == "org_update"]
    assert org_updates
    assert any(
        "internal_domains" in (e.get("detail") or "")
        or "internal_signature_mode" in (e.get("detail") or "")
        for e in org_updates
    )
    assert all("acme.com" not in (e.get("detail") or "") for e in org_updates)


def test_org_rejects_invalid_domains_with_422(env):
    for bad in (
        ["*.acme.com"],
        ["user@acme.com"],
        ["https://acme.com"],
        ["127.0.0.1"],
        ["nodot"],
        ["acme.com."],
    ):
        r = env.patch("/api/org", json={"internal_domains": bad}, headers=AUTH)
        assert r.status_code == 422, bad


def test_migrate_adds_internal_columns_to_existing_orgs_table(tmp_path):
    path = tmp_path / "legacy-org.db"
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    with eng.begin() as conn:
        conn.execute(text(
            "CREATE TABLE organizations ("
            "id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL, "
            "primary_color VARCHAR(20), accent_color VARCHAR(20), font_stack VARCHAR(200), "
            "website_url VARCHAR(500), logo_asset_id INTEGER, legal_marker VARCHAR(28), "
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
    cols = {c["name"]: c for c in inspect(eng).get_columns("organizations")}
    assert "internal_domains" in cols
    assert "internal_signature_mode" in cols
    with eng.connect() as conn:
        row = conn.execute(
            text("SELECT internal_domains, internal_signature_mode FROM organizations WHERE id = 1")
        ).one()
    assert row[0] == "[]"
    assert row[1] == "same"


# ---- Outlook add-in signature payload + ETag -----------------------------------------


@pytest.fixture()
def addin_internal(env, monkeypatch):
    """Reuse the Outlook add-in test harness with one linked employee."""
    import httpx

    from app import outlook_addin, sso
    from tests.test_it_signin import make_jwt
    from tests.test_outlook_addin import FakeJwks, add_employee, bearer, claims, configure

    fake = FakeJwks()
    monkeypatch.setattr(
        sso, "http_client_factory", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle))
    )
    sso.jwks_cache.clear()
    outlook_addin.signature_cache.clear()
    configure(monkeypatch)
    add_employee()
    headers = bearer(make_jwt(claims()))
    yield env, headers, outlook_addin
    sso.jwks_cache.clear()
    outlook_addin.signature_cache.clear()


def test_signature_default_byte_identical_without_internal_fields(addin_internal):
    env, headers, _outlook = addin_internal
    r = env.get("/api/addin/outlook/signature", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == {"email", "addresses", "html"}
    assert body["html"]
    assert "internal_mode" not in body
    assert "internal_domains" not in body
    assert "internal_html" not in body


def test_signature_omits_fields_when_domains_empty_even_if_compact(addin_internal):
    env, headers, outlook_addin = addin_internal
    assert env.patch(
        "/api/org",
        json={"internal_signature_mode": "compact", "internal_domains": []},
        headers=AUTH,
    ).status_code == 200
    outlook_addin.signature_cache.clear()
    r = env.get("/api/addin/outlook/signature", headers=headers)
    assert set(r.json().keys()) == {"email", "addresses", "html"}


def test_signature_includes_internal_payload_and_etag_changes(addin_internal):
    env, headers, outlook_addin = addin_internal
    outlook_addin.signature_cache.clear()
    before = env.get("/api/addin/outlook/signature", headers=headers)
    assert before.status_code == 200
    etag_before = before.headers["etag"]
    assert set(before.json().keys()) == {"email", "addresses", "html"}

    assert env.patch(
        "/api/org",
        json={"internal_signature_mode": "compact", "internal_domains": ["contoso.example"]},
        headers=AUTH,
    ).status_code == 200
    outlook_addin.signature_cache.clear()
    after = env.get("/api/addin/outlook/signature", headers=headers)
    assert after.status_code == 200, after.text
    body = after.json()
    assert body["internal_mode"] == "compact"
    assert body["internal_domains"] == ["contoso.example"]
    assert isinstance(body["internal_html"], str) and body["internal_html"]
    assert body["html"]  # external html never empty
    assert after.headers["etag"] != etag_before

    assert env.get(
        "/api/addin/outlook/signature",
        headers={**headers, "If-None-Match": after.headers["etag"]},
    ).status_code == 304
    refreshed = env.get(
        "/api/addin/outlook/signature",
        headers={**headers, "If-None-Match": etag_before},
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["internal_mode"] == "compact"

    outlook_addin.signature_cache.clear()
    assert env.patch(
        "/api/org",
        json={"internal_signature_mode": "none"},
        headers=AUTH,
    ).status_code == 200
    none_body = env.get("/api/addin/outlook/signature", headers=headers).json()
    assert none_body["internal_mode"] == "none"
    assert none_body["internal_html"] == ""
    assert none_body["html"]


def test_manifest_version_and_recipients_changed_event(addin_internal):
    import xml.etree.ElementTree as ET

    env, _, _ = addin_internal
    res = env.get("/addin/outlook/manifest.xml", headers=AUTH)
    assert res.status_code == 200
    root = ET.fromstring(res.content)
    ns = {
        "o": "http://schemas.microsoft.com/office/appforoffice/1.1",
        "v": "http://schemas.microsoft.com/office/mailappversionoverrides/1.1",
        "bt": "http://schemas.microsoft.com/office/officeappbasictypes/1.0",
    }
    assert root.find("o:Version", ns).text == "1.0.3.0"
    (sets,) = root.iter("{%s}Sets" % ns["bt"])
    assert sets.get("DefaultMinVersion") == "1.5"
    events = [e.attrib for e in root.iter("{%s}LaunchEvent" % ns["v"])]
    expected = [
        {"Type": "OnNewMessageCompose", "FunctionName": "onNewMessageComposeHandler"},
        {"Type": "OnMessageFromChanged", "FunctionName": "onMessageFromChangedHandler"},
        {"Type": "OnMessageRecipientsChanged", "FunctionName": "onMessageRecipientsChangedHandler"},
    ]
    assert events == expected * 2  # desktop + mobile


def test_console_org_form_has_internal_rules_controls(env):
    html = env.get("/", headers=AUTH).text
    assert 'id="orgForm"' in html
    assert "Internal vs. external rules (Outlook add-in)" in html
    assert 'name="internal_signature_mode"' in html
    assert 'name="internal_domains"' in html
    assert "exact domains" in html.lower() or "exact domain" in html.lower()
    # Allow the backend's 50 × 253 domain budget (do not artificially cap at 4000).
    assert 'maxlength="13000"' in html
