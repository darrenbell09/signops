"""Guided Microsoft 365 and Google connect invariants."""

import json
from pathlib import Path

from app.connect_guide import cert_paths
from app.setup_wizard import reset_runtime_state
from tests.session_fixtures import enable_admin_session

AUTH = {}

def _unlock_setup(client):
    import app.db as dbmod
    from app import setup_wizard

    db = dbmod.SessionLocal()
    code = setup_wizard._mint_setup_code(db)
    db.commit()
    db.close()
    return client.post("/api/setup/unlock", json={"token": code})



def _token(client, monkeypatch):
    enable_admin_session(client, monkeypatch)


def _wizard(monkeypatch):
    from app.config import get_settings

    # Fresh install / recovery: no SSO yet; setup uses generated codes / loopback.
    for key in (
        "SSO_PROVIDERS",
        "SSO_GOOGLE_CLIENT_ID",
        "SSO_GOOGLE_CLIENT_SECRET",
        "SSO_GOOGLE_HOSTED_DOMAINS",
        "SSO_ADMIN_EMAILS",
        "SSO_ENTRA_TENANT_ID",
        "SSO_ENTRA_CLIENT_ID",
        "SSO_ENTRA_CLIENT_SECRET",
    ):
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    reset_runtime_state()


def test_m365_prepare_generates_cert_and_safe_script(client, monkeypatch):
    _token(client, monkeypatch)
    res = client.post("/api/connect/m365/prepare", headers=AUTH)
    assert res.status_code == 200
    body = res.json()
    script = body["script"]
    assert body["permissions"] == ["User.Read.All", "GroupMember.Read.All"]
    assert "User.Read.All" in script and "GroupMember.Read.All" in script
    assert "usedevicecode" not in script.lower()
    assert "openssl" not in script.lower()
    assert "Connect-MgGraph" in script
    assert "Install-Module Microsoft.Graph -Scope CurrentUser" in script
    assert "Azure Cloud Shell" in script
    assert "ACC_CLOUD" in script
    assert "TokenCredentialType" in script
    assert "InteractiveBrowser" in script
    assert "Linux cannot be used" in script
    assert "WSL_DISTRO_NAME" in script
    assert "OSPlatform]::Windows" in script
    assert "$env:OS -eq 'Windows_NT'" not in script
    assert "-KeyCredentials @(@{" in script
    assert "-KeyCredentials @({" not in script
    assert "Mail." not in script
    assert "Directory.ReadWrite" not in script
    assert "PRIVATE KEY" not in script
    assert "BEGIN CERTIFICATE" in body["certificate_public_pem"]
    assert "PRIVATE KEY" not in body["certificate_public_pem"]
    assert "cert_path" not in body
    pem, cer = cert_paths()
    assert pem.is_file() and cer.is_file()
    assert oct(pem.stat().st_mode & 0o777) == "0o600"
    assert "PRIVATE KEY" in pem.read_text()
    dumped = str(body)
    assert "PRIVATE KEY" not in dumped
    again = client.post("/api/connect/m365/prepare", headers=AUTH)
    assert again.status_code == 200
    assert again.json()["certificate_public_pem"] == body["certificate_public_pem"]
    refused = client.post("/api/connect/m365/rotate", headers=AUTH, json={"confirm": False})
    assert refused.status_code == 400
    assert client.post("/api/connect/m365/prepare", headers=AUTH).json()["certificate_public_pem"] == body["certificate_public_pem"]
    rotated = client.post("/api/connect/m365/rotate", headers=AUTH, json={"confirm": True})
    assert rotated.status_code == 200
    assert rotated.json()["certificate_public_pem"] != body["certificate_public_pem"]


def test_prepare_rebuilds_missing_public_cert_without_replacing_the_key(client, monkeypatch):
    _token(client, monkeypatch)
    first = client.post("/api/connect/m365/prepare", headers=AUTH)
    assert first.status_code == 200
    pem, cer = cert_paths()
    private_before = pem.read_bytes()
    cer.unlink()
    again = client.post("/api/connect/m365/prepare", headers=AUTH)
    assert again.status_code == 200
    assert pem.read_bytes() == private_before
    assert cer.is_file()
    assert again.json()["certificate_public_pem"] == first.json()["certificate_public_pem"]


def test_m365_validate_fails_closed_without_consent(client, monkeypatch):
    _token(client, monkeypatch)
    client.post("/api/connect/m365/prepare", headers=AUTH)
    client.post("/api/connect/m365/save", headers=AUTH, json={
        "tenant_id": "11111111-1111-1111-1111-111111111111",
        "client_id": "22222222-2222-2222-2222-222222222222",
    })

    def boom(self):
        raise RuntimeError("consent")

    monkeypatch.setattr("app.connect_guide.Microsoft365DirectoryProvider.fetch", boom)
    res = client.post("/api/connect/m365/validate", headers=AUTH)
    assert res.status_code == 403
    assert "Global Administrator" in res.json()["detail"]["message"]
    assert "consent" not in res.json()["detail"]["message"].lower() or "approved" in res.json()["detail"]["message"]


def test_google_easy_command_has_no_key_file(client, monkeypatch):
    _token(client, monkeypatch)
    res = client.get("/api/connect/google/command", headers=AUTH, params={
        "project_id": "signops-demo",
        "runtime_principal": "serviceAccount:signops-runtime@signops-demo.iam.gserviceaccount.com",
    })
    assert res.status_code == 200
    body = res.json()
    assert body["key_file"] is False
    assert "google-setup.sh" in body["command"]
    assert "gmail.settings.basic" in body["dwd_scope"]
    assert "key file" not in body["command"].lower()
    assert "signops-demo" in body["command"]
    prompted = client.get("/api/connect/google/command", headers=AUTH)
    assert prompted.status_code == 200
    assert "YOUR-SIGNOPS-PROJECT" not in prompted.json()["command"]
    assert "read -r -p" in prompted.json()["command"]


def test_google_save_rejects_my_customer_and_key_file_mode(client, monkeypatch):
    _token(client, monkeypatch)
    bad = client.post("/api/connect/google/save", headers=AUTH, json={
        "service_account_email": "signops-sync@signops-demo.iam.gserviceaccount.com",
        "customer_id": "my_customer",
    })
    assert bad.status_code == 400
    assert "Customer ID" in bad.json()["detail"]["message"]
    ok = client.post("/api/connect/google/save", headers=AUTH, json={
        "service_account_email": "signops-sync@signops-demo.iam.gserviceaccount.com",
        "customer_id": "C0xxxxxxx",
    })
    assert ok.status_code == 200
    assert ok.json()["auth_mode"] == "keyless"


def test_google_save_requires_service_account_and_customer_patterns(client, monkeypatch):
    """L2: reject non-.iam.gserviceaccount.com emails and short/invalid customer IDs before AppMeta write."""
    _token(client, monkeypatch)
    bad_email = client.post("/api/connect/google/save", headers=AUTH, json={
        "service_account_email": "admin@example.com",
        "customer_id": "C01abc23d",
    })
    assert bad_email.status_code == 400
    assert bad_email.json()["detail"]["code"] == "bad_service_account"
    bad_customer = client.post("/api/connect/google/save", headers=AUTH, json={
        "service_account_email": "signops-sync@signops-demo.iam.gserviceaccount.com",
        "customer_id": "C0123",
    })
    assert bad_customer.status_code == 400
    assert bad_customer.json()["detail"]["code"] == "bad_customer"
    ok = client.post("/api/connect/google/save", headers=AUTH, json={
        "service_account_email": "signops-sync@signops-demo.iam.gserviceaccount.com",
        "customer_id": "C01abc23d",
    })
    assert ok.status_code == 200


def test_m365_save_fails_closed_on_ephemeral_certificate_storage(client, monkeypatch, tmp_path):
    """L3: save matches prepare/rotate — refuse when certificate storage cannot survive."""
    _token(client, monkeypatch)
    prepared = client.post("/api/connect/m365/prepare", headers=AUTH)
    assert prepared.status_code == 200
    monkeypatch.setenv("SIGNOPS_EPHEMERAL_FS", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'ephemeral-save.db'}")
    from app.config import get_settings

    get_settings.cache_clear()
    refused = client.post("/api/connect/m365/save", headers=AUTH, json={
        "tenant_id": "11111111-1111-1111-1111-111111111111",
        "client_id": "22222222-2222-2222-2222-222222222222",
    })
    assert refused.status_code == 503
    assert refused.json()["detail"]["code"] == "ephemeral_storage"


def test_wizard_connect_mutators_require_same_origin(client, monkeypatch):
    """L1: setup cookie alone is not enough for non-GET /api/connect/*."""
    _wizard(monkeypatch)
    assert _unlock_setup(client).status_code == 200
    assert client.get("/api/connect/status").status_code == 200
    cross = client.post(
        "/api/connect/m365/prepare",
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert cross.status_code == 403
    assert cross.json()["detail"]["code"] == "cross_site"
    bad_origin = client.post(
        "/api/connect/m365/prepare",
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["detail"]["code"] == "csrf"
    ok = client.post(
        "/api/connect/m365/prepare",
        headers={"Origin": "http://testserver"},
    )
    assert ok.status_code == 200
    assert "PRIVATE KEY" not in ok.text


def test_connect_status_includes_exchange_block(client, monkeypatch):
    _token(client, monkeypatch)
    body = client.get("/api/connect/status", headers=AUTH).json()
    assert "exchange" in body
    ex = body["exchange"]
    assert ex["state"] == "off"
    assert ex["grant_script_path"] == "scripts/grant-m365-exchange-read.ps1"
    assert "BEGIN PRIVATE KEY" not in json.dumps(body)


def test_connect_requires_admin(client):
    assert client.post("/api/connect/m365/prepare").status_code in {401, 503}


def test_connect_refuses_leftover_bearer_when_session_present(client, monkeypatch):
    _token(client, monkeypatch)
    refused = client.post(
        "/api/connect/m365/prepare",
        headers={"Authorization": "Bearer leftover-admin-token-0123456789abcdef"},
    )
    assert refused.status_code == 401


def test_wizard_connect_requires_setup_session(client, monkeypatch):
    _wizard(monkeypatch)
    assert client.post("/api/connect/m365/prepare").status_code == 401
    assert _unlock_setup(client).status_code == 200
    res = client.post("/api/connect/m365/prepare")
    assert res.status_code == 200
    assert "PRIVATE KEY" not in res.text


def _configure_and_verify_signin(client, monkeypatch):
    import app.db as dbmod
    from app import setup_wizard
    from app.config import get_settings

    signin = client.post("/api/setup/signin", json={
        "provider": "google",
        "google_client_id": "1234567890-abc.apps.googleusercontent.com",
        "google_client_secret": "google-test-secret",
        "google_hosted_domains": "example.org",
        "admin_emails": "it.admin@example.org",
        "entra_tenant_id": "",
        "entra_client_id": "",
        "entra_client_secret": "",
    })
    assert signin.status_code == 200, signin.text
    # Ensure process settings see the overlay immediately (same values the wizard wrote).
    for key, value in {
        "PUBLIC_BASE_URL": "https://testserver",
        "ALLOWED_HOSTS": "testserver",
        "SSO_PROVIDERS": "google",
        "SSO_GOOGLE_CLIENT_ID": "1234567890-abc.apps.googleusercontent.com",
        "SSO_GOOGLE_CLIENT_SECRET": "google-test-secret",
        "SSO_GOOGLE_HOSTED_DOMAINS": "example.org",
        "SSO_ADMIN_EMAILS": "it.admin@example.org",
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    db = dbmod.SessionLocal()
    setup_wizard.mark_signin_verified(db, "it.admin@example.org", "google")
    db.commit()
    db.close()


def test_finish_keeps_saved_directory_settings(client, monkeypatch):
    _wizard(monkeypatch)
    assert _unlock_setup(client).status_code == 200
    assert client.post(
        "/api/setup/url",
        json={"public_base_url": "https://testserver", "allowed_hosts": "testserver"},
    ).status_code == 200
    assert client.post("/api/connect/m365/prepare").status_code == 200
    assert client.post("/api/connect/m365/save", json={
        "tenant_id": "11111111-1111-1111-1111-111111111111",
        "client_id": "22222222-2222-2222-2222-222222222222",
    }).status_code == 200
    _configure_and_verify_signin(client, monkeypatch)
    finish = client.post("/api/setup/finish", json={})
    assert finish.status_code == 200, finish.text
    from app.config import get_settings

    settings = get_settings()
    assert settings.m365_tenant_id == "11111111-1111-1111-1111-111111111111"
    assert settings.m365_client_id == "22222222-2222-2222-2222-222222222222"


def test_explicit_directory_env_overrides_saved_connect_settings(client, monkeypatch):
    _wizard(monkeypatch)
    assert _unlock_setup(client).status_code == 200
    assert client.post(
        "/api/setup/url",
        json={"public_base_url": "https://testserver", "allowed_hosts": "testserver"},
    ).status_code == 200
    assert client.post("/api/connect/m365/prepare").status_code == 200
    assert client.post("/api/connect/m365/save", json={
        "tenant_id": "11111111-1111-1111-1111-111111111111",
        "client_id": "22222222-2222-2222-2222-222222222222",
    }).status_code == 200
    _configure_and_verify_signin(client, monkeypatch)
    finish = client.post("/api/setup/finish", json={})
    assert finish.status_code == 200, finish.text
    monkeypatch.setenv("M365_TENANT_ID", "33333333-3333-3333-3333-333333333333")
    from app.config import get_settings
    from app.connect_guide import apply_connect_overlay

    get_settings.cache_clear()
    settings = get_settings()
    apply_connect_overlay(settings)
    assert settings.m365_tenant_id == "33333333-3333-3333-3333-333333333333"
