"""First-run wizard invariants from the easy-setup security review."""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import app.db as dbmod

SETUP = "setup-token-for-tests-0123456789abcdef"


def _enable(monkeypatch, token=SETUP):
    monkeypatch.setenv("SIGNOPS_SETUP_TOKEN", token)
    from app.config import get_settings
    from app.setup_wizard import reset_runtime_state

    get_settings.cache_clear()
    reset_runtime_state()


def _unlock(client, token=SETUP):
    return client.post("/api/setup/unlock", json={"token": token})


def _finish_easy(client):
    assert _unlock(client).status_code == 200
    assert client.post("/api/setup/admin", json={"email": "it@example.org", "password": "correct-horse-battery"}).status_code == 200
    assert client.post("/api/setup/url", json={"public_base_url": "http://testserver"}).status_code == 200
    return client.post("/api/setup/finish", json={})


def test_without_setup_token_existing_fail_closed_holds(client):
    assert client.get("/api/employees").status_code == 503
    assert client.get("/setup").status_code == 404


def test_fresh_wizard_blocks_console_and_asks_for_token(client, monkeypatch):
    _enable(monkeypatch)
    health = client.get("/api/health").json()
    assert health["setup_required"] is True
    assert SETUP not in str(health)
    assert client.get("/setup").status_code == 200
    assert client.get("/api/employees").status_code == 503
    assert client.get("/api/setup/status").json()["setup_required"] is True


def test_wrong_short_and_query_tokens_are_rejected(client, monkeypatch):
    _enable(monkeypatch)
    assert _unlock(client, "wrong-token-value-0123456789").status_code == 401
    assert client.post("/api/setup/unlock?token=" + SETUP, json={"token": SETUP}).status_code == 400
    monkeypatch.setenv("SIGNOPS_SETUP_TOKEN", "too-short")
    from app.config import get_settings

    get_settings.cache_clear()
    assert client.get("/api/employees").status_code == 503
    assert client.post("/api/setup/unlock", json={"token": "too-short"}).status_code == 503


def test_rate_limit_trips(client, monkeypatch):
    _enable(monkeypatch)
    for _ in range(10):
        assert _unlock(client, "wrong-token-value-0123456789").status_code == 401
    assert _unlock(client, "wrong-token-value-0123456789").status_code == 429


def test_wizard_steps_lockdown_and_secret_hygiene(client, monkeypatch, tmp_path):
    _enable(monkeypatch)
    assert client.post("/api/setup/admin", json={"email": "it@example.org", "password": "correct-horse-battery"}).status_code == 401
    done = _finish_easy(client)
    assert done.status_code == 200
    body = done.json()
    token = body["admin_token"]
    assert len(token) >= 24
    assert body["prompt_sso"] is True
    assert client.get("/setup").status_code == 404
    assert client.get("/api/setup/status").status_code == 404
    assert client.post("/api/setup/unlock", json={"token": SETUP}).status_code == 404
    health = client.get("/api/health").json()
    assert health["setup_required"] is False
    assert token not in str(health)
    assert SETUP not in str(health)
    assert client.get("/api/employees").status_code == 401
    assert client.get("/api/employees", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    secret = Path(os.environ["DATABASE_URL"].removeprefix("sqlite:///")).parent / "signops-secrets" / "admin.token"
    assert secret.is_file()
    assert oct(secret.stat().st_mode & 0o777) == "0o600"


def test_incomplete_wizard_cannot_import_or_export(client, monkeypatch):
    _enable(monkeypatch)
    assert _unlock(client).status_code == 200
    csv = b"email,first_name,last_name\na@x.com,A,One\n"
    assert client.post("/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}).status_code == 503
    assert client.get("/api/export/all").status_code == 503


def test_local_admin_can_sign_in_after_finish(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    bad = client.post("/api/local-login", json={"email": "it@example.org", "password": "wrong-password"})
    assert bad.status_code == 401
    ok = client.post("/api/local-login", json={"email": "it@example.org", "password": "correct-horse-battery"})
    assert ok.status_code == 200
    csrf = ok.json()["csrf_token"]
    assert client.get("/api/org").status_code == 200
    assert client.patch("/api/org", json={"name": "Example"}, headers={"X-CSRF-Token": csrf}).status_code == 200


def test_local_login_is_rate_limited(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    for _ in range(10):
        assert client.post("/api/local-login", json={"email": "it@example.org", "password": "wrong-password"}).status_code == 401
    assert client.post("/api/local-login", json={"email": "it@example.org", "password": "wrong-password"}).status_code == 429
    assert client.post("/api/local-login", json={"email": "it@example.org", "password": "correct-horse-battery"}).status_code == 429


def test_local_login_refused_when_sso_is_on(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    monkeypatch.setenv("SSO_PROVIDERS", "entra")
    monkeypatch.setenv("SSO_ENTRA_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("SSO_ENTRA_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    from app.config import get_settings

    get_settings.cache_clear()
    refused = client.post("/api/local-login", json={"email": "it@example.org", "password": "correct-horse-battery"})
    assert refused.status_code in {401, 503}


def test_advanced_cannot_skip_token_or_disable_backups(client, monkeypatch):
    _enable(monkeypatch)
    assert client.post("/api/setup/mode", json={"mode": "advanced"}).status_code == 401
    assert _unlock(client).status_code == 200
    assert client.post("/api/setup/mode", json={"mode": "advanced"}).status_code == 200
    refused = client.post("/api/setup/advanced", json={"backup_retention_days": 0})
    assert refused.status_code == 422
    assert client.post("/api/setup/advanced", json={"allowed_hosts": "*"}).status_code == 400


def test_short_password_rejected(client, monkeypatch):
    _enable(monkeypatch)
    assert _unlock(client).status_code == 200
    res = client.post("/api/setup/admin", json={"email": "it@example.org", "password": "short"})
    assert res.status_code == 400
    assert "12" in res.json()["detail"]["message"]


def test_saved_url_applies_only_when_env_is_unset(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    from app.config import get_settings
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


def _cookie(response, name):
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(name + "="):
            return header
    return ""


def test_login_page_uses_the_first_admin_password(client, monkeypatch):
    _enable(monkeypatch)
    assert client.get("/login").status_code == 404
    assert _finish_easy(client).status_code == 200
    page = client.get("/login")
    assert page.status_code == 200
    assert "loginPassword" in page.text
    assert client.get("/api/health").json()["local_login"] is True
    ok = client.post("/api/local-login", json={"email": "it@example.org", "password": "correct-horse-battery"})
    assert ok.status_code == 200
    session = client.get("/api/local-session")
    assert session.status_code == 200
    assert session.json()["email"] == "it@example.org"
    csrf = session.json()["csrf_token"]
    assert client.post("/api/local-logout").status_code == 403
    assert client.post("/api/local-logout", headers={"X-CSRF-Token": csrf}).status_code == 200
    assert client.get("/api/local-session").status_code == 401
    assert client.get("/api/org").status_code == 401


def test_https_public_url_sets_secure_cookies_without_a_proxy(client, monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://signatures.example.org")
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    from app.config import get_settings

    get_settings.cache_clear()
    unlocked = client.post("/api/setup/unlock", json={"token": SETUP})
    assert unlocked.status_code == 200
    assert "secure" in _cookie(unlocked, "signops_setup").lower()


def test_two_proxy_hops_use_the_browser_address(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "testclient")
    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXY_HOPS", "2")
    from app.config import get_settings
    from app.setup_wizard import reset_runtime_state

    get_settings.cache_clear()
    reset_runtime_state()
    for _ in range(10):
        assert client.post(
            "/api/local-login",
            json={"email": "it@example.org", "password": "wrong-password"},
            headers={"X-Forwarded-For": "203.0.113.9, 198.51.100.20"},
        ).status_code == 401
    assert client.post(
        "/api/local-login",
        json={"email": "it@example.org", "password": "wrong-password"},
        headers={"X-Forwarded-For": "203.0.113.9, 198.51.100.20"},
    ).status_code == 429
    other = client.post(
        "/api/local-login",
        json={"email": "it@example.org", "password": "correct-horse-battery"},
        headers={"X-Forwarded-For": "198.51.100.8, 198.51.100.20"},
    )
    assert other.status_code == 200


def test_forwarded_headers_are_ignored_unless_the_proxy_is_trusted(client, monkeypatch):
    _enable(monkeypatch)
    spoofed = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9"}
    unlocked = client.post("/api/setup/unlock", json={"token": SETUP}, headers=spoofed)
    assert unlocked.status_code == 200
    assert "secure" not in _cookie(unlocked, "signops_setup").lower()

    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "testclient")
    from app.config import get_settings

    get_settings.cache_clear()
    https = client.post("/api/setup/unlock", json={"token": SETUP}, headers=spoofed)
    assert https.status_code == 200
    assert "secure" in _cookie(https, "signops_setup").lower()


def test_login_rate_limit_uses_the_forwarded_client_only_from_the_trusted_proxy(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    for _ in range(10):
        assert client.post(
            "/api/local-login",
            json={"email": "it@example.org", "password": "wrong-password"},
            headers={"X-Forwarded-For": "203.0.113.9"},
        ).status_code == 401
    # Untrusted forwarded addresses share the direct peer's bucket.
    assert client.post(
        "/api/local-login",
        json={"email": "it@example.org", "password": "wrong-password"},
        headers={"X-Forwarded-For": "198.51.100.4"},
    ).status_code == 429

    from app.setup_wizard import reset_runtime_state

    reset_runtime_state()
    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "testclient")
    from app.config import get_settings

    get_settings.cache_clear()
    for _ in range(10):
        assert client.post(
            "/api/local-login",
            json={"email": "it@example.org", "password": "wrong-password"},
            headers={"X-Forwarded-For": "203.0.113.9"},
        ).status_code == 401
    assert client.post(
        "/api/local-login",
        json={"email": "it@example.org", "password": "wrong-password"},
        headers={"X-Forwarded-For": "203.0.113.9"},
    ).status_code == 429
    other = client.post(
        "/api/local-login",
        json={"email": "it@example.org", "password": "correct-horse-battery"},
        headers={"X-Forwarded-For": "198.51.100.4", "X-Forwarded-Proto": "https"},
    )
    assert other.status_code == 200
    assert "secure" in _cookie(other, "signops_local").lower()


def test_local_login_groups_ipv6_clients_by_64(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "testclient")
    from app.config import get_settings
    from app.setup_wizard import reset_runtime_state

    get_settings.cache_clear()
    reset_runtime_state()
    for index in range(10):
        assert client.post(
            "/api/local-login",
            json={"email": "it@example.org", "password": "wrong-password"},
            headers={"X-Forwarded-For": f"2001:db8:1:2::{index + 1}"},
        ).status_code == 401
    assert client.post(
        "/api/local-login",
        json={"email": "it@example.org", "password": "wrong-password"},
        headers={"X-Forwarded-For": "2001:db8:1:2::99"},
    ).status_code == 429
    other = client.post(
        "/api/local-login",
        json={"email": "it@example.org", "password": "wrong-password"},
        headers={"X-Forwarded-For": "2001:db8:1:3::1"},
    )
    assert other.status_code == 401


def test_parallel_local_login_cannot_pass_the_attempt_limit(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    def attempt(_index):
        return client.post(
            "/api/local-login",
            json={"email": "it@example.org", "password": "wrong-password"},
        ).status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(attempt, range(40)))
    assert codes.count(401) <= 10
    assert codes.count(401) + codes.count(429) == 40
    assert codes.count(429) >= 30


def test_local_login_limits_an_ipv6_56(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "testclient")
    from app.config import get_settings
    from app.setup_wizard import reset_runtime_state

    get_settings.cache_clear()
    reset_runtime_state()
    for index in range(20):
        assert client.post(
            "/api/local-login",
            json={"email": "it@example.org", "password": "wrong-password"},
            headers={"X-Forwarded-For": f"2001:db8:1:{index:x}::1"},
        ).status_code == 401
    assert client.post(
        "/api/local-login",
        json={"email": "it@example.org", "password": "wrong-password"},
        headers={"X-Forwarded-For": "2001:db8:1:ff::1"},
    ).status_code == 429


def test_export_env_line_counts_as_an_explicit_setting(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("export\tALLOWED_HOSTS=signatures.example.org\n", encoding="utf-8")
    from app.setup_wizard import _setting_explicit

    assert _setting_explicit("ALLOWED_HOSTS") is True
    (tmp_path / ".env").write_text("'PUBLIC_BASE_URL'=https://signatures.example.org\n", encoding="utf-8")
    assert _setting_explicit("PUBLIC_BASE_URL") is True


def test_local_login_caps_concurrent_password_checks(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    from app import setup_wizard

    active = 0
    peak = 0
    guard = threading.Lock()
    real_verify = setup_wizard.verify_password

    def slow_verify(password, stored):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        try:
            return real_verify(password, stored)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(setup_wizard, "verify_password", slow_verify)

    def attempt(index):
        return client.post(
            "/api/local-login",
            json={"email": f"other{index}@example.org", "password": "wrong-password"},
            headers={"X-Forwarded-For": f"203.0.113.{index}"},
        ).status_code

    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "testclient")
    from app.config import get_settings
    from app.setup_wizard import reset_runtime_state

    get_settings.cache_clear()
    reset_runtime_state()
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(attempt, range(8)))
    assert peak <= 2
    assert 429 in codes
    assert set(codes) <= {401, 429}


def test_password_slot_is_released_when_the_session_close_fails(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    from app import setup_wizard

    real_session = dbmod.SessionLocal

    def broken_session():
        session = real_session()

        def close():
            raise RuntimeError("database connection dropped")

        session.close = close
        return session

    monkeypatch.setattr(dbmod, "SessionLocal", broken_session)
    for _ in range(2):
        try:
            client.post("/api/local-login", json={"email": "it@example.org", "password": "wrong-password"})
        except RuntimeError:
            pass
    monkeypatch.setattr(dbmod, "SessionLocal", real_session)
    setup_wizard.reset_runtime_state()
    ok = client.post("/api/local-login", json={"email": "it@example.org", "password": "correct-horse-battery"})
    assert ok.status_code == 200


def test_unknown_local_login_email_still_checks_a_password(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    from app import setup_wizard

    checked = []
    real_verify = setup_wizard.verify_password

    def record(password, stored):
        checked.append(stored)
        return real_verify(password, stored)

    monkeypatch.setattr(setup_wizard, "verify_password", record)
    refused = client.post("/api/local-login", json={"email": "other@example.org", "password": "wrong-password"})
    assert refused.status_code == 401
    assert checked == [setup_wizard._DUMMY_PASSWORD_HASH]


def test_non_ascii_local_login_email_is_rejected(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    refused = client.post("/api/local-login", json={"email": "ité@example.org", "password": "wrong-password"})
    assert refused.status_code == 401


def test_local_session_is_not_accepted_as_an_it_sign_in_cookie(client, monkeypatch):
    _enable(monkeypatch)
    assert _finish_easy(client).status_code == 200
    ok = client.post("/api/local-login", json={"email": "it@example.org", "password": "correct-horse-battery"})
    assert ok.status_code == 200
    token = client.cookies.get("signops_local")
    assert token
    monkeypatch.setenv("SSO_PROVIDERS", "entra")
    monkeypatch.setenv("SSO_ENTRA_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("SSO_ENTRA_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    monkeypatch.setenv("SSO_ENTRA_CLIENT_SECRET", "entra-test-secret")
    monkeypatch.setenv("SSO_ADMIN_EMAILS", "it@example.org")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://testserver")
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    from app.config import get_settings

    get_settings.cache_clear()
    client.cookies.clear()
    refused = client.get("/api/org", cookies={"__Host-signops_session": token})
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "signin_required"
