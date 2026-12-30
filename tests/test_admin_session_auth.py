"""Server side of the first-admin session: logout, /directory access and rejection cases."""

import time

import pytest

import app.db as dbmod
from app.models import ConsoleSession
from tests.test_it_signin import SESSION, configure, idp, me, session_token, sign_in  # noqa: F401
from tests.test_setup_wizard import _cookie, _enable, _finish_easy

COOKIE = "signops_local"
PATHS = ("/api/local-session", "/api/org", "/api/directory/status", "/api/directory/runs")


@pytest.fixture()
def admin(client, monkeypatch):
    """A finished install; the value is the generated admin token's header."""
    _enable(monkeypatch)
    done = _finish_easy(client)
    assert done.status_code == 200
    return {"Authorization": f"Bearer {done.json()['admin_token']}"}


def login(client):
    res = client.post("/api/local-login", json={"email": "it@example.org", "password": "correct-horse-battery"})
    assert res.status_code == 200
    return {"X-CSRF-Token": res.json()["csrf_token"]}, client.cookies.get(COOKIE)


def replay(client, raw, name=COOKIE):
    client.cookies.clear()
    client.cookies.set(name, raw)


def assert_rejected(client, paths=PATHS):
    for path in paths:
        assert client.get(path).status_code == 401, path


def test_logout_invalidates_clears_cookie_and_rejects_replay(client, admin):
    csrf, raw = login(client)
    assert client.get("/api/org").status_code == 200
    assert client.post("/api/local-logout").status_code == 403
    out = client.post("/api/local-logout", headers=csrf)
    assert out.status_code == 200
    assert "max-age=0" in _cookie(out, COOKIE).lower()
    assert client.cookies.get(COOKIE) is None
    assert client.get("/login").status_code == 200
    replay(client, raw)
    assert_rejected(client)
    assert client.post("/api/directory/sync/m365", headers=csrf).status_code == 401


def test_no_session_or_forged_session_is_rejected(client, admin):
    assert client.get("/directory").status_code == 200  # the shell only, like /
    assert_rejected(client)
    replay(client, "forged-session-value")
    assert_rejected(client)


@pytest.mark.parametrize("path", PATHS)
def test_expired_session_is_rejected(client, admin, path):
    login(client)
    with dbmod.SessionLocal() as db:
        db.query(ConsoleSession).update({"expires_at": time.time() - 1})
        db.commit()
    assert client.get(path).status_code == 401


def test_directory_accepts_local_session_with_csrf(client, admin):
    csrf, _ = login(client)
    assert "providers" in client.get("/api/directory/status").json()
    assert client.get("/api/directory/runs").status_code == 200
    refused = client.post("/api/directory/sync/m365")
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "csrf"
    # Past the gate: the provider itself is not configured.
    assert client.post("/api/directory/sync/m365", headers=csrf).status_code == 400


def test_directory_still_accepts_admin_token(client, admin):
    assert client.get("/api/directory/status", headers=admin).status_code == 200
    assert client.post("/api/directory/sync/m365", headers=admin).status_code == 400
    assert client.get("/api/directory/status", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_local_session_hygiene(client, admin):
    _, first = login(client)
    assert client.get("/api/local-session").headers["cache-control"] == "no-store"
    cross = client.get("/api/directory/status", headers={"Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403 and cross.json()["detail"]["code"] == "cross_site"
    _, second = login(client)
    assert first != second
    replay(client, first)
    assert_rejected(client)


def test_local_session_is_refused_once_sso_is_on(client, admin, monkeypatch):
    login(client)
    configure(monkeypatch)
    assert_rejected(client)


@pytest.fixture()
def glass(client, admin, monkeypatch, idp):  # noqa: F811
    configure(monkeypatch, SSO_ALLOW_ADMIN_TOKEN="true")
    client.base_url = "https://testserver"
    return client


def test_sso_sign_in_replaces_local_session(glass, idp):  # noqa: F811
    _, raw = login(glass)
    assert session_token(sign_in(glass, idp))
    replay(glass, raw)
    assert_rejected(glass)


def test_local_sign_in_replaces_sso_session(glass, idp):  # noqa: F811
    token = session_token(sign_in(glass, idp))
    login(glass)
    replay(glass, token, SESSION)
    assert me(glass).status_code == 401


@pytest.mark.parametrize("path", ["/auth/logout", "/api/local-logout"])
def test_logout_ends_both_sessions_in_a_browser(glass, idp, path):  # noqa: F811
    csrf, raw = login(glass)
    glass.cookies.clear()
    token = session_token(sign_in(glass, idp))
    sso_csrf = {"X-CSRF-Token": me(glass).json()["csrf_token"]}
    glass.cookies.set(COOKIE, raw)
    assert glass.post(path, headers=sso_csrf if path == "/auth/logout" else csrf).is_success
    replay(glass, raw)
    assert_rejected(glass)
    replay(glass, token, SESSION)
    assert me(glass).status_code == 401
