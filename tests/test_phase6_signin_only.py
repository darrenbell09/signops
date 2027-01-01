"""Phase 6 threat-model regressions: leftover tokens, setup codes, redirects, recovery."""

import io
import sys
import time
from contextlib import redirect_stdout
from urllib.parse import parse_qs, urlsplit

from app import setup_wizard
from app.recover_signin import main as recover_main
from tests.session_fixtures import VIEWER_EMAIL, configure_sso, enable_admin_session, issue_session
from tests.test_it_signin import csrf, idp, sign_in, sso_client  # noqa: F401

LEFTOVER_TOKEN = "leftover-admin-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {LEFTOVER_TOKEN}"}


def test_leftover_env_tokens_are_refused_and_warned(client, monkeypatch, caplog):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", LEFTOVER_TOKEN)
    monkeypatch.setenv("SSO_ALLOW_ADMIN_TOKEN", "true")
    monkeypatch.setenv("SIGNOPS_SETUP_TOKEN", "leftover-setup-token-0123456789")
    configure_sso(monkeypatch)
    setup_wizard.reset_runtime_state()
    with caplog.at_level("WARNING", logger="signops.setup"):
        setup_wizard.warn_legacy_env()
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "SIGNOPS_ADMIN_TOKEN" in text
    assert LEFTOVER_TOKEN not in text
    refused = client.get("/api/employees", headers=AUTH)
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "token_removed"


def test_persisted_admin_token_file_is_ignored(client, monkeypatch):
    configure_sso(monkeypatch)
    path = setup_wizard.admin_token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(LEFTOVER_TOKEN, encoding="utf-8")
    refused = client.get("/api/employees", headers=AUTH)
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "token_removed"
    enable_admin_session(client, monkeypatch)
    assert client.get("/api/employees").status_code == 200
    assert client.get("/api/employees", headers=AUTH).status_code == 401


def test_loopback_unlock_rejects_forwarded_headers(client, monkeypatch):
    monkeypatch.setattr(setup_wizard, "_raw_peer", lambda request: "127.0.0.1")
    ok = client.post("/api/setup/unlock", json={"token": ""}, headers={"Host": "127.0.0.1"})
    assert ok.status_code == 200
    client.cookies.clear()
    blocked = client.post(
        "/api/setup/unlock",
        json={"token": ""},
        headers={"Host": "127.0.0.1", "X-Forwarded-For": "203.0.113.9"},
    )
    assert blocked.status_code == 401
    via = client.post(
        "/api/setup/unlock",
        json={"token": ""},
        headers={"Host": "localhost", "Via": "1.1 proxy.example.org"},
    )
    assert via.status_code == 401


def test_setup_code_cannot_be_reused(client):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    code = setup_wizard._mint_setup_code(db)
    db.commit()
    db.close()
    assert client.post("/api/setup/unlock", json={"token": code}).status_code == 200
    client.cookies.clear()
    reused = client.post("/api/setup/unlock", json={"token": code})
    assert reused.status_code == 401
    assert reused.json()["detail"]["code"] == "bad_token"


def test_authorization_header_is_refused_on_management_apis(env):
    res = env.get("/api/org", headers=AUTH)
    assert res.status_code == 401
    assert res.json()["detail"]["code"] == "token_removed"
    write = env.patch("/api/org", json={"name": "Nope"}, headers=AUTH)
    assert write.status_code == 401


def test_require_session_admin_role_fails_closed_for_viewer(client, monkeypatch):
    configure_sso(monkeypatch, SSO_ADMIN_EMAILS="")
    issue_session(client, email=VIEWER_EMAIL, role="viewer")
    assert client.get("/api/employees").status_code == 200
    denied = client.get("/api/directory/exchange/preview")
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "read_only"


def test_open_redirect_allowlist(sso_client, idp):
    evil = sso_client.get("/auth/login/entra", params={"return_to": "https://evil.example"}, follow_redirects=False)
    assert evil.status_code == 303
    q = {k: v[0] for k, v in parse_qs(urlsplit(evil.headers["location"]).query).items()}
    idp.nonce, idp.challenge = q["nonce"], q["code_challenge"]
    cb = sso_client.get("/auth/callback/entra", params={"code": "c1", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303
    assert cb.headers["location"] == "/"

    sso_client.cookies.clear()
    allowed = sso_client.get("/auth/login/entra", params={"return_to": "/#sync"}, follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlsplit(allowed.headers["location"]).query).items()}
    idp.nonce, idp.challenge = q["nonce"], q["code_challenge"]
    cb = sso_client.get("/auth/callback/entra", params={"code": "c2", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303
    assert cb.headers["location"] == "/#sync"

    sso_client.cookies.clear()
    sneaky = sso_client.get("/auth/login/entra", params={"return_to": "//evil.example"}, follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlsplit(sneaky.headers["location"]).query).items()}
    idp.nonce, idp.challenge = q["nonce"], q["code_challenge"]
    cb = sso_client.get("/auth/callback/entra", params={"code": "c3", "state": q["state"]}, follow_redirects=False)
    assert cb.headers["location"] == "/"


def test_no_provider_returns_503(client):
    res = client.get("/api/employees")
    assert res.status_code == 503
    health = client.get("/api/health").json()
    assert health["sso_enabled"] is False
    assert health["admin_required"] is True


def test_recovery_cli_mints_code_and_revokes_sessions(env, monkeypatch):
    assert env.get("/api/employees").status_code == 200
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert recover_main(["--yes"]) == 0
    out = buf.getvalue()
    assert "One-time setup code" in out
    assert "Localhost unlock without the code is disabled during recovery" in out
    lines = [line.strip() for line in out.splitlines()]
    marker = next(i for i, line in enumerate(lines) if line.startswith("One-time setup code"))
    code = lines[marker + 1]
    assert len(code) >= 22
    env.cookies.clear()
    env._signops_csrf_attached = False
    assert env.get("/api/employees").status_code in {401, 503}
    # Recovery requires the code even on loopback.
    monkeypatch.setattr(setup_wizard, "_raw_peer", lambda request: "127.0.0.1")
    loopback = env.post("/api/setup/unlock", json={"token": ""}, headers={"Host": "127.0.0.1"})
    assert loopback.status_code == 401
    unlocked = env.post("/api/setup/unlock", json={"token": code})
    assert unlocked.status_code == 200
    # Directory data stays; recovery only reopens sign-in setup.
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    try:
        assert db.query(models.Organization).count() >= 1
        assert db.query(models.ConsoleSession).count() == 0
    finally:
        db.close()
    # Keep imported csrf/sign_in names live for the shared IdP fixtures.
    assert callable(csrf) and callable(sign_in)


def test_recovery_yes_refused_on_tty(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    assert recover_main(["--yes"]) == 2


def test_setup_code_concurrent_consume_single_winner(client):
    import concurrent.futures

    import app.db as dbmod

    db = dbmod.SessionLocal()
    code = setup_wizard._mint_setup_code(db)
    db.commit()
    db.close()

    def attempt() -> bool:
        session = dbmod.SessionLocal()
        try:
            ok = setup_wizard.consume_setup_code(session, code)
            if ok:
                session.commit()
            else:
                session.rollback()
            return ok
        finally:
            session.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: attempt(), range(8)))
    assert results.count(True) == 1
    assert results.count(False) == 7
    # HTTP path still refuses a second unlock with the same code.
    assert client.post("/api/setup/unlock", json={"token": code}).status_code == 401


def test_setup_test_query_ignored_without_setup_session(sso_client, idp):
    # Bare setup_test=1 must not mark setup verified or demote a completed install.
    import app.db as dbmod

    db = dbmod.SessionLocal()
    setup_wizard._set_meta(db, setup_wizard.META_STATUS, setup_wizard.STATUS_COMPLETE)
    db.commit()
    db.close()

    started = sso_client.get(
        "/auth/login/entra",
        params={"setup_test": "1"},
        follow_redirects=False,
    )
    assert started.status_code == 303
    q = {k: v[0] for k, v in parse_qs(urlsplit(started.headers["location"]).query).items()}
    idp.nonce, idp.challenge = q["nonce"], q["code_challenge"]
    cb = sso_client.get(
        "/auth/callback/entra",
        params={"code": "setup-test-ignored", "state": q["state"]},
        follow_redirects=False,
    )
    assert cb.status_code == 303
    assert cb.headers["location"] == "/"
    assert "signops" in (cb.headers.get("set-cookie") or "").lower() or sso_client.cookies
    db = dbmod.SessionLocal()
    try:
        assert setup_wizard.setup_status(db) == setup_wizard.STATUS_COMPLETE
        assert setup_wizard._meta(db, setup_wizard.META_SIGNIN_VERIFIED) != "1"
    finally:
        db.close()


def test_migrate_marks_env_sso_complete_and_clears_setup_sessions(client, monkeypatch):
    import app.db as dbmod

    configure_sso(monkeypatch)
    db = dbmod.SessionLocal()
    try:
        setup_wizard._set_meta(db, setup_wizard.META_STATUS, setup_wizard.STATUS_PENDING)
        setup_wizard._set_meta(db, setup_wizard.META_SETUP_SESSION_PREFIX + "abc", str(time.time() + 600))
        db.commit()
        setup_wizard.migrate_phase6(db)
        db.commit()
        db.expire_all()
        assert setup_wizard.setup_status(db) == setup_wizard.STATUS_COMPLETE
        assert setup_wizard._meta(db, setup_wizard.META_SETUP_SESSION_PREFIX + "abc") == ""
        assert not setup_wizard.setup_mutations_allowed(db)
    finally:
        db.close()
    assert client.post("/api/setup/unlock", json={"token": ""}).status_code == 404


def test_setup_page_after_unlock_is_phase6_wizard(client, monkeypatch):
    monkeypatch.setattr(setup_wizard, "_raw_peer", lambda request: "127.0.0.1")
    unlocked = client.post("/api/setup/unlock", json={"token": ""}, headers={"Host": "127.0.0.1"})
    assert unlocked.status_code == 200
    page = client.get("/setup")
    assert page.status_code == 200
    assert "Set up SignOps" in page.text
    assert "Identity provider" in page.text or "SignOps address" in page.text
    assert "admin token" not in page.text.lower()
    assert "password" not in page.text.lower() or "Client secret" in page.text
    # CSP is script-src 'self' — wizard JS must be a same-origin file, not inline.
    assert 'src="/static/setup-wizard.js"' in page.text
    assert "<script>" not in page.text.replace('<script src="/static/setup-wizard.js" defer></script>', "")


def test_setup_unlock_accepts_same_host_origin(client, monkeypatch):
    monkeypatch.setattr(setup_wizard, "_raw_peer", lambda request: "127.0.0.1")
    ok = client.post(
        "/api/setup/unlock",
        json={"token": ""},
        headers={"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"},
    )
    assert ok.status_code == 200
    client.cookies.clear()
    # Chromium form POST with Referrer-Policy: no-referrer.
    null_origin = client.post(
        "/api/setup/unlock",
        data={"token": ""},
        headers={
            "Host": "127.0.0.1:8765",
            "Origin": "null",
            "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    assert null_origin.status_code in {200, 303}
    client.cookies.clear()
    blocked = client.post(
        "/api/setup/unlock",
        json={"token": ""},
        headers={"Host": "127.0.0.1:8765", "Origin": "https://evil.example"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "csrf"


def test_setup_csrf_keeps_http_origin_after_https_public_url(client, monkeypatch):
    monkeypatch.setattr(setup_wizard, "_raw_peer", lambda request: "127.0.0.1")
    unlocked = client.post(
        "/api/setup/unlock",
        json={"token": ""},
        headers={"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"},
    )
    assert unlocked.status_code == 200
    saved = client.post(
        "/api/setup/url",
        json={"public_base_url": "https://signops.example.org", "allowed_hosts": ""},
        headers={"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"},
    )
    assert saved.status_code == 200
    again = client.post(
        "/api/setup/url",
        json={"public_base_url": "https://signops.example.org", "allowed_hosts": ""},
        headers={"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"},
    )
    assert again.status_code == 200


def test_manifest_download_requires_admin_role(client, monkeypatch):
    from tests.test_outlook_addin import configure

    configure(monkeypatch)
    configure_sso(monkeypatch)
    issue_session(client, email=VIEWER_EMAIL, role="viewer")
    denied = client.get("/addin/outlook/manifest.xml")
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "read_only"
    client.cookies.clear()
    issue_session(client, email="admin@example.org", role="admin")
    assert client.get("/addin/outlook/manifest.xml").status_code == 200
