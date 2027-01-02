"""App-wide admin gate and Host allowlist (Phase 6: IT sign-in sessions only)."""

import pytest

from tests.session_fixtures import configure_sso, csrf_headers, enable_admin_session

PROTECTED = [
    ("get", "/api/employees"),
    ("get", "/api/export/all"),
    ("get", "/api/audit"),
    ("get", "/api/org"),
    ("get", "/api/templates"),
    ("get", "/api/brand-kits"),
    ("get", "/api/legal"),
    ("get", "/api/assets"),
    ("get", "/api/providers"),
    ("patch", "/api/employees/1"),
    ("patch", "/api/org"),
    ("post", "/api/employees/import"),
    ("post", "/api/employees/assign-department"),
    ("post", "/api/assets/url"),
    ("post", "/api/legal"),
    ("post", "/api/templates"),
    ("post", "/api/brand-kits"),
    ("get", "/api/employees/1/signature"),
]


def test_without_sso_csv_only_install_fails_closed(client):
    """Local CSV-only installs are not exempt: management APIs need IT sign-in."""
    health = client.get("/api/health").json()
    assert health["admin_required"] is True
    assert "admin_token_configured" not in health
    assert "admin_token_accepted" not in health
    res = client.get("/api/employees")
    assert res.status_code == 503
    assert "Admin sign-in is required" in res.json()["detail"] or res.json()["detail"] == "Finish setup first."


@pytest.mark.parametrize("method,path", PROTECTED)
def test_with_sso_every_data_route_requires_session(client, monkeypatch, method, path):
    configure_sso(monkeypatch)
    res = getattr(client, method)(path)
    assert res.status_code == 401, (method, path, res.status_code)
    refused = getattr(client, method)(path, headers={"Authorization": "Bearer leftover-token"})
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "token_removed"


def test_with_sso_public_paths_stay_public(client, monkeypatch):
    configure_sso(monkeypatch)
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 303 and home.headers["location"] == "/login"
    directory = client.get("/directory", follow_redirects=False)
    assert directory.status_code == 303 and directory.headers["location"] == "/login"
    assert client.get("/static/app.js").status_code == 200
    health = client.get("/api/health").json()
    assert health["admin_required"] is True and health["sso_enabled"] is True
    assert client.get("/assets/1/missing.png").status_code == 404


def test_signed_in_admin_ui_flow_works(env):
    csv = b"email,first_name,last_name\na@example.org,A,One\n"
    assert env.post(
        "/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}
    ).status_code == 200
    emp = env.get("/api/employees").json()[0]
    assert env.patch(f"/api/employees/{emp['id']}", json={"job_title": "CTO"}).status_code == 200
    assert env.get("/api/export/all").json()["count"] == 1
    assert env.get("/api/audit").status_code == 200


def test_cross_site_form_post_cannot_import(client, monkeypatch):
    """A CSRF form post carries cookies at most, never a console session write."""
    enable_admin_session(client, monkeypatch)
    csv = b"email\nevil@example.org\n"
    client._signops_csrf_attached = False
    res = client.post(
        "/api/employees/import",
        files={"file": ("e.csv", csv, "text/csv")},
        headers={"Origin": "https://evil.example", "Cookie": "session=whatever"},
    )
    assert res.status_code in {401, 403}


def test_leftover_admin_token_does_not_open_the_console(client, monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", "too-short")
    configure_sso(monkeypatch)
    res = client.get("/api/directory/status", headers={"Authorization": "Bearer too-short"})
    assert res.status_code == 401
    assert res.json()["detail"]["code"] == "token_removed"
    data = client.get("/api/employees", headers={"Authorization": "Bearer too-short"})
    assert data.status_code == 401
    health = client.get("/api/health").json()
    assert health["admin_required"] is True
    assert "admin_token_configured" not in health


@pytest.mark.parametrize("host", ["evil.example", "attacker.example:8742", "127.0.0.1.nip.io"])
def test_unknown_host_header_rejected(client, host):
    res = client.get("/api/health", headers={"Host": host})
    assert res.status_code == 400


@pytest.mark.parametrize("host", ["testserver", "localhost:8742", "127.0.0.1:8742", "[::1]:8742"])
def test_known_host_header_allowed(client, host):
    assert client.get("/api/health", headers={"Host": host}).status_code == 200


def test_allowed_hosts_env_adds_proxy_hostname(client, monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", "signops.example.org, other.example.org")
    from app.config import get_settings

    get_settings.cache_clear()
    assert client.get("/api/health", headers={"Host": "signops.example.org"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


def test_synced_rows_without_sso_fail_closed(client, monkeypatch):
    enable_admin_session(client, monkeypatch)
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    org = db.query(models.Organization).first()
    db.add(models.Employee(organization_id=org.id, email="s@example.org", source="m365", external_id="u1"))
    db.commit()
    db.close()

    client.cookies.clear()
    monkeypatch.delenv("SSO_PROVIDERS")
    monkeypatch.delenv("SSO_GOOGLE_CLIENT_ID")
    monkeypatch.delenv("SSO_GOOGLE_CLIENT_SECRET")
    from app.config import get_settings

    get_settings.cache_clear()
    for path in ("/api/employees", "/api/export/all", "/api/audit"):
        res = client.get(path)
        assert res.status_code == 503
    health = client.get("/api/health").json()
    assert health["admin_required"] is True and health["sso_enabled"] is False
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 303


@pytest.mark.parametrize(
    "extra",
    [
        {"M365_TENANT_ID": "t"},
        {"M365_CLIENT_ID": "c"},
        {"M365_CLIENT_SECRET": "s3cret"},
        {"M365_CLIENT_CERT_PATH": "/etc/signops/m365.pem"},
        {"GOOGLE_SERVICE_ACCOUNT_KEY_FILE": "/etc/signops/sa.json"},
    ],
)
def test_directory_credentials_without_sso_fail_closed(client, monkeypatch, extra):
    for key, value in extra.items():
        monkeypatch.setenv(key, value)
    from app.config import get_settings

    get_settings.cache_clear()
    res = client.post("/api/employees/import", files={"file": ("e.csv", b"email\na@example.org\n", "text/csv")})
    assert res.status_code == 503
    assert client.get("/api/employees").status_code == 503
    assert "s3cret" not in res.text


def test_csv_only_install_without_sso_fails_closed(client):
    res = client.post("/api/employees/import", files={"file": ("e.csv", b"email\na@example.org\n", "text/csv")})
    assert res.status_code == 503
    assert client.get("/api/employees").status_code == 503
    assert client.get("/api/health").json()["admin_required"] is True


DOC_PATHS = ["/docs", "/redoc", "/openapi.json"]


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_off_by_default(client, path):
    assert client.get(path).status_code == 503


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_off_by_default_even_with_sso(env, path):
    assert env.get(path).status_code == 404


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_never_served_without_sso_even_if_enabled(client, monkeypatch, path):
    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    from app.config import get_settings

    get_settings.cache_clear()
    assert client.get(path).status_code == 503


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_available_when_enabled_for_authenticated_admin(env, monkeypatch, path):
    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    from app.config import get_settings

    get_settings.cache_clear()
    if path == "/openapi.json":
        schema = env.get(path).json()
        assert "/api/employees" in schema["paths"]
    else:
        assert env.get(path).status_code == 200


def test_authorization_header_is_refused_even_with_a_session(env):
    res = env.get("/api/employees", headers={"Authorization": "Bearer leftover"})
    assert res.status_code == 401
    assert res.json()["detail"]["code"] == "token_removed"
    assert csrf_headers(env)["X-CSRF-Token"]
