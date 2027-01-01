"""Tests for scripts/sync-m365-delegates.ps1 (guidance shim after token removal)."""

from __future__ import annotations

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


def test_sync_m365_delegates_is_guidance_shim_without_token_api():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "no longer uploads to SignOps" in text or "no longer calls the SignOps API" in text
    assert "M365_EXCHANGE_DELEGATE_SYNC" in text
    assert "People" in text and "Delegates" in text
    assert "exit 2" in text
    assert "Invoke-RestMethod" not in text
    assert "/api/employees" not in text
    assert "Bearer" not in text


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


@needs_pwsh
def test_sync_m365_delegates_exits_closed_and_ignores_token(tmp_path: Path):
    path = tmp_path / "run.ps1"
    path.write_text(
        f"& '{SCRIPT.as_posix()}' -AdminToken 'leftover-token-value-xxxxxxxxxxxx'\n",
        encoding="utf-8",
    )
    r = subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "SIGNOPS_ADMIN_TOKEN": "leftover-env-token-xxxxxxxxxxxx"},
    )
    assert r.returncode == 2
    combined = (r.stdout or "") + (r.stderr or "")
    assert "v0.6.0" in combined or "no longer" in combined.lower()
    assert "leftover-token-value-xxxxxxxxxxxx" not in combined
    assert "leftover-env-token-xxxxxxxxxxxx" not in combined
