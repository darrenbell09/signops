"""Phase 6 threat-model regressions: leftover tokens, setup codes, redirects, recovery."""

import io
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


def test_recovery_cli_mints_code_and_revokes_sessions(env):
    assert env.get("/api/employees").status_code == 200
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert recover_main(["--yes"]) == 0
    out = buf.getvalue()
    assert "One-time setup code" in out
    lines = [line.strip() for line in out.splitlines()]
    marker = next(i for i, line in enumerate(lines) if line.startswith("One-time setup code"))
    code = lines[marker + 1]
    assert len(code) >= 22
    env.cookies.clear()
    env._signops_csrf_attached = False
    assert env.get("/api/employees").status_code in {401, 503}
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
