"""Directory Connect wiring: console shell, chooser, fail-closed Google disable."""

from pathlib import Path

from tests.ui_helpers import code, read

ADMIN = "admin-token-for-tests-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {ADMIN}"}
STATIC = Path(__file__).resolve().parents[1] / "static"


def _token(monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", ADMIN)
    from app.config import get_settings

    get_settings.cache_clear()


def test_connect_controls_point_at_console_connect_route():
    overview = code("overview.js")
    assert 'route: "connect"' in overview
    assert 'action: "Connect directory"' in overview
    assert "/directory#connect" not in overview
    dash = code("dashboard.js")
    assert 'ctx.go("connect")' in dash
    assert "/directory#sync" in dash
    guide = code("guide.js")
    assert 'ctx.go("connect")' in guide
    assert "/directory#connect" not in guide
    access = code("access.js")
    assert 'href: "/#connect"' in access
    assert "Connect or sync directory" in access


def test_console_hosts_connect_panel_under_setup():
    html = read("index.html")
    assert 'data-tab="connect"' in html
    assert 'id="panel-connect"' in html
    assert 'id="connectPanel"' in html
    assert 'aria-label="Setup"' in html
    app = code("app.js")
    assert "directory-connect.js" in app
    assert "renderConnectPanel" in app
    assert "showConnect" in app
    assert 'name === "connect"' in app


def test_connect_module_has_chooser_and_fail_closed_google_disable():
    connect = code("directory-connect.js") + "\n" + code("directory-connect-ui.js")
    css = read("console.css")
    assert 'return "/#connect"' in connect
    assert "directory-connect-ui.js" in code("directory-connect.js")
    assert "Microsoft 365" in connect
    assert "Google Workspace" in connect
    assert "Upload a CSV" in connect
    assert "connect-choices" in connect
    assert "data-choice" in connect
    assert "Change" in connect
    assert "Prepare script" in connect
    assert "Run it on Windows or macOS and grant admin consent" in connect
    assert "Paste Tenant ID and Client ID" in connect
    assert "Validate" in connect
    assert "connect-script-body" in connect
    assert "Download .ps1" in connect
    assert "Regenerate script" in connect
    assert "SignOps runtime identity" in connect
    assert "connect-mono" in connect
    assert "connectGoogleProject" in connect
    assert "connectGoogleCommandBtn" in connect
    assert "GOOGLE_DWD_WARNING" in connect
    assert "Token Creator plus domain-wide delegation" in connect
    assert "warnCallout" in connect
    assert "connect-callout" in connect
    assert "This host can't store connection settings, so directory connect is off." in connect
    assert "Open setup guide" in connect
    assert "Use CSV instead" in connect
    assert "connect-warn" in connect
    # Fail-closed: blocked hosts stay on chooser; M365+Google share disabled look; CSV stays live.
    assert 'is-disabled' in connect
    assert "pointer-events: none" in css
    assert "var(--so-surface-2)" in css[css.index("/* Directory connect"):]
    assert "item.id !== \"csv\"" in connect
    assert "connect-choice card" not in connect
    assert "if (blocked()) return" in connect or "if (blocked()) choice = null" in connect
    assert "lockControls" in connect
    assert "Already configured on the server?" in connect
    assert "connect-advanced" in connect
    assert "connect-advanced-chevron" in connect
    assert "M365_CLIENT_CERT_PATH" in connect  # advanced only
    assert "This page talks to SignOps connect APIs" not in connect
    assert "Script ready. Run it on your computer" not in connect
    assert "Command ready. Run it in Google Cloud Shell" not in connect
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
    # Replace certificate only after connected.
    assert "Replace the Microsoft certificate" in connect
    assert "m365Connected()" in connect
    assert "confirmAction" in connect
    assert "window.confirm" not in connect
    # Exchange: locked one-liner before M365; full-width optional card after connect.
    assert "available after you connect Microsoft 365" in connect
    assert "connect-exchange-locked" in connect
    assert "connect-exchange-card" in connect
    assert "Exchange delegates" in connect
    assert "Show setup steps" in connect
    assert "/api/connect/m365/exchange-grant-script" in connect
    assert "Read-only, never changes mailboxes, permissions or mail flow." in connect
    assert "Open Directory sync" in connect
    assert "Connected" in connect
    assert "statusPill" in connect
    assert "m365Step = 5" in connect
    assert "connect-exchange-card" in css
    assert "connect-connected-actions" in css
    # Stepper states: no opacity; done = hard accent fill (basecoat remaps --accent).
    connect_start = css.index("/* Directory connect")
    connect_end = css.index("/* Directory sync: Exchange delegate preview")
    connect_css = css[connect_start:connect_end]
    assert "opacity" not in connect_css
    assert "is-done" in css and "is-current" in css and "is-upcoming" in css
    assert "#5F6965" in css
    assert "#0B3D2E" in connect_css
    assert "var(--so-ink-2)" in css or "var(--ink-2)" in css
    assert "border-radius: 10px" in css
    assert "width: 100%" in connect_css  # script header/body edge-to-edge


def test_directory_review_delegates_uses_existing_confirm_path():
    js = code("directory.js")
    html = read("directory.html")
    css = read("console.css")
    assert "Review delegates" in js
    assert "/api/directory/exchange/preview" in js
    assert 'confirm_exchange_delegates: "1"' in js or 'params.set("confirm_exchange_delegates", "1")' in js
    assert "exchange_preview_fingerprint" in js
    assert "fingerprint_matches_stored_preview" in js or "confirm_available" in js
    assert "X-CSRF-Token" in js
    assert "historical run count" in html or "still stores" in html
    assert "Actions" in html
    assert "can send as" in js
    assert "to add ·" in js
    assert "unknown skipped" in js
    assert "exchange-preview-dialog" in css
    assert "width: min(520px" in css
    assert "margin: auto" in css
    assert "exchange-preview-summary" in css
    preview_css = css[css.index("exchange-preview-summary") :]
    assert "var(--so-faint)" in preview_css
    assert "opacity: 1" in preview_css
    assert "←" not in js
    # L1: Confirm shows real Exchange outcome, not a false Sync complete.
    assert "Exchange ${run.exchange_status}" in js or 'Exchange ${run.exchange_status}' in js
    assert "run.error" in js
    assert "Sync complete: Exchange connected." in js
    assert 'run.exchange_status === "error"' in js or "run.exchange_status === 'error'" in js
    assert 'run.exchange_status === "blocked"' in js or "run.exchange_status === 'blocked'" in js


def test_people_actions_use_secondary_buttons_not_ghost():
    app = code("app.js")
    css = read("console.css")
    assert 'button("Link to Microsoft 365", "btn small"' in app
    assert 'button("Why?", "btn small"' in app
    assert 'button("Preview", "btn small"' in app
    assert 'button("Link to Microsoft 365", "btn ghost small"' not in app
    assert 'button("Why?", "btn ghost small"' not in app
    assert 'button("Preview", "btn ghost small"' not in app
    assert "#employeeTable td.actions" in css
    assert "white-space: normal" in css[css.index("#employeeTable td.actions") :]


def test_directory_page_redirects_legacy_connect_hash():
    html = read("directory.html")
    assert 'id="connectPanel"' not in html
    assert 'href="/#connect"' in html
    js = code("directory.js")
    assert 'location.hash === "#connect"' in js
    assert 'location.replace("/#connect")' in js
    assert "renderConnectPanel" not in js


def test_connect_status_and_prepare_on_durable_host(client, monkeypatch):
    _token(monkeypatch)
    status = client.get("/api/connect/status", headers=AUTH)
    assert status.status_code == 200
    body = status.json()
    assert body["ok"] is True
    assert body["can_prepare_m365"] is True
    assert body["issues"] == []
    assert body["banner"]["blocked"] is False
    assert "google" in body
    assert "project_id" in body["google"]
    assert "runtime_principal" in body["google"]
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
    assert body["banner"]["blocked"] is True
    assert "can't store connection settings" in body["banner"]["message"]
    codes = {i["code"] for i in body["issues"]}
    assert "ephemeral_certificate_storage" in codes
    assert "ephemeral_database" in codes
    refused = client.post("/api/connect/m365/prepare", headers=AUTH)
    assert refused.status_code == 503
    detail = refused.json()["detail"]
    assert detail["code"] == "ephemeral_storage"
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
    assert "Microsoft 365 connected" in src or "connected. Continue" in src.lower() or "result.message" in src
