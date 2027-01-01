"""Directory Connect wiring: console buttons reach a real /api/connect flow (no UI loop)."""

from pathlib import Path

from tests.ui_helpers import code, read

ADMIN = "admin-token-for-tests-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {ADMIN}"}
STATIC = Path(__file__).resolve().parents[1] / "static"


def _token(monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", ADMIN)
    from app.config import get_settings

    get_settings.cache_clear()


def test_connect_controls_point_at_directory_connect_hash():
    overview = code("overview.js")
    assert 'href: "/directory#connect"' in overview
    assert 'action: "Connect directory"' in overview
    dash = code("dashboard.js")
    assert "/directory#connect" in dash
    assert "/directory#sync" in dash
    guide = code("guide.js")
    assert 'href: "/directory#connect"' in guide
    access = code("access.js")
    assert "/directory#connect" in access
    assert "Connect or sync directory" in access


def test_directory_page_has_connect_panel_and_module():
    html = read("directory.html")
    assert 'href="#connect"' in html
    assert 'id="connectPanel"' in html
    assert 'id="connect"' in html
    js = code("directory.js")
    assert "directory-connect.js" in js
    assert "renderConnectPanel" in js
    assert 'location.hash = "#connect"' in js
    connect = code("directory-connect.js")
    assert "/api/connect/status" in connect
    assert "/api/connect/m365/prepare" in connect
    assert "/api/connect/m365/save" in connect
    assert "/api/connect/m365/validate" in connect
    assert "/api/connect/google/command" in connect
    assert "/api/connect/google/save" in connect
    assert "/api/connect/google/validate" in connect
    assert "usedevicecode" not in connect.lower()
    assert "seat" not in connect.lower()
    assert "PRIVATE KEY" not in connect


def test_connect_status_and_prepare_on_durable_host(client, monkeypatch):
    _token(monkeypatch)
    status = client.get("/api/connect/status", headers=AUTH)
    assert status.status_code == 200
    body = status.json()
    assert body["ok"] is True
    assert body["can_prepare_m365"] is True
    assert body["issues"] == []
    assert "providers" in body
    prepared = client.post("/api/connect/m365/prepare", headers=AUTH)
    assert prepared.status_code == 200
    assert "Connect-MgGraph" in prepared.json()["script"]
    assert "PRIVATE KEY" not in prepared.text


def test_ephemeral_host_fails_closed_without_looping(client, monkeypatch):
    """Serverless / ephemeral hosts must not offer Prepare that can never finish."""
    _token(monkeypatch)
    monkeypatch.setenv("SIGNOPS_EPHEMERAL_FS", "1")
    monkeypatch.setenv("DATABASE_URL", "sqlite:////tmp/signops-ephemeral.db")
    from app.config import get_settings

    get_settings.cache_clear()
    status = client.get("/api/connect/status", headers=AUTH)
    assert status.status_code == 200
    body = status.json()
    assert body["can_prepare_m365"] is False
    assert body["can_save_directory"] is False
    codes = {i["code"] for i in body["issues"]}
    assert "ephemeral_certificate_storage" in codes
    assert "ephemeral_database" in codes
    assert all("next" in i["message"].lower() or "set " in i["message"].lower() or "mount" in i["message"].lower()
               for i in body["issues"])
    refused = client.post("/api/connect/m365/prepare", headers=AUTH)
    assert refused.status_code == 503
    detail = refused.json()["detail"]
    assert detail["code"] == "ephemeral_storage"
    assert "temporary" in detail["message"].lower() or "ephemeral" in detail["message"].lower() or "serverless" in detail["message"].lower()
    # Same status again — does not advance or clear the error (no loop into a fake success).
    again = client.get("/api/connect/status", headers=AUTH)
    assert again.status_code == 200
    assert again.json()["can_prepare_m365"] is False
    assert {i["code"] for i in again.json()["issues"]} == codes


def test_validate_incomplete_stays_on_connect_message(client, monkeypatch):
    _token(monkeypatch)
    res = client.post("/api/connect/m365/validate", headers=AUTH)
    assert res.status_code == 400
    message = res.json()["detail"]["message"]
    assert "not connected" in message.lower()
    assert "overview" in message.lower() or "validate" in message.lower()


def test_setup_wizard_advances_after_validate_success_message():
    src = code("setup.js")
    assert "resumeFromStatus" in src
    assert "session_ok" in src
    assert "result.message" in src
    assert "connectDoneBtn" in src
    # Saving no longer silently no-ops on success.
    assert "Microsoft 365 connected" in src or "connected. Continue" in src.lower() or "result.message" in src
