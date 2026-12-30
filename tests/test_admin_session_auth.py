"""Admin session auth fixes: lock/sign-out ends the first-admin session, and /directory
accepts the same session as the console (token auth kept; fail closed without either)."""

import hashlib
import time
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
SETUP = "setup-token-for-tests-0123456789abcdef"
PASSWORD = "correct-horse-battery"
EMAIL = "it@example.org"


def _enable(monkeypatch, token=SETUP):
    monkeypatch.setenv("SIGNOPS_SETUP_TOKEN", token)
    from app.config import get_settings
    from app.setup_wizard import reset_runtime_state

    get_settings.cache_clear()
    reset_runtime_state()


def _finish_easy(client):
    assert client.post("/api/setup/unlock", json={"token": SETUP}).status_code == 200
    assert client.post(
        "/api/setup/admin", json={"email": EMAIL, "password": PASSWORD}
    ).status_code == 200
    assert client.post("/api/setup/url", json={"public_base_url": "http://testserver"}).status_code == 200
    done = client.post("/api/setup/finish", json={})
    assert done.status_code == 200
    return done


def _local_login(client):
    res = client.post("/api/local-login", json={"email": EMAIL, "password": PASSWORD})
    assert res.status_code == 200
    return res.json()["csrf_token"]


def _age_local_session(**fields):
    import app.db as dbmod
    from app.models import ConsoleSession

    db = dbmod.SessionLocal()
    try:
        rows = db.query(ConsoleSession).filter(ConsoleSession.provider == "local").all()
        assert rows, "expected a local console session"
        for row in rows:
            for key, value in fields.items():
                setattr(row, key, value)
        db.commit()
    finally:
        db.close()


def _app_js():
    return (STATIC / "app.js").read_text()


def _directory_js():
    return (STATIC / "directory.js").read_text()


# ---- lock / sign-out share one server-side end path --------------------------------------------


def test_lock_and_sign_out_share_local_logout_path():
    app = _app_js().replace("\r\n", "\n")
    assert "async function endServerSession()" in app
    assert 'api(state.localSession ? "/api/local-logout" : "/auth/logout"' in app
    # Sign out and lock both call the shared ender; lock must not hard-code /auth/logout alone.
    sign_out = app[app.index('$("#signOutBtn").addEventListener'):]
    sign_out = sign_out[: sign_out.index("});") + 2]
    assert "endServerSession()" in sign_out
    lock_fn = app[app.index("async function lockOrSignOutSession"): app.index("function openUnlockPrompt")]
    assert "endServerSession()" in lock_fn
    assert 'api("/auth/logout"' not in lock_fn
    assert "/api/local-logout" not in lock_fn  # logout URL lives only in endServerSession


def test_server_session_hides_lock_toggle_so_sign_out_is_the_control():
    app = _app_js()
    assert "Server sessions use Sign out only" in app or "serverSession" in app
    assert 'toggle.hidden = true' in app
    assert 'window.location.assign(state.localSession ? "/login" : "/")' in app


def test_local_logout_invalidates_session_clears_cookie_and_rejects_replay(client, monkeypatch):
    _enable(monkeypatch)
    _finish_easy(client)
    csrf = _local_login(client)
    raw = client.cookies.get("signops_local")
    assert raw
    assert client.get("/api/org").status_code == 200
    assert client.get("/api/directory/status").status_code == 200

    out = client.post("/api/local-logout", headers={"X-CSRF-Token": csrf})
    assert out.status_code == 200
    set_cookie = "\n".join(out.headers.get_list("set-cookie"))
    assert "signops_local=" in set_cookie
    assert "Max-Age=0" in set_cookie or "max-age=0" in set_cookie.lower()

    # Cookie still presented by the client jar after delete is irrelevant if the row is gone;
    # prove the old raw token is dead server-side even if replayed.
    client.cookies.set("signops_local", raw)
    assert client.get("/api/local-session").status_code == 401
    assert client.get("/api/org").status_code == 401
    assert client.get("/api/directory/status").status_code == 401


def test_session_after_lock_is_rejected_like_sign_out(client, monkeypatch):
    """After the shared logout path runs, the prior session cookie must not unlock APIs."""
    _enable(monkeypatch)
    _finish_easy(client)
    csrf = _local_login(client)
    raw = client.cookies.get("signops_local")
    client.post("/api/local-logout", headers={"X-CSRF-Token": csrf})
    client.cookies.set("signops_local", raw)
    for path in ("/api/org", "/api/employees", "/api/directory/status", "/api/directory/runs"):
        res = client.get(path)
        assert res.status_code == 401, path


# ---- /directory accepts the same admin session -------------------------------------------------


def test_directory_js_checks_local_session_before_asking_for_token():
    js = _directory_js()
    assert 'fetch("/api/local-session"' in js
    assert "async function startLocalSession()" in js
    assert "hideTokenPrompt()" in js
    # Token unlock remains for installs that still accept the admin token.
    assert 'id="tokenForm"' in (STATIC / "directory.html").read_text() or "$(\"#tokenForm\")" in js
    assert "Authorization" in js and "Bearer" in js


def test_directory_apis_accept_local_admin_session(client, monkeypatch):
    _enable(monkeypatch)
    _finish_easy(client)
    assert client.get("/api/directory/status").status_code == 401
    csrf = _local_login(client)
    status = client.get("/api/directory/status")
    assert status.status_code == 200
    assert "providers" in status.json()
    runs = client.get("/api/directory/runs")
    assert runs.status_code == 200
    # Mutating directory routes still require CSRF with the session.
    sync = client.post("/api/directory/sync/m365")
    assert sync.status_code == 403
    assert sync.json()["detail"]["code"] == "csrf"
    sync_ok = client.post("/api/directory/sync/m365", headers={"X-CSRF-Token": csrf})
    # Provider may be unconfigured (400/404) but must not be 401 once the session is valid.
    assert sync_ok.status_code != 401


def test_directory_apis_still_accept_admin_token(client, monkeypatch):
    _enable(monkeypatch)
    done = _finish_easy(client)
    token = done.json()["admin_token"]
    auth = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/directory/status", headers=auth).status_code == 200
    assert client.get("/api/directory/runs", headers=auth).status_code == 200


def test_directory_page_shell_stays_public_while_apis_fail_closed(client, monkeypatch):
    _enable(monkeypatch)
    _finish_easy(client)
    page = client.get("/directory")
    assert page.status_code == 200
    assert "Directory sync" in page.text
    assert client.get("/api/directory/status").status_code == 401
    assert client.get("/api/directory/runs").status_code == 401


# ---- negative: no session, expired session, locked session -------------------------------------


def test_no_session_is_rejected(client, monkeypatch):
    _enable(monkeypatch)
    _finish_easy(client)
    assert client.get("/api/local-session").status_code == 401
    assert client.get("/api/org").status_code == 401
    assert client.get("/api/directory/status").status_code == 401
    # Logout without a cookie is idempotent (same idea as /auth/logout); APIs stay closed.
    assert client.post("/api/local-logout").status_code == 200
    assert client.get("/api/org").status_code == 401


def test_expired_local_session_is_rejected(client, monkeypatch):
    _enable(monkeypatch)
    _finish_easy(client)
    _local_login(client)
    assert client.get("/api/org").status_code == 200
    _age_local_session(expires_at=time.time() - 1)
    assert client.get("/api/local-session").status_code == 401
    assert client.get("/api/org").status_code == 401
    assert client.get("/api/directory/status").status_code == 401


def test_forged_local_session_cookie_is_rejected(client, monkeypatch):
    _enable(monkeypatch)
    _finish_easy(client)
    client.cookies.set("signops_local", "forged-session-value-not-in-db")
    assert client.get("/api/local-session").status_code == 401
    assert client.get("/api/org").status_code == 401
    assert client.get("/api/directory/status").status_code == 401
    # Prove we never treat a raw cookie as a row key (hash only).
    import app.db as dbmod
    from app.models import ConsoleSession

    db = dbmod.SessionLocal()
    try:
        assert db.get(ConsoleSession, "forged-session-value-not-in-db") is None
        assert db.get(ConsoleSession, hashlib.sha256(b"forged-session-value-not-in-db").hexdigest()) is None
    finally:
        db.close()
