"""First-run wizard invariants after Phase 6 (setup code, loopback unlock, no passwords)."""

from pathlib import Path

import app.db as dbmod
from app import setup_wizard
from app.config import get_settings


def _mint_code() -> str:
    db = dbmod.SessionLocal()
    try:
        code = setup_wizard._mint_setup_code(db)
        db.commit()
        return code
    finally:
        db.close()


def _unlock(client, token=""):
    return client.post("/api/setup/unlock", json={"token": token})


def _mark_complete(url="http://testserver"):
    db = dbmod.SessionLocal()
    try:
        setup_wizard._set_meta(db, setup_wizard.META_STATUS, setup_wizard.STATUS_COMPLETE)
        setup_wizard._set_meta(db, setup_wizard.META_PUBLIC_URL, url)
        db.commit()
    finally:
        db.close()


def _cookie(response, name):
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(name + "="):
            return header
    return ""


def test_without_sso_existing_fail_closed_holds(client):
    assert client.get("/api/employees").status_code == 503
    assert client.get("/setup").status_code == 200


def test_fresh_wizard_blocks_console_and_asks_for_code(client):
    health = client.get("/api/health").json()
    assert health["setup_required"] is True
    assert client.get("/setup").status_code == 200
    assert client.get("/api/employees").status_code == 503
    status = client.get("/api/setup/status").json()
    assert status["setup_required"] is True
    assert "token" not in status
    blob = str(health) + str(status)
    assert "setup code" not in blob.lower()


def test_wrong_reused_and_query_codes_are_rejected(client):
    code = _mint_code()
    assert _unlock(client, "wrong-token-value-0123456789").status_code == 401
    assert client.post("/api/setup/unlock?token=" + code, json={"token": code}).status_code == 400
    assert _unlock(client, code).status_code == 200
    client.cookies.clear()
    reused = _unlock(client, code)
    assert reused.status_code == 401
    assert "isn't valid or has expired" in reused.json()["detail"]["message"]


def test_rate_limit_trips(client):
    for _ in range(10):
        assert _unlock(client, "wrong-token-value-0123456789").status_code == 401
    assert _unlock(client, "wrong-token-value-0123456789").status_code == 429


def test_wizard_unlock_does_not_open_console_or_write_admin_token(client):
    code = _mint_code()
    unlocked = _unlock(client, code)
    assert unlocked.status_code == 200
    assert client.get("/api/employees").status_code == 503
    import os

    secret = Path(os.environ["DATABASE_URL"].removeprefix("sqlite:///")).parent / "signops-secrets" / "admin.token"
    assert not secret.is_file()
    assert client.post("/api/setup/admin", json={"email": "it@example.org", "password": "correct-horse-battery"}).status_code == 410


def test_incomplete_wizard_cannot_import_or_export(client):
    code = _mint_code()
    assert _unlock(client, code).status_code == 200
    csv = b"email,first_name,last_name\na@example.org,A,One\n"
    assert client.post("/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}).status_code == 503
    assert client.get("/api/export/all").status_code == 503


def test_local_password_login_is_removed(client):
    _mark_complete()
    login = client.post("/api/local-login", json={"email": "it@example.org", "password": "correct-horse-battery"})
    assert login.status_code in {404, 503}
    assert client.get("/api/local-session").status_code in {401, 404, 503}


def test_mode_requires_setup_session(client):
    assert client.post("/api/setup/mode", json={"mode": "advanced"}).status_code == 401
    code = _mint_code()
    assert _unlock(client, code).status_code == 200
    assert client.post("/api/setup/mode", json={"mode": "advanced"}).status_code == 200
    assert client.post("/api/setup/url", json={"public_base_url": "http://testserver", "allowed_hosts": "*"}).status_code == 400


def test_saved_url_applies_only_when_env_is_unset(client, monkeypatch):
    _mark_complete("http://testserver")
    from app.setup_wizard import apply_setup_overlay

    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    apply_setup_overlay(settings)
    assert settings.public_base_url == "http://testserver"
    assert client.get("/api/health", headers={"Host": "testserver"}).status_code == 200

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://signatures.example.org")
    monkeypatch.setenv("ALLOWED_HOSTS", "signatures.example.org")
    get_settings.cache_clear()
    settings = get_settings()
    apply_setup_overlay(settings)
    assert settings.public_base_url == "https://signatures.example.org"
    assert settings.allowed_hosts == "signatures.example.org"
    assert client.get("/api/health", headers={"Host": "signatures.example.org"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


def test_https_public_url_sets_secure_cookies_without_a_proxy(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://signatures.example.org")
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    get_settings.cache_clear()
    code = _mint_code()
    unlocked = client.post("/api/setup/unlock", json={"token": code})
    assert unlocked.status_code == 200
    assert "secure" in _cookie(unlocked, "signops_setup").lower()


def test_forwarded_headers_block_loopback_unlock_and_are_ignored_for_cookies(client, monkeypatch):
    monkeypatch.setattr(setup_wizard, "_raw_peer", lambda request: "127.0.0.1")
    spoofed = {"Host": "localhost", "X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9"}
    blocked = client.post("/api/setup/unlock", json={"token": ""}, headers=spoofed)
    assert blocked.status_code == 401

    code = _mint_code()
    unlocked = client.post("/api/setup/unlock", json={"token": code}, headers=spoofed)
    assert unlocked.status_code == 200
    assert "secure" not in _cookie(unlocked, "signops_setup").lower()

    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "testclient")
    get_settings.cache_clear()
    setup_wizard.reset_runtime_state()
    code = _mint_code()
    https = client.post(
        "/api/setup/unlock",
        json={"token": code},
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9"},
    )
    assert https.status_code == 200
    assert "secure" in _cookie(https, "signops_setup").lower()


def test_loopback_unlock_succeeds_only_for_raw_loopback_peer(client, monkeypatch):
    denied = client.post("/api/setup/unlock", json={"token": ""}, headers={"Host": "localhost"})
    assert denied.status_code == 401

    monkeypatch.setattr(setup_wizard, "_raw_peer", lambda request: "127.0.0.1")
    allowed = client.post("/api/setup/unlock", json={"token": ""}, headers={"Host": "localhost"})
    assert allowed.status_code == 200

    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "127.0.0.1")
    get_settings.cache_clear()
    client.cookies.clear()
    proxied = client.post("/api/setup/unlock", json={"token": ""}, headers={"Host": "localhost"})
    assert proxied.status_code == 401


def test_export_env_line_counts_as_an_explicit_setting(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("export\tALLOWED_HOSTS=signatures.example.org\n", encoding="utf-8")
    from app.setup_wizard import _setting_explicit

    assert _setting_explicit("ALLOWED_HOSTS") is True
    (tmp_path / ".env").write_text("'PUBLIC_BASE_URL'=https://signatures.example.org\n", encoding="utf-8")
    assert _setting_explicit("PUBLIC_BASE_URL") is True


def test_local_session_cookie_is_not_accepted_as_an_it_sign_in(client, monkeypatch):
    from tests.session_fixtures import configure_sso

    configure_sso(monkeypatch)
    refused = client.get("/api/org", cookies={"signops_local": "leftover-local-session", "__Host-signops_session": "leftover-local-session"})
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "signin_required"


def test_env_sso_does_not_block_console_before_wizard_finish(env):
    assert env.get("/api/health").json()["setup_required"] is False
    assert env.get("/api/employees").status_code == 200
