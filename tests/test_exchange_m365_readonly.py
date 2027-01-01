"""Exchange read-only delegate sync (part B): fail-closed worker and script guards."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from app.config import get_settings
from app.providers import exchange_fetch
from app.providers import exchange_m365_readonly as exo

ROOT = Path(__file__).resolve().parents[1]
EXCHANGE_SCRIPT = ROOT / "scripts" / "exchange-readonly-delegates.ps1"
MANUAL_SCRIPT = ROOT / "scripts" / "sync-m365-delegates.ps1"
GRANT_SCRIPT = ROOT / "scripts" / "grant-m365-exchange-read.ps1"
PWSH = shutil.which("pwsh")
PWSH_SKIP = "pwsh not installed"
needs_pwsh = pytest.mark.skipif(PWSH is None, reason=PWSH_SKIP)

BANNED_EXCHANGE_CMDLET_RE = re.compile(
    r"\b(?:Set|Add|Remove|New)-(?!(?:Object|StringBuilder|StrictMode)\b)",
    re.IGNORECASE,
)
BANNED_EXCHANGE_SCRIPT_FRAGMENTS = (
    "Invoke-Expression",
    "-Command",
    "UseDeviceCode",
)


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_organization_validation():
    assert exo._organization_valid("example.onmicrosoft.com")
    assert exo._organization_valid("example123.onmicrosoft.com")
    assert not exo._organization_valid("https://example.onmicrosoft.com")
    assert not exo._organization_valid("example.com")
    assert not exo._organization_valid("")


def test_status_off_by_default(monkeypatch):
    monkeypatch.delenv("M365_EXCHANGE_DELEGATE_SYNC", raising=False)
    st = exo.status()
    assert st.state == "off" and not st.enabled


def test_status_refuses_client_secret_only(monkeypatch, tmp_path):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    monkeypatch.setenv("M365_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("M365_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    monkeypatch.setenv("M365_CLIENT_SECRET", "x" * 32)
    monkeypatch.delenv("M365_CLIENT_CERT_PATH", raising=False)
    st = exo.status()
    assert st.state == "unavailable"
    assert "certificate" in st.reason.lower()


def test_scrub_stderr_redacts_secrets():
    raw = "failed: Bearer eyJhbG token=abc BEGIN PRIVATE KEY garbage"
    out = exo.scrub_exchange_stderr(raw)
    assert "eyJ" not in out
    assert "PRIVATE KEY" not in out
    assert "[redacted]" in out


@needs_pwsh
def test_exchange_readonly_script_parses():
    code = (
        "$e = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{EXCHANGE_SCRIPT.as_posix()}', [ref]$null, [ref]$e); "
        "if ($e) { $e | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    r = subprocess.run([PWSH, "-NoProfile", "-Command", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_exchange_readonly_script_bans_mutating_cmdlets():
    text = EXCHANGE_SCRIPT.read_text(encoding="utf-8")
    assert not BANNED_EXCHANGE_CMDLET_RE.search(text), BANNED_EXCHANGE_CMDLET_RE.search(text)
    for frag in BANNED_EXCHANGE_SCRIPT_FRAGMENTS:
        assert frag not in text, f"forbidden fragment {frag!r} in exchange-readonly-delegates.ps1"
    assert "Connect-ExchangeOnline" in text
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        assert "-ConnectionUri" not in stripped
        assert "UseDeviceCode" not in stripped


def test_n13_recipient_not_found_uses_error_category_not_message():
    """N13: only ObjectNotFound / ManagementObjectNotFound count as missing trustees."""
    text = EXCHANGE_SCRIPT.read_text(encoding="utf-8")
    assert "couldn't be found|not found|does not exist" not in text
    assert "ObjectNotFound" in text
    assert "ManagementObjectNotFound" in text
    assert "Test-RecipientNotFound -ErrorRecord" in text


@needs_pwsh
def test_n13_recipient_not_found_rejects_message_only_errors(tmp_path):
    """A 'not found' message with a non-ObjectNotFound category must fail closed."""
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        $src = Get-Content -LiteralPath '{EXCHANGE_SCRIPT.as_posix()}' -Raw
        if ($src -notmatch '(?ms)^function Test-RecipientNotFound \\{{.*?^\\}}') {{
            throw 'Test-RecipientNotFound not found'
        }}
        Invoke-Expression $Matches[0]

        $notFoundEx = [System.Management.Automation.ItemNotFoundException]::new(
            "The operation couldn't be found because of throttling"
        )
        $objectNotFound = [System.Management.Automation.ErrorRecord]::new(
            $notFoundEx,
            'ManagementObjectNotFoundException',
            [System.Management.Automation.ErrorCategory]::ObjectNotFound,
            'trustee'
        )
        $throttled = [System.Management.Automation.ErrorRecord]::new(
            $notFoundEx,
            'ExchangeThrottling',
            [System.Management.Automation.ErrorCategory]::ResourceUnavailable,
            'trustee'
        )
        $messageOnly = [System.Management.Automation.ErrorRecord]::new(
            [System.Exception]::new('recipient not found: trustee'),
            'RestApiError',
            [System.Management.Automation.ErrorCategory]::InvalidOperation,
            'trustee'
        )
        if (-not (Test-RecipientNotFound -ErrorRecord $objectNotFound)) {{
            throw 'ObjectNotFound must match'
        }}
        if (Test-RecipientNotFound -ErrorRecord $throttled) {{
            throw 'throttling must not match'
        }}
        if (Test-RecipientNotFound -ErrorRecord $messageOnly) {{
            throw 'message-only not found must not match'
        }}
        if (Test-RecipientNotFound -ErrorRecord $null) {{
            throw 'null must not match'
        }}
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


@needs_pwsh
def test_grant_script_parses():
    code = (
        "$e = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{GRANT_SCRIPT.as_posix()}', [ref]$null, [ref]$e); "
        "if ($e) { $e | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    r = subprocess.run([PWSH, "-NoProfile", "-Command", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_grant_script_refuses_non_browser_hosts():
    text = GRANT_SCRIPT.read_text(encoding="utf-8")
    assert "WSL" in text
    assert "Cloud Shell" in text
    assert "UserInteractive" in text
    assert "UseDeviceCode" not in text
    assert "Assert-InteractiveAdminHost" in text
    assert "Assert-ExchangeInteractiveBrowserSignIn" in text
    assert "Get-ConnectionInformation" in text
    assert "Connect-ExchangeOnline -ShowBanner:$false" in text
    assert "never passes -Device" in text
    assert "cannot tell a device-code user session from a browser session" in text
    assert "EnableOrganizationCustomization" in text
    assert "IsDehydrated" in text
    assert "StripCustomRoleEntries" in text
    assert 'Remove-ManagementRoleEntry -Identity "$RoleName\\$($_.Name)"' in text
    assert re.search(r"New-RoleGroup[^\n]*-Id\b", text) is None
    assert "Test-RefusedTokenCredentialType" in text
    assert "macOS" in text or "Mac" in text
    assert "Linux" in text
    assert "^(?i)(y|yes)$" in text
    assert "^(?i)y|yes$" not in text


def test_grant_script_enforces_exact_role_group_and_sp_assignments():
    text = GRANT_SCRIPT.read_text(encoding="utf-8")
    assert "Compare-Object" in text
    assert "Get-ManagementRoleAssignment" in text
    assert "ErrorAction Stop" in text
    assert "View-Only Recipients" in text
    assert "exactly View-Only Recipients" in text


def test_exchange_script_uses_typed_mailbox_array_and_safe_index():
    text = EXCHANGE_SCRIPT.read_text(encoding="utf-8")
    assert ".ToArray()" in text
    assert "Register-SmtpIndexKey" in text
    assert "AccessControlType" in text
    assert "$indexProps = @('PrimarySmtpAddress', 'UserPrincipalName', 'Guid', 'ExternalDirectoryObjectId', 'DistinguishedName')" in text
    assert "'Alias'" not in text.split("$indexProps", 1)[1].splitlines()[0]
    assert "Get-EXORecipientPermission -Identity" in text
    assert "Get-EXORecipientPermission -ResultSize Unlimited" not in text
    assert "Get-EXORecipientPermission -Identity $lookupId -ResultSize Unlimited" in text
    assert "Get-EXORecipient -Identity $raw -Properties PrimarySmtpAddress, ExternalDirectoryObjectId" in text
    assert "Get-TrusteeLookupIdentity" in text
    assert "Get-EXORecipientPermission failed for in-scope mailbox" in text
    assert "Trustee '$raw' is not a unique SMTP, object id, or distinguished name" not in text


def test_exchange_scripts_never_pass_upn_to_get_exorecipient_properties():
    """Live EXO rejects UserPrincipalName in Get-EXORecipient -Properties (InvalidProperties)."""
    for path in (EXCHANGE_SCRIPT, MANUAL_SCRIPT):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(
            r"Get-EXORecipient\b[^\n]*-Properties\s+([^\n]+)",
            text,
            flags=re.IGNORECASE,
        ):
            props = match.group(1)
            assert "UserPrincipalName" not in props, (
                f"{path.name} must not pass UserPrincipalName to Get-EXORecipient -Properties: {match.group(0)}"
            )
        assert "Get-EXORecipient -Identity $raw -Properties PrimarySmtpAddress, ExternalDirectoryObjectId" in text
        assert "UserPrincipalName" not in text.split("Get-EXORecipient -Identity $raw -Properties", 1)[1].splitlines()[0]


def test_fetch_delegates_subprocess_argv_only(monkeypatch, tmp_path):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    monkeypatch.setenv("M365_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("M365_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    pem = tmp_path / "m365.pem"
    pem.write_text(
        textwrap.dedent(
            """\
            -----BEGIN RSA PRIVATE KEY-----
            MIIEowIBAAKCAQEA0Z3VS5JJcds3xfn/ygWyF8PbnGy0AHB7MbhygQKBgQCdc
            invalid-for-test
            -----END RSA PRIVATE KEY-----
            -----BEGIN CERTIFICATE-----
            invalid
            -----END CERTIFICATE-----
            """
        )
    )
    monkeypatch.setenv("M365_CLIENT_CERT_PATH", str(pem))
    monkeypatch.setenv("PWSH", "/bin/pwsh")
    captured = {}

    monkeypatch.setattr(shutil, "which", lambda name: "/bin/pwsh" if name == "pwsh" else None)
    monkeypatch.setattr(
        exchange_fetch,
        "_resolve_cert_path",
        lambda s: (str(tmp_path / "x.pfx"), exo.CERT_PASSWORD_ENV, "pw"),
    )

    class _Proc:
        pid = 999
        returncode = 1

        def communicate(self, timeout=None):
            return ("", "fail")

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["shell"] = kwargs.get("shell")
        captured["start_new_session"] = kwargs.get("start_new_session")
        return _Proc()

    monkeypatch.setattr(exo.subprocess, "Popen", fake_popen)
    with pytest.raises(exo.ExchangeSyncError):
        exo.fetch_delegates()
    assert captured.get("shell") is False
    assert captured["argv"][0] == "/bin/pwsh"
    assert "-File" in captured["argv"]
    assert "-Command" not in captured["argv"]
    assert "example.onmicrosoft.com" in captured["argv"]
    for arg in captured["argv"]:
        low = str(arg).lower()
        if low in ("-certificatepasswordenv", exo.CERT_PASSWORD_ENV.lower()):
            continue
        assert "password" not in low


def test_fetch_rejects_bad_organization(monkeypatch, tmp_path):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "https://evil.example")
    monkeypatch.setenv("M365_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("M365_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    pem = tmp_path / "cert.pem"
    pem.write_bytes(b"x")
    monkeypatch.setenv("M365_CLIENT_CERT_PATH", str(pem))
    monkeypatch.setattr(shutil, "which", lambda _: "/bin/pwsh")
    with pytest.raises(exo.ExchangeSyncError) as exc:
        exo.fetch_delegates()
    assert exc.value.status == "unavailable"


def test_apply_delegate_snapshot_fail_closed(client, admin_env):
    from app import models, services
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            source="m365",
            external_id="b1",
        )
        db.add(board)
        db.commit()
        bad = {"ok": False, "errors": ["nope"], "mailboxes": []}
        with pytest.raises(exo.ExchangeSyncError):
            exo.apply_delegate_snapshot(db, org, bad)
    finally:
        db.close()


def test_apply_shared_mailbox_and_user_mailbox_delegates(client, admin_env):
    from app import models, services
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board_ext = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        ceo_ext = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        shared = models.Employee(
            organization_id=org.id, email="board@example.com", active=True, is_shared_mailbox=True,
            source="m365", external_id=board_ext,
        )
        user = models.Employee(
            organization_id=org.id, email="ceo@example.com", active=True, is_shared_mailbox=False,
            source="m365", external_id=ceo_ext,
        )
        delegate = models.Employee(
            organization_id=org.id, email="ea@example.com", active=True, source="m365", external_id="eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
        )
        db.add_all([shared, user, delegate])
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": board_ext,
                    "recipient_type": "SharedMailbox",
                    "delegates": ["ea@example.com"],
                },
                {
                    "smtp": "ceo@example.com",
                    "external_id": ceo_ext,
                    "recipient_type": "UserMailbox",
                    "delegates": ["ea@example.com"],
                },
            ],
        }
        exo.apply_delegate_snapshot(db, org, payload)
        db.commit()
        db.refresh(user)
        assert user.is_shared_mailbox is False
        board_d = services.list_shared_mailbox_delegates(db, org, shared)
        ceo_d = services.list_shared_mailbox_delegates(db, org, user)
        assert [d.email for d in board_d] == [delegate.email]
        assert [d.email for d in ceo_d] == [delegate.email]
    finally:
        db.close()


def test_resolve_cert_path_accepts_combined_pem(tmp_path):
    from cryptography.hazmat.primitives import serialization

    from tests.directory_fixtures import key_pem, make_key, self_signed_cert

    key = make_key()
    cert = self_signed_cert(key)
    pem = key_pem(key) + cert.public_bytes(serialization.Encoding.PEM)
    path = tmp_path / "m365.pem"
    path.write_bytes(pem)
    from app.config import Settings

    settings = Settings(
        _env_file=None,
        m365_client_cert_path=str(path),
        m365_exchange_delegate_sync=True,
        m365_exchange_organization="example.onmicrosoft.com",
        m365_tenant_id="11111111-1111-1111-1111-111111111111",
        m365_client_id="22222222-2222-2222-2222-222222222222",
    )
    pfx_path, env_name, _pw = exo._resolve_cert_path(settings)
    try:
        assert Path(pfx_path).is_file()
        assert env_name == exo.CERT_PASSWORD_ENV
        assert Path(pfx_path).stat().st_mode & 0o777 == 0o600
    finally:
        Path(pfx_path).unlink(missing_ok=True)


def test_apply_delegate_snapshot_rolls_back_partial(client, admin_env, monkeypatch):
    from app import models, services
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board_ext = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        ceo_ext = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        shared = models.Employee(
            organization_id=org.id, email="board@example.com", active=True, is_shared_mailbox=True,
            source="m365", external_id=board_ext,
        )
        user = models.Employee(
            organization_id=org.id, email="ceo@example.com", active=True, is_shared_mailbox=False,
            source="m365", external_id=ceo_ext,
        )
        delegate = models.Employee(
            organization_id=org.id, email="ea@example.com", active=True, source="m365", external_id="eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
        )
        db.add_all([shared, user, delegate])
        db.commit()
        services.replace_shared_mailbox_delegates(db, org, shared, [])
        db.commit()

        calls = {"n": 0}
        real = services.replace_shared_mailbox_delegates

        def flaky(db_s, org_s, emp, ids):
            calls["n"] += 1
            if calls["n"] == 2:
                raise ValueError("boom")
            return real(db_s, org_s, emp, ids)

        monkeypatch.setattr(services, "replace_shared_mailbox_delegates", flaky)
        monkeypatch.setattr(exo.services, "replace_shared_mailbox_delegates", flaky)
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": board_ext,
                    "recipient_type": "SharedMailbox",
                    "delegates": ["ea@example.com"],
                },
                {
                    "smtp": "ceo@example.com",
                    "external_id": ceo_ext,
                    "recipient_type": "UserMailbox",
                    "delegates": ["ea@example.com"],
                },
            ],
        }
        with pytest.raises(exo.ExchangeSyncError):
            exo.apply_delegate_snapshot(db, org, payload)
        db.rollback()
        board_d = services.list_shared_mailbox_delegates(db, org, shared)
        ceo_d = services.list_shared_mailbox_delegates(db, org, user)
        assert board_d == []
        assert ceo_d == []
    finally:
        db.close()


def test_fetch_rejects_string_ok_and_missing_delegates(monkeypatch, tmp_path):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    monkeypatch.setenv("M365_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("M365_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    pem = tmp_path / "m365.pem"
    pem.write_bytes(b"placeholder")
    monkeypatch.setenv("M365_CLIENT_CERT_PATH", str(pem))

    def popen_factory(stdout: str, exit_code: int = 0):
        class _P:
            pid = 1
            returncode = exit_code

            def communicate(self, timeout=None):
                return (stdout, "")

        return lambda argv, **kwargs: _P()

    monkeypatch.setattr(shutil, "which", lambda _: "/bin/pwsh")
    monkeypatch.setattr(exchange_fetch, "_resolve_cert_path", lambda s: ("/tmp/fake.pfx", exo.CERT_PASSWORD_ENV, "x"))
    out_bad = json.dumps(
        {
            "ok": "true",
            "errors": [],
            "mailboxes": [{"smtp": "a@example.com", "recipient_type": "SharedMailbox", "delegates": []}],
        }
    )
    monkeypatch.setattr(exo.subprocess, "Popen", popen_factory(out_bad))
    with pytest.raises(exo.ExchangeSyncError):
        exo.fetch_delegates()

    out_missing = json.dumps(
        {"ok": True, "errors": [], "mailboxes": [{"smtp": "a@example.com", "recipient_type": "SharedMailbox"}]}
    )
    monkeypatch.setattr(exo.subprocess, "Popen", popen_factory(out_missing))
    with pytest.raises(exo.ExchangeSyncError):
        exo.fetch_delegates()


def test_apply_delegate_snapshot_missing_delegates_key(client, admin_env):
    from app import models
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            source="m365",
            external_id="b1",
        )
        db.add(board)
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "mailboxes": [{"smtp": "board@example.com", "recipient_type": "SharedMailbox"}],
        }
        with pytest.raises(exo.ExchangeSyncError):
            exo.apply_delegate_snapshot(db, org, payload)
    finally:
        db.close()


def test_apply_delegate_snapshot_sets_shared_flags_before_delegate_checks(client, admin_env):
    """M2: Exchange SharedMailbox row must be flagged before delegate resolution skips it."""
    from app import models, services
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board_ext = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        ceo_ext = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        board = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=False,
            source="m365",
            external_id=board_ext,
        )
        ceo = models.Employee(
            organization_id=org.id,
            email="ceo@example.com",
            active=True,
            is_shared_mailbox=False,
            source="m365",
            external_id=ceo_ext,
        )
        db.add_all([board, ceo])
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": board_ext,
                    "recipient_type": "SharedMailbox",
                    "delegates": [],
                },
                {
                    "smtp": "ceo@example.com",
                    "external_id": ceo_ext,
                    "recipient_type": "UserMailbox",
                    "delegates": ["board@example.com"],
                },
            ],
        }
        exo.apply_delegate_snapshot(db, org, payload)
        db.commit()
        db.refresh(board)
        db.refresh(ceo)
        assert board.is_shared_mailbox is True
        assert services.list_shared_mailbox_delegates(db, org, ceo) == []
    finally:
        db.close()


def test_apply_user_mailbox_does_not_clear_exclude_shared_badge(client, admin_env):
    from app import models
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        org = db.query(models.Organization).first()
        ceo_ext = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        ceo = models.Employee(
            organization_id=org.id,
            email="ceo@example.com",
            active=True,
            is_shared_mailbox=True,
            shared_mailbox_sync="exclude",
            shared_mailbox_flag_source="sync",
            source="m365",
            external_id=ceo_ext,
        )
        db.add(ceo)
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "ceo@example.com",
                    "external_id": ceo_ext,
                    "recipient_type": "UserMailbox",
                    "delegates": [],
                },
            ],
        }
        exo.apply_delegate_snapshot(db, org, payload)
        db.commit()
        db.refresh(ceo)
        assert ceo.is_shared_mailbox is True
        assert ceo.shared_mailbox_sync == "exclude"
    finally:
        db.close()


def test_run_exchange_delegate_step_commits_before_fetch(monkeypatch):
    from unittest.mock import MagicMock

    db = MagicMock()
    org = MagicMock()
    lease = MagicMock()
    order: list[str] = []

    monkeypatch.setattr(
        exo,
        "status",
        lambda **k: exo.ExchangeStatus(
            state="unavailable",
            enabled=True,
            configured=True,
            missing=(),
            reason="",
            organization="example.onmicrosoft.com",
        ),
    )
    monkeypatch.setattr(exo.leases, "assert_held_in", lambda *a, **k: order.append("lease"))
    monkeypatch.setattr(
        exo,
        "fetch_delegates",
        lambda: (
            order.append("fetch"),
            {"ok": True, "errors": [], "mailboxes": [], "skipped_unknown_delegates": 0},
        )[1],
    )
    monkeypatch.setattr(exo, "_delegates_confirmed", lambda db: True)
    monkeypatch.setattr(exo, "_delegates_previewed", lambda db: False)
    monkeypatch.setattr(exo, "stored_preview_fingerprint", lambda db: "")
    monkeypatch.setattr(
        exo,
        "_meta_value",
        lambda db, key: "1" if key == exo.EXCHANGE_DELEGATES_CONFIRMED_KEY else "",
    )
    monkeypatch.setattr(
        exo,
        "plan_exchange_delegate_apply",
        lambda db, org, payload: ([], {"mailboxes": 0, "delegate_adds": 0, "delegate_removes": 0}, 0),
    )
    monkeypatch.setattr(exo, "_count_delegate_removals", lambda *a, **k: 0)
    db.query.return_value.filter.return_value.count.return_value = 0
    monkeypatch.setattr(exo, "apply_delegate_snapshot", lambda *a, **k: 0)
    db.commit.side_effect = lambda: order.append("commit")

    status, _skipped, _err = exo.run_exchange_delegate_step(db, org, lease, lease_ttl=300)
    assert status == "connected"
    assert order.index("commit") < order.index("fetch")


def test_fetch_ok_false_raises_missing_permission(monkeypatch, tmp_path):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    monkeypatch.setenv("M365_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("M365_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    pem = tmp_path / "m365.pem"
    pem.write_bytes(b"placeholder")
    monkeypatch.setenv("M365_CLIENT_CERT_PATH", str(pem))

    out = json.dumps({"ok": False, "errors": ["Access is denied"], "mailboxes": []})

    class _P:
        pid = 1
        returncode = 1

        def communicate(self, timeout=None):
            return (out, "Access is denied")

    monkeypatch.setattr(shutil, "which", lambda _: "/bin/pwsh")
    monkeypatch.setattr(exchange_fetch, "_resolve_cert_path", lambda s: ("/tmp/fake.pfx", exo.CERT_PASSWORD_ENV, "x"))
    monkeypatch.setattr(exo.subprocess, "Popen", lambda *a, **k: _P())
    with pytest.raises(exo.ExchangeSyncError) as exc:
        exo.fetch_delegates()
    assert exc.value.status == "missing_permission"


def test_fetch_ok_false_surfaces_json_errors_when_stderr_empty(monkeypatch, tmp_path):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    monkeypatch.setenv("M365_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("M365_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    pem = tmp_path / "m365.pem"
    pem.write_bytes(b"placeholder")
    monkeypatch.setenv("M365_CLIENT_CERT_PATH", str(pem))

    detail = "Get-EXORecipientPermission failed for in-scope mailbox 'board@example.com'"
    out = json.dumps({"ok": False, "errors": [detail], "mailboxes": []})

    class _P:
        pid = 1
        returncode = 1

        def communicate(self, timeout=None):
            return (out, "")

    monkeypatch.setattr(shutil, "which", lambda _: "/bin/pwsh")
    monkeypatch.setattr(exchange_fetch, "_resolve_cert_path", lambda s: ("/tmp/fake.pfx", exo.CERT_PASSWORD_ENV, "x"))
    monkeypatch.setattr(exo.subprocess, "Popen", lambda *a, **k: _P())
    with pytest.raises(exo.ExchangeSyncError) as exc:
        exo.fetch_delegates()
    assert exc.value.status == "unavailable"
    assert detail in str(exc.value)
    assert "Exchange script failed" not in str(exc.value)


@pytest.fixture()
def admin_env(monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", "admin-token-for-tests-0123456789abcdef")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


EXCHANGE_MOCK_AND_RUN = r"""
$ErrorActionPreference = 'Stop'
$global:ModuleStubs = $true

function global:Get-Module {{
    param([string[]]$Name, [switch]$ListAvailable)
    if ($ListAvailable -and 'ExchangeOnlineManagement' -in $Name) {{
        return @([pscustomobject]@{{ Name = 'ExchangeOnlineManagement' }})
    }}
    return @()
}}

function global:Import-Module {{ param([string[]]$Name) }}

function global:Connect-ExchangeOnline {{
    param($AppId, $Organization, $CertificateFilePath, $ShowBanner, $CertificatePassword)
}}

function global:Disconnect-ExchangeOnline {{
    param([switch]$Confirm)
}}

function global:Get-EXOMailbox {{
    param($ResultSize, $RecipientTypeDetails, $Properties)
  @(
    [pscustomobject]@{{
      PrimarySmtpAddress = 'board@example.com'
      UserPrincipalName = 'board@example.com'
      Name = 'Board'
      Alias = 'board'
      DisplayName = 'Board Mailbox'
      Guid = '11111111-1111-1111-1111-111111111111'
      ExternalDirectoryObjectId = 'aaaaaaaa-1111-2222-3333-444444444444'
      DistinguishedName = 'CN=Board,OU=x'
      RecipientTypeDetails = 'SharedMailbox'
      GrantSendOnBehalfTo = @('delegate@example.com')
    }},
    [pscustomobject]@{{
      PrimarySmtpAddress = 'ceo@example.com'
      UserPrincipalName = 'ceo@example.com'
      Name = 'Ceo'
      Alias = 'ceo'
      DisplayName = 'Casey Executive'
      Guid = '22222222-2222-2222-2222-222222222222'
      ExternalDirectoryObjectId = 'bbbbbbbb-1111-2222-3333-444444444444'
      DistinguishedName = 'CN=Ceo,OU=x'
      RecipientTypeDetails = 'UserMailbox'
      GrantSendOnBehalfTo = @()
    }}
  )
}}

function global:Get-EXORecipientPermission {{
    param($Identity, $ResultSize)
    if ($PSBoundParameters.ContainsKey('ResultSize') -and -not $PSBoundParameters.ContainsKey('Identity')) {{
        throw 'worker must query Send As per mailbox Identity, not ResultSize Unlimited'
    }}
    $key = [string]$Identity
    $rows = @{{
        'aaaaaaaa-1111-2222-3333-444444444444' = @(
            [pscustomobject]@{{
                Identity = 'board@example.com'
                Trustee = 'NT AUTHORITY\SELF'
                AccessRights = @('SendAs')
                AccessControlType = 'Allow'
            }},
            [pscustomobject]@{{
                Identity = 'board@example.com'
                Trustee = 'delegate@example.com'
                AccessRights = @('SendAs')
                AccessControlType = 'Allow'
            }},
            [pscustomobject]@{{
                Identity = 'board@example.com'
                Trustee = 'denied@example.com'
                AccessRights = @('SendAs')
                AccessControlType = 'Deny'
            }}
        )
        'bbbbbbbb-1111-2222-3333-444444444444' = @(
            [pscustomobject]@{{
                Identity = 'ceo@example.com'
                Trustee = 'delegate@example.com'
                AccessRights = @('SendAs')
                AccessControlType = 'Allow'
            }}
        )
        'board@example.com' = @(
            [pscustomobject]@{{
                Identity = 'board@example.com'
                Trustee = 'delegate@example.com'
                AccessRights = @('SendAs')
                AccessControlType = 'Allow'
            }}
        )
        'ceo@example.com' = @(
            [pscustomobject]@{{
                Identity = 'ceo@example.com'
                Trustee = 'delegate@example.com'
                AccessRights = @('SendAs')
                AccessControlType = 'Allow'
            }}
        )
    }}
    if ($rows.ContainsKey($key)) {{ return $rows[$key] }}
    return @()
}}

function global:Get-EXORecipient {{
    param([string]$Identity, $Properties)
    if ($Identity -eq 'delegate@example.com') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'delegate@example.com'; UserPrincipalName = 'delegate@example.com' }}
    }}
    throw "not found: $Identity"
}}

$certPath = Join-Path ([System.IO.Path]::GetTempPath()) ("signops-exo-test-" + [guid]::NewGuid() + '.cer')
Set-Content -LiteralPath $certPath -Value 'stub' -NoNewline
$jsonLine = $null
$exitCode = 0
try {{
    $jsonLine = & '__EXCHANGE_SCRIPT__' `
        -AppId '11111111-1111-1111-1111-111111111111' `
        -Organization 'example.onmicrosoft.com' `
        -CertificateFilePath $certPath 2>&1 |
        Where-Object {{ $_ -match '^\{{' }} |
        Select-Object -Last 1
    if ($null -ne $LASTEXITCODE -and $LASTEXITCODE -ne 0) {{ $exitCode = $LASTEXITCODE }}
}} catch {{
    $exitCode = 1
    $jsonLine = $_.Exception.Message
}} finally {{
    Remove-Item -LiteralPath $certPath -Force -ErrorAction SilentlyContinue
}}
@{{ exitCode = $exitCode; json = $jsonLine }} | ConvertTo-Json -Compress
"""


def _pwsh_file(code: str, tmp_path: Path) -> subprocess.CompletedProcess:
    path = tmp_path / "run.ps1"
    path.write_text(code, encoding="utf-8")
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(path)],
        capture_output=True,
        text=True,
        timeout=120,
    )


def _expand_ps_template(template: str) -> str:
    """Unescape ``{{`` / ``}}`` placeholders and inject the script path (no str.format)."""
    code = template.replace("{{", "{").replace("}}", "}")
    return code.replace("__EXCHANGE_SCRIPT__", EXCHANGE_SCRIPT.as_posix())


def _exchange_mock_runner(template: str) -> str:
    return _expand_ps_template(template)


@needs_pwsh
def test_exchange_readonly_script_mock_success(tmp_path):
    runner = _exchange_mock_runner(EXCHANGE_MOCK_AND_RUN)
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["exitCode"] == 0, data
    payload = json.loads(data["json"])
    assert payload["ok"] is True
    assert payload["errors"] == []
    assert len(payload["mailboxes"]) == 2
    by_smtp = {mb["smtp"]: mb for mb in payload["mailboxes"]}
    assert "delegate@example.com" in by_smtp["board@example.com"]["delegates"]
    assert "denied@example.com" not in by_smtp["board@example.com"]["delegates"]
    assert "delegate@example.com" in by_smtp["ceo@example.com"]["delegates"]
    assert by_smtp["ceo@example.com"]["recipient_type"] == "UserMailbox"


@needs_pwsh
def test_exchange_readonly_script_fails_on_zero_permissions(tmp_path):
    import re

    base = _expand_ps_template(EXCHANGE_MOCK_AND_RUN)
    runner = re.sub(
        r"function global:Get-EXORecipientPermission \{.*?^\}",
        "function global:Get-EXORecipientPermission { param($Identity, $ResultSize) @() }",
        base,
        count=1,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert "param($Identity, $ResultSize) @()" in runner
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["exitCode"] != 0
    payload = json.loads(data["json"])
    assert payload["ok"] is False


@needs_pwsh
def test_exchange_readonly_script_ignores_system_recipient_rows(tmp_path):
    """System ExchangeOnline-* Identities must not fail R4 or the run when unused."""
    import re

    base = _expand_ps_template(EXCHANGE_MOCK_AND_RUN)
    # Unlimited dump returning system rows must not be used; per-mailbox stubs already
    # omit them. Add a poisoned unlimited-only path that would fail if called.
    assert "ResultSize Unlimited" not in EXCHANGE_SCRIPT.read_text(encoding="utf-8") or (
        "Get-EXORecipientPermission -ResultSize Unlimited" not in EXCHANGE_SCRIPT.read_text(encoding="utf-8")
    )
    runner = re.sub(
        r"function global:Get-EXORecipientPermission \{.*?^\}",
        textwrap.dedent(
            """\
            function global:Get-EXORecipientPermission {
                param($Identity, $ResultSize)
                if ($PSBoundParameters.ContainsKey('ResultSize') -and -not $PSBoundParameters.ContainsKey('Identity')) {
                    return @(
                        [pscustomobject]@{
                            Identity = 'ExchangeOnline-11111111-1111-1111-1111-111111111111'
                            Trustee = 'ExchangeOnlineDeskless-22222222-2222-2222-2222-222222222222'
                            AccessRights = @('SendAs')
                            AccessControlType = 'Allow'
                        }
                    )
                }
                $key = [string]$Identity
                if ($key -eq 'aaaaaaaa-1111-2222-3333-444444444444' -or $key -eq 'board@example.com') {
                    return @(
                        [pscustomobject]@{
                            Identity = 'board@example.com'
                            Trustee = 'delegate@example.com'
                            AccessRights = @('SendAs')
                            AccessControlType = 'Allow'
                        }
                    )
                }
                if ($key -eq 'bbbbbbbb-1111-2222-3333-444444444444' -or $key -eq 'ceo@example.com') {
                    return @(
                        [pscustomobject]@{
                            Identity = 'ceo@example.com'
                            Trustee = 'delegate@example.com'
                            AccessRights = @('SendAs')
                            AccessControlType = 'Allow'
                        }
                    )
                }
                return @()
            }
            """
        ),
        base,
        count=1,
        flags=re.MULTILINE | re.DOTALL,
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["exitCode"] == 0, data
    payload = json.loads(data["json"])
    assert payload["ok"] is True
    assert payload["errors"] == []
    assert not any("ExchangeOnline" in err for err in payload["errors"])
    assert not any("refusing to guess" in err.lower() for err in payload["errors"])


@needs_pwsh
def test_r4_worker_resolves_unique_display_name_send_on_behalf(tmp_path):
    """Live GrantSendOnBehalfTo often returns names; unique Get-EXORecipient is accepted."""
    base = _expand_ps_template(EXCHANGE_MOCK_AND_RUN)
    runner = base.replace(
        "GrantSendOnBehalfTo = @('delegate@example.com')",
        "GrantSendOnBehalfTo = @('Support Test')",
    ).replace(
        """function global:Get-EXORecipient {
    param([string]$Identity, $Properties)
    if ($Identity -eq 'delegate@example.com') {
        return [pscustomobject]@{ PrimarySmtpAddress = 'delegate@example.com'; UserPrincipalName = 'delegate@example.com' }
    }
    throw "not found: $Identity"
}""",
        """function global:Get-EXORecipient {
    param([string]$Identity, $Properties)
    if ($Identity -eq 'delegate@example.com' -or $Identity -eq 'Support Test') {
        return [pscustomobject]@{ PrimarySmtpAddress = 'delegate@example.com'; UserPrincipalName = 'delegate@example.com'; DisplayName = 'Support Test'; Name = 'Support Test' }
    }
    throw "not found: $Identity"
}""",
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["exitCode"] == 0, data
    payload = json.loads(data["json"])
    assert payload["ok"] is True, payload
    by_smtp = {mb["smtp"]: mb for mb in payload["mailboxes"]}
    assert "delegate@example.com" in by_smtp["board@example.com"]["delegates"]
    board_perm_pairs = {
        (p["email"], p["permission"]) for p in by_smtp["board@example.com"]["permissions"]
    }
    # Same delegate may hold both rights; permissions lists every (delegate, right) pair.
    assert ("delegate@example.com", "Send As") in board_perm_pairs
    assert ("delegate@example.com", "Send on Behalf") in board_perm_pairs


@needs_pwsh
def test_worker_lists_both_send_as_and_send_on_behalf_for_same_delegate(tmp_path):
    """Regression: per-delegate dedupe must not drop Send on Behalf when Send As also exists."""
    base = _expand_ps_template(EXCHANGE_MOCK_AND_RUN)
    out = _pwsh_file(base, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["exitCode"] == 0, data
    payload = json.loads(data["json"])
    assert payload["ok"] is True, payload
    by_smtp = {mb["smtp"]: mb for mb in payload["mailboxes"]}
    board = by_smtp["board@example.com"]
    assert board["delegates"] == ["delegate@example.com"]
    pairs = [(p["email"], p["permission"]) for p in board["permissions"]]
    assert pairs.count(("delegate@example.com", "Send As")) == 1
    assert pairs.count(("delegate@example.com", "Send on Behalf")) == 1
    assert len(pairs) == 2


@needs_pwsh
def test_r4_worker_refuses_ambiguous_display_name_trustee(tmp_path):
    base = _expand_ps_template(EXCHANGE_MOCK_AND_RUN)
    runner = base.replace(
        "GrantSendOnBehalfTo = @('delegate@example.com')",
        "GrantSendOnBehalfTo = @('Alex Rivera')",
    ).replace(
        """function global:Get-EXORecipient {
    param([string]$Identity, $Properties)
    if ($Identity -eq 'delegate@example.com') {
        return [pscustomobject]@{ PrimarySmtpAddress = 'delegate@example.com'; UserPrincipalName = 'delegate@example.com' }
    }
    throw "not found: $Identity"
}""",
        """function global:Get-EXORecipient {
    param([string]$Identity, $Properties)
    if ($Identity -eq 'delegate@example.com') {
        return [pscustomobject]@{ PrimarySmtpAddress = 'delegate@example.com'; UserPrincipalName = 'delegate@example.com' }
    }
    if ($Identity -eq 'Alex Rivera') {
        return @(
            [pscustomobject]@{ PrimarySmtpAddress = 'alex1@example.com' },
            [pscustomobject]@{ PrimarySmtpAddress = 'alex2@example.com' }
        )
    }
    throw "not found: $Identity"
}""",
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    payload = json.loads(data["json"])
    assert payload["ok"] is False
    assert any("returned 2 recipient" in err.lower() for err in payload["errors"])
    assert any("refusing to guess" in err.lower() for err in payload["errors"])
    assert payload["mailboxes"] == []


@needs_pwsh
def test_r4_worker_resolves_unique_display_name_send_as_trustee(tmp_path):
    base = _expand_ps_template(EXCHANGE_MOCK_AND_RUN)
    runner = base.replace(
        "Trustee = 'delegate@example.com'",
        "Trustee = 'Support Test'",
        1,
    ).replace(
        "GrantSendOnBehalfTo = @('delegate@example.com')",
        "GrantSendOnBehalfTo = @()",
    ).replace(
        """function global:Get-EXORecipient {
    param([string]$Identity, $Properties)
    if ($Identity -eq 'delegate@example.com') {
        return [pscustomobject]@{ PrimarySmtpAddress = 'delegate@example.com'; UserPrincipalName = 'delegate@example.com' }
    }
    throw "not found: $Identity"
}""",
        """function global:Get-EXORecipient {
    param([string]$Identity, $Properties)
    if ($Identity -eq 'Support Test') {
        return [pscustomobject]@{ PrimarySmtpAddress = 'delegate@example.com'; UserPrincipalName = 'delegate@example.com'; DisplayName = 'Support Test'; Name = 'Support Test' }
    }
    throw "not found: $Identity"
}""",
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["exitCode"] == 0, data
    payload = json.loads(data["json"])
    assert payload["ok"] is True, payload
    by_smtp = {mb["smtp"]: mb for mb in payload["mailboxes"]}
    assert "delegate@example.com" in by_smtp["board@example.com"]["delegates"]


@needs_pwsh
def test_r6_worker_skips_missing_access_control_type(tmp_path):
    base = _expand_ps_template(EXCHANGE_MOCK_AND_RUN)
    runner = base.replace(
        """                Trustee = 'delegate@example.com'
                AccessRights = @('SendAs')
                AccessControlType = 'Allow'""",
        """                Trustee = 'delegate@example.com'
                AccessRights = @('SendAs')""",
        1,
    ).replace(
        "GrantSendOnBehalfTo = @('delegate@example.com')",
        "GrantSendOnBehalfTo = @()",
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    payload = json.loads(data["json"])
    assert payload["ok"] is True
    by_smtp = {mb["smtp"]: mb for mb in payload["mailboxes"]}
    assert "delegate@example.com" not in by_smtp["board@example.com"]["delegates"]
    # Other in-scope mailboxes still keep their Allow Send As rows.
    assert "delegate@example.com" in by_smtp["ceo@example.com"]["delegates"]


@needs_pwsh
def test_r8_grant_script_refuses_device_code_exchange_sign_in(tmp_path):
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        $src = Get-Content -LiteralPath '{GRANT_SCRIPT.as_posix()}' -Raw
        if ($src -notmatch '(?ms)^function Test-RefusedTokenCredentialType \\{{.*?^\\}}') {{
            throw 'Test-RefusedTokenCredentialType not found'
        }}
        Invoke-Expression $Matches[0]
        if ($src -notmatch '(?ms)^function Assert-ExchangeInteractiveBrowserSignIn \\{{.*?^\\}}') {{
            throw 'Assert-ExchangeInteractiveBrowserSignIn not found'
        }}
        Invoke-Expression $Matches[0]
        if ($src -match 'Connect-ExchangeOnline[^\\n]*-Device') {{
            throw 'grant script must not pass -Device'
        }}

        function global:Get-ConnectionInformation {{
            [pscustomobject]@{{
                State = 'Connected'
                TokenStatus = 'Active'
                CertificateAuthentication = $false
                TokenCredentialType = 'DeviceCode'
            }}
        }}
        $deviceFailed = $false
        try {{
            Assert-ExchangeInteractiveBrowserSignIn
        }} catch {{
            $deviceFailed = $true
            if ($_.Exception.Message -notmatch 'Device code|DeviceCode|not allowed') {{ throw }}
        }}
        if (-not $deviceFailed) {{ throw 'DeviceCode TokenCredentialType must be refused' }}

        function global:Get-ConnectionInformation {{
            [pscustomobject]@{{
                State = 'Connected'
                TokenStatus = 'Active'
                CertificateAuthentication = $false
                TokenCredentialType = 'AuthorizationCode'
            }}
        }}
        Assert-ExchangeInteractiveBrowserSignIn

        function global:Get-ConnectionInformation {{
            [pscustomobject]@{{
                State = 'Connected'
                TokenStatus = 'Active'
                CertificateAuthentication = $false
            }}
        }}
        Assert-ExchangeInteractiveBrowserSignIn
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


@needs_pwsh
def test_grant_script_graph_credential_type_allows_non_device(tmp_path):
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        $src = Get-Content -LiteralPath '{GRANT_SCRIPT.as_posix()}' -Raw
        if ($src -notmatch '(?ms)^function Test-RefusedTokenCredentialType \\{{.*?^\\}}') {{
            throw 'Test-RefusedTokenCredentialType not found'
        }}
        Invoke-Expression $Matches[0]
        if (Test-RefusedTokenCredentialType -Kind 'DeviceCode') {{ }} else {{ throw 'DeviceCode must refuse' }}
        if (Test-RefusedTokenCredentialType -Kind 'ClientSecret') {{ }} else {{ throw 'ClientSecret must refuse' }}
        if (Test-RefusedTokenCredentialType -Kind 'InteractiveBrowser') {{ throw 'InteractiveBrowser must allow' }}
        if (Test-RefusedTokenCredentialType -Kind 'AuthorizationCode') {{ throw 'AuthorizationCode must allow' }}
        if (Test-RefusedTokenCredentialType -Kind '') {{ throw 'empty must allow' }}
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


@needs_pwsh
def test_grant_script_remove_role_entry_uses_role_name_slash_cmdlet(tmp_path):
    text = GRANT_SCRIPT.read_text(encoding="utf-8")
    assert 'Remove-ManagementRoleEntry -Identity "$RoleName\\$($_.Name)"' in text
    assert 'Remove-ManagementRoleEntry -Identity "$($_.Identity)"' not in text
    assert "Enable-OrganizationCustomization" in text
    assert "-EnableOrganizationCustomization" in text