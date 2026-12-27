"""App-wide admin gate and Host allowlist (review fixes)."""

import pytest

ADMIN = "admin-token-for-tests-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {ADMIN}"}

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


def _set_token(monkeypatch, value):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", value)
    from app.config import get_settings

    get_settings.cache_clear()


def _clear_settings():
    from app.config import get_settings

    get_settings.cache_clear()


def test_without_token_csv_only_install_fails_closed(client):
    """Local CSV-only installs are not exempt: management APIs need a token or SSO."""
    assert client.get("/api/health").json()["admin_required"] is True
    res = client.get("/api/employees")
    assert res.status_code == 503
    assert "SIGNOPS_ADMIN_TOKEN is required" in res.json()["detail"]


@pytest.mark.parametrize("method,path", PROTECTED)
def test_with_token_every_data_route_requires_admin(client, monkeypatch, method, path):
    _set_token(monkeypatch, ADMIN)
    res = getattr(client, method)(path)
    assert res.status_code == 401, (method, path, res.status_code)
    wrong = getattr(client, method)(path, headers={"Authorization": "Bearer wrong"})
    assert wrong.status_code == 401


def test_with_token_public_paths_stay_public(client, monkeypatch, tmp_path):
    _set_token(monkeypatch, ADMIN)
    assert client.get("/").status_code == 200
    assert client.get("/directory").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    health = client.get("/api/health").json()
    assert health["admin_required"] is True and ADMIN not in str(health)
    # Signature images must stay reachable by email recipients.
    assert client.get("/assets/1/missing.png").status_code == 404


def test_with_token_existing_ui_flow_works_with_bearer(client, monkeypatch):
    _set_token(monkeypatch, ADMIN)
    csv = b"email,first_name,last_name\na@x.com,A,One\n"
    assert client.post(
        "/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}, headers=AUTH
    ).status_code == 200
    emp = client.get("/api/employees", headers=AUTH).json()[0]
    assert client.patch(f"/api/employees/{emp['id']}", json={"job_title": "CTO"}, headers=AUTH).status_code == 200
    assert client.get("/api/export/all", headers=AUTH).json()["count"] == 1
    assert client.get("/api/audit", headers=AUTH).status_code == 200


def test_cross_site_form_post_cannot_import(client, monkeypatch):
    """A CSRF form post carries cookies at most, never our bearer header."""
    _set_token(monkeypatch, ADMIN)
    csv = b"email\nevil@x.com\n"
    res = client.post(
        "/api/employees/import",
        files={"file": ("e.csv", csv, "text/csv")},
        headers={"Origin": "https://evil.example", "Cookie": "session=whatever"},
    )
    assert res.status_code == 401


def test_short_admin_token_fails_closed(client, monkeypatch):
    _set_token(monkeypatch, "too-short")
    res = client.get("/api/directory/status", headers={"Authorization": "Bearer too-short"})
    assert res.status_code == 503 and "too short" in res.json()["detail"]
    data = client.get("/api/employees", headers={"Authorization": "Bearer too-short"})
    assert data.status_code == 503
    assert client.get("/api/health").json()["admin_required"] is True


@pytest.mark.parametrize("host", ["evil.example", "attacker.example:8742", "127.0.0.1.nip.io"])
def test_unknown_host_header_rejected(client, host):
    res = client.get("/api/health", headers={"Host": host})
    assert res.status_code == 400


@pytest.mark.parametrize("host", ["testserver", "localhost:8742", "127.0.0.1:8742", "[::1]:8742"])
def test_known_host_header_allowed(client, host):
    assert client.get("/api/health", headers={"Host": host}).status_code == 200


def test_allowed_hosts_env_adds_proxy_hostname(client, monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", "signops.corp.example, other.corp.example")
    from app.config import get_settings

    get_settings.cache_clear()
    assert client.get("/api/health", headers={"Host": "signops.corp.example"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


# ---- hardening: fail closed without a token ---------


def test_synced_rows_without_token_fail_closed(client, monkeypatch):
    _set_token(monkeypatch, ADMIN)
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    org = db.query(models.Organization).first()
    db.add(models.Employee(organization_id=org.id, email="s@x.com", source="m365", external_id="u1"))
    db.commit()
    db.close()

    monkeypatch.delenv("SIGNOPS_ADMIN_TOKEN")
    _clear_settings()
    for path in ("/api/employees", "/api/export/all", "/api/audit"):
        res = client.get(path)
        assert res.status_code == 503 and "SIGNOPS_ADMIN_TOKEN is required" in res.json()["detail"]
    health = client.get("/api/health").json()
    assert health["admin_required"] is True and health["admin_token_configured"] is False
    assert client.get("/").status_code == 200  # shell still loads and explains


@pytest.mark.parametrize(
    "env",
    [
        {"M365_TENANT_ID": "t"},
        {"M365_CLIENT_ID": "c"},
        {"M365_CLIENT_SECRET": "s3cret"},
        {"M365_CLIENT_CERT_PATH": "/etc/signops/m365.pem"},
        {"GOOGLE_SERVICE_ACCOUNT_KEY_FILE": "/etc/signops/sa.json"},
    ],
)
def test_directory_credentials_without_token_fail_closed(client, monkeypatch, env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    _clear_settings()
    res = client.post("/api/employees/import", files={"file": ("e.csv", b"email\na@x.com\n", "text/csv")})
    assert res.status_code == 503
    assert client.get("/api/employees").status_code == 503
    assert "s3cret" not in res.text


def test_csv_only_install_without_token_fails_closed(client):
    res = client.post("/api/employees/import", files={"file": ("e.csv", b"email\na@x.com\n", "text/csv")})
    assert res.status_code == 503
    assert "SIGNOPS_ADMIN_TOKEN is required" in res.json()["detail"]
    assert client.get("/api/employees").status_code == 503
    assert client.get("/api/health").json()["admin_required"] is True


# ---- hardening: API docs ----------------------------------------------------------------

DOC_PATHS = ["/docs", "/redoc", "/openapi.json"]


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_off_by_default(client, path):
    # Docs are behind the admin gate; with no token the response is 503, not a public schema.
    assert client.get(path).status_code == 503


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_off_by_default_even_with_token(client, monkeypatch, path):
    _set_token(monkeypatch, ADMIN)
    assert client.get(path, headers=AUTH).status_code == 404


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_never_served_without_token_even_if_enabled(client, monkeypatch, path):
    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    _clear_settings()
    assert client.get(path).status_code == 503


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_available_when_enabled_for_authenticated_admin(client, monkeypatch, path):
    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    _set_token(monkeypatch, ADMIN)
    if path == "/openapi.json":
        schema = client.get(path, headers=AUTH).json()
        assert "/api/employees" in schema["paths"]
    else:
        assert client.get(path, headers=AUTH).status_code == 200
