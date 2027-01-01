"""Tests for scripts/sync-m365-delegates.ps1 (syntax + mocked WhatIf/apply). No Exchange calls."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "sync-m365-delegates.ps1"
PWSH = shutil.which("pwsh")
PWSH_SKIP_REASON = (
    "pwsh (PowerShell 7) is not installed: the PowerShell parser and mock-cmdlet "
    "tests did NOT run. Install pwsh or see .github/workflows/tests.yml."
)
needs_pwsh = pytest.mark.skipif(PWSH is None, reason=PWSH_SKIP_REASON)


def _pwsh(code: str, tmp_path: Path, name: str = "run.ps1") -> subprocess.CompletedProcess:
    path = tmp_path / name
    path.write_text(code, encoding="utf-8")
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(path)],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "SIGNOPS_ADMIN_TOKEN": "test-admin-token-not-a-secret-value-xxxx"},
    )


@needs_pwsh
def test_sync_m365_delegates_fails_closed_on_lookup_and_collision():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "Refusing to guess" in text
    assert "throw" in text
    assert "Test-RecipientNotFound" in text
    assert "ErrorCategory]::ObjectNotFound" in text
    assert "Refusing to treat this as no Send As" in text
    assert "Get-TrusteeLookupIdentity" in text
    assert "Test-UniqueTrusteeIdentity" not in text
    assert "not found|couldn.t be found|ManagementObjectNotFound" not in text


@needs_pwsh
def test_sync_m365_delegates_ps1_parses_in_pwsh():
    code = (
        "$e = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{SCRIPT.as_posix()}', [ref]$null, [ref]$e); "
        "if ($e) { $e | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    r = subprocess.run([PWSH, "-NoProfile", "-Command", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


MOCK_AND_RUN = r"""
$ErrorActionPreference = 'Stop'
$global:RestCalls = [System.Collections.ArrayList]::new()
$global:Connected = $false

function global:Connect-ExchangeOnline {{
    param([switch]$ShowBanner)
    $global:Connected = $true
}}

function global:Get-EXOMailbox {{
    param($ResultSize, $RecipientTypeDetails, $Properties)
    @(
        [pscustomobject]@{{
            PrimarySmtpAddress = 'board@example.com'
            UserPrincipalName = 'board@example.com'
            Alias = 'board'
            Name = 'Board'
            DisplayName = 'Board Mailbox'
            Identity = 'board@example.com'
            DistinguishedName = 'CN=Board,OU=x'
            Guid = '11111111-1111-1111-1111-111111111111'
            ExternalDirectoryObjectId = 'aaaaaaaa-1111-2222-3333-444444444444'
            RecipientTypeDetails = 'SharedMailbox'
            GrantSendOnBehalfTo = @('ceo@example.com')
        }},
        [pscustomobject]@{{
            PrimarySmtpAddress = 'ceo@example.com'
            UserPrincipalName = 'ceo@example.com'
            Alias = 'ceo'
            Name = 'Casey Executive'
            DisplayName = 'Casey Executive'
            Identity = 'ceo@example.com'
            DistinguishedName = 'CN=Casey,OU=x'
            Guid = '22222222-2222-2222-2222-222222222222'
            RecipientTypeDetails = 'UserMailbox'
            GrantSendOnBehalfTo = @('ea@example.com')
        }}
    )
}}

function global:Get-EXORecipientPermission {{
    param($ResultSize, $Identity)
    @(
        [pscustomobject]@{{
            Identity = 'board@example.com'
            Trustee = 'NT AUTHORITY\SELF'
            AccessRights = @('SendAs')
            AccessControlType = 'Allow'
        }},
        [pscustomobject]@{{
            Identity = 'board@example.com'
            Trustee = 'ceo@example.com'
            AccessRights = @('SendAs')
            AccessControlType = 'Allow'
        }},
        [pscustomobject]@{{
            Identity = 'ceo@example.com'
            Trustee = 'ea@example.com'
            AccessRights = @('SendAs')
            AccessControlType = 'Allow'
        }}
    )
}}

function global:Get-EXORecipient {{
    param([string]$Identity, $Properties)
    if ($Identity -eq 'Casey Executive' -or $Identity -eq 'Support Test') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ceo@example.com'; UserPrincipalName = 'ceo@example.com'; DisplayName = $Identity; Name = $Identity }}
    }}
    if ($Identity -eq 'ea@example.com') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ea@example.com'; UserPrincipalName = 'ea@example.com' }}
    }}
    throw "recipient not found: $Identity"
}}

function global:Invoke-RestMethod {{
    param($Method, $Uri, $Headers, $Body)
    if ($Headers.Authorization -match 'Bearer\s+\S+') {{
        # Token present; never echo it.
    }} else {{
        throw 'missing Authorization header'
    }}
    $parsed = $null
    if ($null -ne $Body -and $Body -is [string] -and $Body.Length -gt 0) {{
        $parsed = $Body | ConvertFrom-Json
    }}
    [void]$global:RestCalls.Add([pscustomobject]@{{
        Method = $Method; Uri = [string]$Uri; Body = $parsed
    }})
    if ($Uri -match '/api/employees/shared-mailbox$' -and $Method -eq 'POST') {{
        return [pscustomobject]@{{
            id = 9; email = $parsed.email; is_shared_mailbox = $true; external_id = $parsed.external_id
        }}
    }}
    if ($Uri -match '/api/employees$' -and $Method -eq 'GET') {{
        return @(
            [pscustomobject]@{{ id = 1; email = 'board@example.com'; is_shared_mailbox = $false }},
            [pscustomobject]@{{ id = 2; email = 'ceo@example.com'; is_shared_mailbox = $false }},
            [pscustomobject]@{{ id = 3; email = 'ea@example.com'; is_shared_mailbox = $false }}
        )
    }}
    if ($Uri -match '/api/employees/(\d+)/shared-mailbox-delegates$' -and $Method -eq 'GET') {{
        return [pscustomobject]@{{ shared_employee_id = [int]$Matches[1]; is_shared_mailbox = $false; delegates = @() }}
    }}
    if ($Uri -match '/api/employees/(\d+)$' -and $Method -eq 'PATCH') {{
        return [pscustomobject]@{{ id = [int]$Matches[1]; email = 'x'; is_shared_mailbox = $parsed.is_shared_mailbox }}
    }}
    if ($Uri -match '/api/employees/(\d+)/shared-mailbox-delegates$' -and $Method -eq 'PUT') {{
        $ids = @($parsed.delegate_ids)
        return [pscustomobject]@{{
            shared_employee_id = [int]$Matches[1]
            is_shared_mailbox = $false
            delegates = @($ids | ForEach-Object {{ [pscustomobject]@{{ employee_id = [int]$_; email = "id$_@x" }} }})
        }}
    }}
    throw "unexpected REST call $Method $Uri"
}}

$err = $null
try {{
    & '{script}' -SignOpsUrl 'http://127.0.0.1:8742' -SkipConnect {extra_args}
}} catch {{
    $err = $_.Exception.Message
}}
@{{
    error = $err
    connected = $global:Connected
    calls = @($global:RestCalls | ForEach-Object {{
        [pscustomobject]@{{ Method = $_.Method; Uri = $_.Uri; Body = $_.Body }}
    }})
}} | ConvertTo-Json -Depth 8 -Compress
"""


def _run_script(tmp_path: Path, extra_args: str) -> dict:
    runner = MOCK_AND_RUN.format(script=SCRIPT.as_posix(), extra_args=extra_args)
    out = _pwsh(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    lines = [ln for ln in out.stdout.strip().splitlines() if ln.strip()]
    assert lines, out.stdout + out.stderr
    return json.loads(lines[-1])


@needs_pwsh
def test_sync_m365_delegates_whatif_previews_without_mutating(tmp_path):
    data = _run_script(tmp_path, "-WhatIf")
    assert data["error"] is None, data
    assert data["connected"] is False
    methods = [c["Method"].upper() for c in data["calls"]]
    assert "GET" in methods
    assert "PATCH" not in methods
    assert "PUT" not in methods
    # GETs for employees + per-mailbox current delegates only.
    assert all(c["Method"].upper() == "GET" for c in data["calls"])


@needs_pwsh
def test_sync_m365_delegates_apply_patches_and_puts(tmp_path):
    data = _run_script(tmp_path, "")
    assert data["error"] is None, data
    assert data["connected"] is False
    methods = [c["Method"].upper() for c in data["calls"]]
    assert "PATCH" in methods
    assert "PUT" in methods
    patches = [c for c in data["calls"] if c["Method"].upper() == "PATCH"]
    puts = [c for c in data["calls"] if c["Method"].upper() == "PUT"]
    # board@ is SharedMailbox → is_shared_mailbox true; ceo@ UserMailbox stays false (no PATCH).
    assert any(
        c["Uri"].endswith("/api/employees/1") and c["Body"]["is_shared_mailbox"] is True
        for c in patches
    )
    assert not any(c["Uri"].endswith("/api/employees/2") for c in patches)
    board_put = next(c for c in puts if c["Uri"].endswith("/api/employees/1/shared-mailbox-delegates"))
    ceo_put = next(c for c in puts if c["Uri"].endswith("/api/employees/2/shared-mailbox-delegates"))
    assert sorted(board_put["Body"]["delegate_ids"]) == [2]  # ceo only
    assert sorted(ceo_put["Body"]["delegate_ids"]) == [3]  # ea


@needs_pwsh
def test_sync_m365_delegates_creates_missing_shared_mailbox(tmp_path):
    no_board = MOCK_AND_RUN.replace(
        "            [pscustomobject]@{{ id = 1; email = 'board@example.com'; is_shared_mailbox = $false }},\n",
        "",
    )
    runner = no_board.format(script=SCRIPT.as_posix(), extra_args="")
    out = _pwsh(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    assert data["error"] is None, data
    posts = [c for c in data["calls"] if c["Method"].upper() == "POST"]
    assert any("/api/employees/shared-mailbox" in c["Uri"] for c in posts)


@needs_pwsh
def test_sync_m365_delegates_skip_create_missing(tmp_path):
    data = _run_script(tmp_path, "-SkipCreateMissing")
    assert data["error"] is None, data
    assert not any(
        c["Method"].upper() == "POST" and "/api/employees/shared-mailbox" in c["Uri"]
        for c in data["calls"]
    )


@needs_pwsh
def test_sync_m365_delegates_refuses_empty_unlimited_send_as_dump(tmp_path):
    runner_base = MOCK_AND_RUN.format(script=SCRIPT.as_posix(), extra_args="")
    perm_fn = "function global:Get-EXORecipientPermission"
    start = runner_base.index(perm_fn)
    end = runner_base.index("function global:Get-EXORecipient {", start + len(perm_fn))
    runner = (
        runner_base[:start]
        + "function global:Get-EXORecipientPermission { param($ResultSize, $Identity) @() }\n\n"
        + runner_base[end:]
    )
    out = _pwsh(runner, tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    assert data["error"] is not None
    assert "Refusing to treat this as no Send As" in data["error"] or "no permission rows" in data["error"]
    assert not any(c["Method"].upper() == "PUT" for c in data["calls"])


@needs_pwsh
def test_sync_m365_delegates_rejects_non_local_http(tmp_path):
    wrapper = (
        "$ErrorActionPreference='Stop'\n"
        "function Connect-ExchangeOnline {}\n"
        "function Get-EXOMailbox { @() }\n"
        "function Get-EXORecipientPermission { @() }\n"
        "function Invoke-RestMethod { @() }\n"
        "try {\n"
        f"  & '{SCRIPT.as_posix()}' -SignOpsUrl 'http://signatures.example.com' -SkipConnect\n"
        "  exit 0\n"
        "} catch {\n"
        "  if ($_.Exception.Message -match 'https') { exit 2 }\n"
        "  Write-Output $_.Exception.Message; exit 1\n"
        "}\n"
    )
    r = _pwsh(wrapper, tmp_path, "urlcheck.ps1")
    assert r.returncode == 2, r.stdout + r.stderr


@needs_pwsh
def test_r2_manual_script_throttle_not_found_fails_closed(tmp_path):
    runner = MOCK_AND_RUN.replace(
        "GrantSendOnBehalfTo = @('ceo@example.com')",
        "GrantSendOnBehalfTo = @('CN=Casey,OU=missing')",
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
    $ex = [System.Exception]::new('The server is busy and the object was not found in cache')
    $rec = [System.Management.Automation.ErrorRecord]::new(
        $ex,
        'ExchangeThrottling',
        [System.Management.Automation.ErrorCategory]::ResourceUnavailable,
        $Identity
    )
    throw $rec
}}""",
    )
    out = _pwsh(runner.format(script=SCRIPT.as_posix(), extra_args=""), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    assert data["error"] is not None
    assert "not found" in data["error"].lower() or "busy" in data["error"].lower()
    assert not any(c["Method"].upper() == "PUT" for c in data["calls"])


@needs_pwsh
def test_r4_manual_script_resolves_unique_display_name_trustee(tmp_path):
    """L2: isolate Send on Behalf unique-name resolution; Send As must not carry the PUT."""
    runner = MOCK_AND_RUN.replace(
        "GrantSendOnBehalfTo = @('ceo@example.com')",
        "GrantSendOnBehalfTo = @('Support Test')",
    ).replace(
        """        [pscustomobject]@{{
            Identity = 'board@example.com'
            Trustee = 'ceo@example.com'
            AccessRights = @('SendAs')
            AccessControlType = 'Allow'
        }},
""",
        "",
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
    assert board_puts[0]["Body"]["delegate_ids"] == [2]


@needs_pwsh
def test_r4_manual_script_refuses_ambiguous_display_name_trustee(tmp_path):
    runner = MOCK_AND_RUN.replace(
        "GrantSendOnBehalfTo = @('ceo@example.com')",
        "GrantSendOnBehalfTo = @('Alex Rivera')",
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
    if ($Identity -eq 'Alex Rivera') {{
        return @(
            [pscustomobject]@{{ PrimarySmtpAddress = 'alex1@example.com' }},
            [pscustomobject]@{{ PrimarySmtpAddress = 'alex2@example.com' }}
        )
    }}
    if ($Identity -eq 'ea@example.com') {{
        return [pscustomobject]@{{ PrimarySmtpAddress = 'ea@example.com'; UserPrincipalName = 'ea@example.com' }}
    }}
    throw "recipient not found: $Identity"
}}""",
    )
    out = _pwsh(runner.format(script=SCRIPT.as_posix(), extra_args=""), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    assert data["error"] is not None
    assert "returned 2 recipient" in data["error"]
    assert "Refusing to guess" in data["error"]
    assert not any(c["Method"].upper() == "PUT" for c in data["calls"])


@needs_pwsh
def test_r6_manual_script_skips_missing_access_control_type(tmp_path):
    runner = MOCK_AND_RUN.replace(
        """            Trustee = 'ea@example.com'
            AccessRights = @('SendAs')
            AccessControlType = 'Allow'""",
        """            Trustee = 'ea@example.com'
            AccessRights = @('SendAs')""",
    ).replace(
        "GrantSendOnBehalfTo = @('ea@example.com')",
        "GrantSendOnBehalfTo = @()",
    )
    out = _pwsh(runner.format(script=SCRIPT.as_posix(), extra_args=""), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    assert data["error"] is None, data
    ceo_puts = [
        c
        for c in data["calls"]
        if c["Method"].upper() == "PUT" and c["Uri"].endswith("/api/employees/2/shared-mailbox-delegates")
    ]
    assert ceo_puts == [] or ceo_puts[0]["Body"]["delegate_ids"] == []


@needs_pwsh
def test_l1_manual_script_refuses_missing_access_control_type_wipe(tmp_path):
    runner = MOCK_AND_RUN.replace(
        "AccessControlType = 'Allow'\n",
        "",
    ).replace(
        """    if ($Uri -match '/api/employees/(\\d+)/shared-mailbox-delegates$' -and $Method -eq 'GET') {{
        return [pscustomobject]@{{ shared_employee_id = [int]$Matches[1]; is_shared_mailbox = $false; delegates = @() }}
    }}""",
        """    if ($Uri -match '/api/employees/(\\d+)/shared-mailbox-delegates$' -and $Method -eq 'GET') {{
        $eid = [int]$Matches[1]
        $delegates = @()
        if ($eid -eq 1) {{
            $delegates = @([pscustomobject]@{{ employee_id = 2; email = 'ceo@example.com' }})
        }}
        return [pscustomobject]@{{ shared_employee_id = $eid; is_shared_mailbox = $false; delegates = $delegates }}
    }}""",
    ).replace(
        "GrantSendOnBehalfTo = @('ceo@example.com')",
        "GrantSendOnBehalfTo = @()",
    )
    out = _pwsh(runner.format(script=SCRIPT.as_posix(), extra_args=""), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    # L2: skip PUT for the mailbox (fail closed) instead of wiping.
    assert data["error"] is None, data
    assert not any(
        c["Method"].upper() == "PUT" and c["Uri"].endswith("/api/employees/1/shared-mailbox-delegates")
        for c in data["calls"]
    )


@needs_pwsh
def test_l2_manual_script_skips_partial_plan_when_access_control_type_omitted(tmp_path):
    """Omitted AccessControlType must not PUT a shorter delegate list for that mailbox."""
    runner = MOCK_AND_RUN.replace(
        """            Trustee = 'ceo@example.com'
            AccessRights = @('SendAs')
            AccessControlType = 'Allow'""",
        """            Trustee = 'ceo@example.com'
            AccessRights = @('SendAs')""",
    ).replace(
        """            Trustee = 'ea@example.com'
            AccessRights = @('SendAs')
            AccessControlType = 'Allow'""",
        """            Trustee = 'ea@example.com'
            AccessRights = @('SendAs')""",
        1,
    ).replace(
        """    if ($Uri -match '/api/employees/(\\d+)/shared-mailbox-delegates$' -and $Method -eq 'GET') {{
        return [pscustomobject]@{{ shared_employee_id = [int]$Matches[1]; is_shared_mailbox = $false; delegates = @() }}
    }}""",
        """    if ($Uri -match '/api/employees/(\\d+)/shared-mailbox-delegates$' -and $Method -eq 'GET') {{
        $eid = [int]$Matches[1]
        $delegates = @()
        if ($eid -eq 1) {{
            $delegates = @(
                [pscustomobject]@{{ employee_id = 2; email = 'ceo@example.com' }},
                [pscustomobject]@{{ employee_id = 3; email = 'ea@example.com' }}
            )
        }}
        return [pscustomobject]@{{ shared_employee_id = $eid; is_shared_mailbox = $false; delegates = $delegates }}
    }}""",
    )
    # Send on Behalf still plans ceo → would PUT [2] and drop ea without the L2 guard.
    out = _pwsh(runner.format(script=SCRIPT.as_posix(), extra_args=""), tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    data = json.loads([ln for ln in out.stdout.strip().splitlines() if ln.strip()][-1])
    assert data["error"] is None, data
    board_puts = [
        c
        for c in data["calls"]
        if c["Method"].upper() == "PUT" and c["Uri"].endswith("/api/employees/1/shared-mailbox-delegates")
    ]
    assert board_puts == []
