"""Issue #66 and PR #71 remaining Lows: preview detail, grant harness, lookup fail-closed."""

from __future__ import annotations

import json
import re
import textwrap

import pytest

import app.db as dbmod
from app import models
from app.config import get_settings
from app.providers import exchange_m365_readonly as exo
from tests.test_exchange_m365_readonly import (
    EXCHANGE_MOCK_AND_RUN,
    GRANT_SCRIPT,
    MANUAL_SCRIPT,
    _exchange_mock_runner,
    _pwsh_file,
    needs_pwsh,
)

@pytest.fixture()
def admin_env(monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", "admin-token-for-tests-0123456789abcdef")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _preview_env(monkeypatch):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()
    monkeypatch.setattr(exo.leases, "assert_held_in", lambda *a, **k: None)
    monkeypatch.setattr(
        exo,
        "status",
        lambda **k: exo.ExchangeStatus(
            state="preview",
            enabled=True,
            configured=True,
            missing=(),
            reason="",
            organization="example.onmicrosoft.com",
        ),
    )


def test_r9_preview_detail_includes_mailbox_and_delegate_emails(client, admin_env, monkeypatch):
    _preview_env(monkeypatch)

    def fetch():
        return {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "recipient_type": "SharedMailbox",
                    "delegates": ["alice@example.com"],
                }
            ],
        }

    monkeypatch.setattr(exo, "fetch_delegates", fetch)
    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        db.add_all(
            [
                models.Employee(
                    organization_id=org.id,
                    email="board@example.com",
                    active=True,
                    is_shared_mailbox=True,
                    source="m365",
                    external_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                ),
                models.Employee(
                    organization_id=org.id,
                    email="alice@example.com",
                    active=True,
                    source="m365",
                    external_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                ),
            ]
        )
        db.commit()
        for key in (
            exo.EXCHANGE_DELEGATES_CONFIRMED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEWED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY,
        ):
            row = db.get(models.AppMeta, key)
            if row:
                db.delete(row)
        db.commit()
        status, _skipped, err = exo.run_exchange_delegate_step(
            db, org, lease=type("L", (), {})(), lease_ttl=300
        )
        db.commit()
        assert status == "preview"
        assert err and "board@example.com" in err and "alice@example.com" in err
        events = (
            db.query(models.AuditEvent)
            .filter(models.AuditEvent.action == "exchange_delegate_preview")
            .all()
        )
        assert events
        assert "board@example.com" in events[-1].detail
        assert "alice@example.com" in events[-1].detail
        assert "add board@example.com <- alice@example.com" in events[-1].detail
    finally:
        db.close()
        get_settings.cache_clear()


def test_r9_preview_detail_truncates_with_more_suffix():
    preview = {"mailboxes": 40, "delegate_adds": 40, "delegate_removes": 0}
    adds = [
        {"mailbox_email": f"box{i:02d}@example.com", "delegate_email": f"user{i:02d}@example.com"}
        for i in range(40)
    ]
    detail = exo.format_exchange_preview_detail(preview, adds, [])
    assert len(detail) <= exo.PREVIEW_DETAIL_CAP
    assert "(+" in detail and "more)" in detail
    assert "box00@example.com" in detail


def test_l3_preview_counts_skipped_shared_mailbox_trustee(client, admin_env, monkeypatch):
    _preview_env(monkeypatch)

    def fetch():
        return {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "recipient_type": "SharedMailbox",
                    "delegates": ["other-shared@example.com"],
                }
            ],
        }

    monkeypatch.setattr(exo, "fetch_delegates", fetch)
    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        db.add_all(
            [
                models.Employee(
                    organization_id=org.id,
                    email="board@example.com",
                    active=True,
                    is_shared_mailbox=True,
                    source="m365",
                    external_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                ),
                models.Employee(
                    organization_id=org.id,
                    email="other-shared@example.com",
                    active=True,
                    is_shared_mailbox=True,
                    source="m365",
                    external_id="cccccccc-cccc-cccc-cccc-cccccccccccc",
                ),
            ]
        )
        db.commit()
        for key in (
            exo.EXCHANGE_DELEGATES_CONFIRMED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEWED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY,
        ):
            row = db.get(models.AppMeta, key)
            if row:
                db.delete(row)
        db.commit()
        status, skipped, _err = exo.run_exchange_delegate_step(
            db, org, lease=type("L", (), {})(), lease_ttl=300
        )
        db.commit()
        assert status == "preview"
        assert skipped >= 1
        body = exo.preview_exchange_delegate_changes(db, org, fetch())
        assert body["skipped_unknown_delegates"] >= 1
        assert body["adds"] == []
    finally:
        db.close()
        get_settings.cache_clear()


def _replace_exo_recipient(base: str, new_fn: str) -> str:
    start = base.index("function global:Get-EXORecipient {")
    end = base.index("$certPath =", start)
    return base[:start] + new_fn + "\n\n" + base[end:]


@needs_pwsh
def test_l1_worker_runtime_get_exorecipient_properties_omit_upn(tmp_path):
    """L1: runtime stub records -Properties; UserPrincipalName must not be requested."""
    base = _exchange_mock_runner(EXCHANGE_MOCK_AND_RUN).replace(
        "GrantSendOnBehalfTo = @('delegate@example.com')",
        "GrantSendOnBehalfTo = @('Support Test')",
    )
    runner = _replace_exo_recipient(
        base,
        textwrap.dedent(
            """\
            function global:Get-EXORecipient {
                param([string]$Identity, $Properties)
                $props = @($Properties)
                if ($props -contains 'UserPrincipalName') {
                    throw 'UserPrincipalName must not be passed to Get-EXORecipient -Properties'
                }
                if ($Identity -eq 'Support Test') {
                    return [pscustomobject]@{
                        PrimarySmtpAddress = 'delegate@example.com'
                        DisplayName = 'Support Test'
                        Name = 'Support Test'
                    }
                }
                throw "not found: $Identity"
            }
            """
        ),
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    payload = json.loads(data["json"])
    assert payload["ok"] is True, payload
    by_smtp = {mb["smtp"]: mb for mb in payload["mailboxes"]}
    assert "delegate@example.com" in by_smtp["board@example.com"]["delegates"]


@needs_pwsh
def test_l6_worker_name_object_not_found_fails_closed(tmp_path):
    base = _exchange_mock_runner(EXCHANGE_MOCK_AND_RUN).replace(
        "GrantSendOnBehalfTo = @('delegate@example.com')",
        "GrantSendOnBehalfTo = @('Missing Person')",
    )
    runner = _replace_exo_recipient(
        base,
        textwrap.dedent(
            """\
            function global:Get-EXORecipient {
                param([string]$Identity, $Properties)
                $ex = [System.Management.Automation.ItemNotFoundException]::new("missing $Identity")
                $rec = [System.Management.Automation.ErrorRecord]::new(
                    $ex,
                    'ManagementObjectNotFoundException',
                    [System.Management.Automation.ErrorCategory]::ObjectNotFound,
                    $Identity
                )
                throw $rec
            }
            """
        ),
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    payload = json.loads(data["json"])
    assert payload["ok"] is False
    assert any("not found" in err.lower() for err in payload["errors"])
    assert payload["mailboxes"] == []


@needs_pwsh
def test_l6_worker_dump_all_unique_recipient_fails_closed(tmp_path):
    """Tiny-org dump-all: one unrelated recipient must not resolve a missing name."""
    base = _exchange_mock_runner(EXCHANGE_MOCK_AND_RUN).replace(
        "GrantSendOnBehalfTo = @('delegate@example.com')",
        "GrantSendOnBehalfTo = @('Missing Person')",
    )
    runner = _replace_exo_recipient(
        base,
        textwrap.dedent(
            """\
            function global:Get-EXORecipient {
                param([string]$Identity, $Properties)
                return [pscustomobject]@{
                    PrimarySmtpAddress = 'only@example.com'
                    DisplayName = 'Only User'
                    Name = 'Only User'
                }
            }
            """
        ),
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    payload = json.loads(data["json"])
    assert payload["ok"] is False
    assert any("does not match" in err.lower() or "dump-all" in err.lower() for err in payload["errors"])
    assert payload["mailboxes"] == []


@needs_pwsh
def test_l6_manual_dump_all_unique_recipient_fails_closed(tmp_path):
    from tests.test_sync_m365_delegates import MOCK_AND_RUN, SCRIPT, _pwsh

    runner = MOCK_AND_RUN.replace(
        "GrantSendOnBehalfTo = @('ceo@example.com')",
        "GrantSendOnBehalfTo = @('Missing Person')",
    ).replace(
        """function global:Get-EXORecipient {{
    param([string]$Identity, $Properties)
    if ($Identity -eq 'Casey Executive' -or $Identity -eq 'Support Test') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ceo@example.com'; UserPrincipalName = 'ceo@example.com'; DisplayName = $Identity; Name = $Identity }}
    }}
    if ($Identity -eq 'ea@example.com') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ea@example.com'; UserPrincipalName = 'ea@example.com' }}
    }}
    throw "recipient not found: $Identity"
}}""",
        """function global:Get-EXORecipient {{
    param([string]$Identity, $Properties)
    return [pscustomobject]@{{
        PrimarySmtpAddress = 'only@example.com'
        DisplayName = 'Only User'
        Name = 'Only User'
    }}
}}""",
    )
    out = _pwsh(runner.format(script=SCRIPT.as_posix(), extra_args=""), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    assert data["error"] is not None
    assert "dump-all" in data["error"].lower() or "does not match" in data["error"].lower()
    assert not any(c["Method"].upper() == "PUT" for c in data["calls"])


def _extract_grant_functions(*names: str) -> str:
    src = GRANT_SCRIPT.read_text(encoding="utf-8")
    chunks = []
    for name in names:
        match = re.search(rf"(?ms)^function {name} \{{.*?^\}}", src)
        if not match:
            raise AssertionError(f"{name} not found")
        chunks.append(match.group(0))
    return "\n\n".join(chunks)


@needs_pwsh
def test_r12_grant_role_group_extra_roles_fail_closed(tmp_path):
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        {_extract_grant_functions("Assert-ExactRoleGroup")}
        $ok = [pscustomobject]@{{ Roles = @('View-Only Recipients', 'SignOps Get Recipient Permission') }}
        Assert-ExactRoleGroup -RoleGroup $ok -RoleGroupName 'SignOps Exchange Recipient Read' -CustomRoleName 'SignOps Get Recipient Permission'
        $extra = [pscustomobject]@{{ Roles = @('View-Only Recipients', 'SignOps Get Recipient Permission', 'Mail Recipients') }}
        $failed = $false
        try {{
            Assert-ExactRoleGroup -RoleGroup $extra -RoleGroupName 'SignOps Exchange Recipient Read' -CustomRoleName 'SignOps Get Recipient Permission'
        }} catch {{
            $failed = $true
            if ($_.Exception.Message -notmatch 'exactly View-Only Recipients') {{ throw }}
        }}
        if (-not $failed) {{ throw 'extra role group roles must fail closed' }}
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


@needs_pwsh
def test_r12_grant_sp_assignments_outside_role_group_fail_closed(tmp_path):
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        {_extract_grant_functions("Assert-ServicePrincipalReadOnlyAssignments")}
        function global:Get-ManagementRoleAssignment {{
            param($RoleAssignee)
            @(
                [pscustomobject]@{{ Role = 'View-Only Recipients' }},
                [pscustomobject]@{{ Role = 'Mail Recipients' }}
            )
        }}
        $sp = [pscustomobject]@{{ Identity = 'SignOps Exchange' }}
        $failed = $false
        try {{
            Assert-ServicePrincipalReadOnlyAssignments -ServicePrincipal $sp -CustomRoleName 'SignOps Get Recipient Permission' -RoleGroupName 'SignOps Exchange Recipient Read'
        }} catch {{
            $failed = $true
            if ($_.Exception.Message -notmatch 'outside') {{ throw }}
        }}
        if (-not $failed) {{ throw 'SP assignments outside the role group must fail closed' }}
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


@needs_pwsh
def test_l4_grant_new_role_group_omits_id(tmp_path):
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        {_extract_grant_functions("New-SignOpsExchangeRoleGroup")}
        $global:NewRoleGroupParams = $null
        function global:New-RoleGroup {{
            param($Name, $Roles, $Id)
            $global:NewRoleGroupParams = @{{ Name = $Name; Roles = @($Roles); BoundId = $PSBoundParameters.ContainsKey('Id') }}
        }}
        New-SignOpsExchangeRoleGroup -RoleGroupName 'SignOps Exchange Recipient Read' -CustomRoleName 'SignOps Get Recipient Permission'
        if ($null -eq $global:NewRoleGroupParams) {{ throw 'New-RoleGroup was not called' }}
        if ($global:NewRoleGroupParams.BoundId) {{ throw 'New-RoleGroup must not pass -Id' }}
        if ($global:NewRoleGroupParams.Roles -notcontains 'View-Only Recipients') {{ throw 'missing View-Only Recipients' }}
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


@needs_pwsh
def test_l4_grant_strip_custom_role_entries(tmp_path):
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        {_extract_grant_functions("Remove-ExtraManagementRoleEntries", "Assert-CustomRoleEntries")}
        $global:Entries = @(
            [pscustomobject]@{{ Name = 'Get-RecipientPermission' }},
            [pscustomobject]@{{ Name = 'Set-Mailbox' }}
        )
        $global:Removed = @()
        function global:Get-ManagementRoleEntry {{
            param($Identity)
            return $global:Entries
        }}
        function global:Remove-ManagementRoleEntry {{
            param($Identity, $Confirm)
            $global:Removed += $Identity
            $global:Entries = @($global:Entries | Where-Object {{ $_.Name -eq 'Get-RecipientPermission' }})
        }}
        Remove-ExtraManagementRoleEntries -RoleName 'SignOps Get Recipient Permission'
        Assert-CustomRoleEntries -RoleName 'SignOps Get Recipient Permission'
        if ($global:Removed -notcontains 'SignOps Get Recipient Permission\\Set-Mailbox') {{
            throw "strip must remove RoleName\\\\CmdletName, got $($global:Removed -join ',')"
        }}
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


@needs_pwsh
def test_l4_grant_dehydrated_org_requires_switch_or_enable(tmp_path):
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        {_extract_grant_functions("Confirm-OrRequireSwitch", "Ensure-OrganizationCustomization")}
        $EnableOrganizationCustomization = $false
        $global:Enabled = $false
        function global:Get-OrganizationConfig {{
            [pscustomobject]@{{ IsDehydrated = -not $global:Enabled }}
        }}
        function global:Enable-OrganizationCustomization {{
            $global:Enabled = $true
        }}
        function global:Start-Sleep {{ param($Seconds) }}
        $failed = $false
        try {{
            Confirm-OrRequireSwitch -Prompt 'Run Enable-OrganizationCustomization now? [y/N]' -RefuseMessage 'Organization is dehydrated. Re-run with -EnableOrganizationCustomization after reviewing that this one-time tenant prerequisite is acceptable, or confirm interactively.'
        }} catch {{
            $failed = $true
            if ($_.Exception.Message -notmatch 'dehydrated|NonInteractive|Read and Prompt') {{ throw }}
        }}
        if (-not $failed) {{ throw 'dehydrated org without switch must refuse' }}
        $EnableOrganizationCustomization = $true
        Ensure-OrganizationCustomization
        if (-not $global:Enabled) {{ throw 'Enable-OrganizationCustomization must run' }}
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


@needs_pwsh
def test_l4_grant_host_allow_and_refuse(tmp_path):
    harness = textwrap.dedent(
        f"""
        $ErrorActionPreference = 'Stop'
        {_extract_grant_functions(
            "Test-IsWindowsHost",
            "Test-IsMacHost",
            "Test-IsLinuxHost",
            "Test-IsWslHost",
            "Test-DesktopBrowserAvailable",
            "Assert-InteractiveAdminHost",
        )}
        $env:ACC_CLOUD = '1'
        $cloudFailed = $false
        try {{ Assert-InteractiveAdminHost }} catch {{
            $cloudFailed = $true
            if ($_.Exception.Message -notmatch 'Cloud Shell') {{ throw }}
        }}
        if (-not $cloudFailed) {{ throw 'Cloud Shell must be refused' }}
        Remove-Item Env:ACC_CLOUD -ErrorAction SilentlyContinue
        $env:DISPLAY = ':0'
        Assert-InteractiveAdminHost
        Write-Output 'ok'
        """
    )
    out = _pwsh_file(harness, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "ok" in out.stdout


def test_l1_manual_script_source_still_omits_upn_from_properties():
    text = MANUAL_SCRIPT.read_text(encoding="utf-8")
    assert "Get-EXORecipient -Identity $raw -Properties PrimarySmtpAddress, ExternalDirectoryObjectId" in text
    props_line = text.split("Get-EXORecipient -Identity $raw -Properties", 1)[1].splitlines()[0]
    assert "UserPrincipalName" not in props_line


def _worker_with_permission_identity(identity: str) -> str:
    return _exchange_mock_runner(EXCHANGE_MOCK_AND_RUN).replace(
        "Identity = 'board@example.com'",
        f"Identity = '{identity}'",
    )


@needs_pwsh
def test_worker_accepts_send_as_identity_display_name(tmp_path):
    """Live EXO may return Send As Identity as the mailbox display name."""
    out = _pwsh_file(_worker_with_permission_identity("Board Mailbox"), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["exitCode"] == 0, data
    payload = json.loads(data["json"])
    assert payload["ok"] is True, payload
    by_smtp = {mb["smtp"]: mb for mb in payload["mailboxes"]}
    assert "delegate@example.com" in by_smtp["board@example.com"]["delegates"]


@needs_pwsh
def test_worker_accepts_send_as_identity_canonical_onmicrosoft_path(tmp_path):
    """Live EXO may return Identity as example.onmicrosoft.com/<alias-or-name>."""
    out = _pwsh_file(_worker_with_permission_identity("example.onmicrosoft.com/board"), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["exitCode"] == 0, data
    payload = json.loads(data["json"])
    assert payload["ok"] is True, payload
    by_smtp = {mb["smtp"]: mb for mb in payload["mailboxes"]}
    assert "delegate@example.com" in by_smtp["board@example.com"]["delegates"]


@needs_pwsh
def test_worker_refuses_send_as_identity_of_another_mailbox(tmp_path):
    runner = _exchange_mock_runner(EXCHANGE_MOCK_AND_RUN).replace(
        """                Identity = 'board@example.com'
                Trustee = 'delegate@example.com'""",
        """                Identity = 'ceo@example.com'
                Trustee = 'delegate@example.com'""",
        1,
    )
    out = _pwsh_file(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads(out.stdout.strip().splitlines()[-1])
    payload = json.loads(data["json"])
    assert payload["ok"] is False
    assert any("dump-all" in err.lower() for err in payload["errors"])
    assert payload["mailboxes"] == []


@needs_pwsh
def test_l1_manual_runtime_get_exorecipient_properties_omit_upn(tmp_path):
    """L1: manual script runtime stub rejects UserPrincipalName in Get-EXORecipient -Properties."""
    from tests.test_sync_m365_delegates import MOCK_AND_RUN, SCRIPT, _pwsh

    runner = MOCK_AND_RUN.replace(
        "GrantSendOnBehalfTo = @('ceo@example.com')",
        "GrantSendOnBehalfTo = @('Support Test')",
    ).replace(
        """function global:Get-EXORecipient {{
    param([string]$Identity, $Properties)
    if ($Identity -eq 'Casey Executive' -or $Identity -eq 'Support Test') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ceo@example.com'; UserPrincipalName = 'ceo@example.com'; DisplayName = $Identity; Name = $Identity }}
    }}
    if ($Identity -eq 'ea@example.com') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ea@example.com'; UserPrincipalName = 'ea@example.com' }}
    }}
    throw "recipient not found: $Identity"
}}""",
        """function global:Get-EXORecipient {{
    param([string]$Identity, $Properties)
    $props = @($Properties)
    if ($props -contains 'UserPrincipalName') {{
        throw 'UserPrincipalName must not be passed to Get-EXORecipient -Properties'
    }}
    if ($Identity -eq 'Casey Executive' -or $Identity -eq 'Support Test') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ceo@example.com'; DisplayName = $Identity; Name = $Identity }}
    }}
    if ($Identity -eq 'ea@example.com') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ea@example.com' }}
    }}
    throw "recipient not found: $Identity"
}}""",
    )
    out = _pwsh(runner.format(script=SCRIPT.as_posix(), extra_args=""), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    assert data["error"] is None, data
    board_puts = [
        c
        for c in data["calls"]
        if c["Method"].upper() == "PUT" and c["Uri"].endswith("/api/employees/1/shared-mailbox-delegates")
    ]
    assert board_puts, data
    assert 2 in board_puts[0]["Body"]["delegate_ids"]
