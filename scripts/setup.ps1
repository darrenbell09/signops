# SignOps first-run setup wrapper (PowerShell 5.1+ / PowerShell 7+).
#
# Prefers Python 3.11+ → scripts/setup.py. If Python is missing (Docker-only hosts),
# runs the same wizard via Docker. Last resort: writes a basic local .env natively
# using System.Security.Cryptography.RandomNumberGenerator.
#
# Usage (from repo root):
#   .\scripts\setup.ps1
#   .\scripts\setup.ps1 --defaults
#   .\scripts\setup.ps1 --defaults --print-env --no-write
#
# Test hooks (unset in normal use):
#   SIGNOPS_SETUP_FORCE_NATIVE=1  skip Python and Docker; use native .env writer
#   SIGNOPS_SETUP_SKIP_DOCKER=1   skip Docker after Python miss
#   SIGNOPS_SETUP_IMAGE           Docker image (default: python:3.12-slim)
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$SetupArgs = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
if (-not $Root) { $Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path }
$SetupPy = Join-Path (Join-Path $Root 'scripts') 'setup.py'
$EnvFile = Join-Path $Root '.env'
$DockerImage = if ($env:SIGNOPS_SETUP_IMAGE) { $env:SIGNOPS_SETUP_IMAGE } else { 'python:3.12-slim' }

function Write-SetupError([string]$Message) {
    [Console]::Error.WriteLine("error: $Message")
    exit 2
}

function Test-Python311 {
    param([string]$Exe, [string[]]$PrefixArgs = @())
    try {
        $all = @($PrefixArgs) + @(
            '-c',
            'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'
        )
        & $Exe @all 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Find-Python {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        if (Test-Python311 -Exe 'py' -PrefixArgs @('-3')) {
            return @{ Exe = 'py'; Args = @('-3', $SetupPy) }
        }
    }
    foreach ($name in @('python3', 'python')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($null -eq $cmd) { continue }
        if (Test-Python311 -Exe $cmd.Source) {
            return @{ Exe = $cmd.Source; Args = @($SetupPy) }
        }
    }
    return $null
}

function Test-DockerAvailable {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        return $false
    }
    try {
        & docker info 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Invoke-SetupViaDocker {
    [Console]::Error.WriteLine("Python 3.11+ not found; running setup via Docker ($DockerImage)…")
    $dockerArgs = @('run', '--rm')
    # -it only when both stdin and stdout are consoles (CI/non-TTY must omit it).
    try {
        if ([Console]::IsInputRedirected -eq $false -and [Console]::IsOutputRedirected -eq $false) {
            $dockerArgs += '-it'
        }
    } catch {
        # Older hosts: omit -it to be safe.
    }
    $dockerArgs += @(
        '-v', "${Root}:/work",
        '-w', '/work',
        $DockerImage,
        'python', '/work/scripts/setup.py'
    )
    if ($SetupArgs) { $dockerArgs += $SetupArgs }
    & docker @dockerArgs
    return ($LASTEXITCODE -eq 0)
}

function New-AdminTokenHex {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    return ([BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
}

function Test-HasFlag([string]$Name) {
    foreach ($a in $SetupArgs) {
        if ($a -eq $Name) { return $true }
    }
    return $false
}

function Invoke-NativeSetup {
    foreach ($a in $SetupArgs) {
        switch -Regex ($a) {
            '^(--help|-h)$' {
                @'
SignOps setup (native PowerShell fallback — Python 3.11+ / Docker not available)

Writes a basic local .env (SQLite + http://127.0.0.1:8742). For production,
PostgreSQL, or interactive prompts, install Python 3.11+ or Docker and re-run.

  .\scripts\setup.ps1 --defaults
  .\scripts\setup.ps1 --defaults --force
  .\scripts\setup.ps1 --defaults --print-env --no-write
'@ | Write-Output
                exit 0
            }
            '^(--mode|--public-base-url|--database|--database-url|--keep-token|--env-file)(=.*)?$' {
                Write-SetupError "native fallback cannot handle $($a.Split('=')[0]); install Python 3.11+ or Docker"
            }
            '^--defaults$' { break }
            '^--force$' { break }
            '^--print-env$' { break }
            '^--no-write$' { break }
            '^-' { Write-SetupError "unknown or unsupported option for native fallback: $a" }
        }
    }

    if (-not (Test-Path -LiteralPath $SetupPy)) {
        Write-SetupError "missing $SetupPy"
    }

    $force = Test-HasFlag '--force'
    $printEnv = Test-HasFlag '--print-env'
    $noWrite = Test-HasFlag '--no-write'

    if ((Test-Path -LiteralPath $EnvFile) -and -not $force -and -not $noWrite) {
        Write-SetupError "$EnvFile already exists; pass --force to overwrite (a .bak is written first), or --no-write"
    }

    $token = New-AdminTokenHex
    if ($token.Length -lt 24) {
        Write-SetupError 'generated token was too short'
    }

    $backupName = $null
    if (-not $noWrite) {
        if ((Test-Path -LiteralPath $EnvFile) -and $force) {
            $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
            $backup = "$EnvFile.$stamp.bak"
            Copy-Item -LiteralPath $EnvFile -Destination $backup -Force
            $backupName = Split-Path -Leaf $backup
        }
        $content = @"
# SignOps environment generated by scripts/setup.ps1 (native fallback)
# Full reference: .env.example  |  Guided setup: docs/setup.md
# Install Python 3.11+ and re-run .\scripts\setup.ps1 for production / PostgreSQL.

APP_NAME=SignOps
DATABASE_URL=sqlite:///./data/signops.db
ASSET_PROVIDER=local
DIRECTORY_PROVIDER=csv
DEPLOY_PROVIDER=export
PUBLIC_BASE_URL=http://127.0.0.1:8742
ALLOWED_HOSTS=127.0.0.1,localhost

# Required: management APIs fail closed without this (or IT sign-in).
# This is a SignOps admin token — not a Microsoft or Google app secret.
SIGNOPS_ADMIN_TOKEN=$token

# --- Optional integrations (enable later; see .env.example and docs/setup.md) ---
# Entra ID SSO / Google SSO / Outlook add-in / Gmail push — leave commented for day one.
"@
        $utf8NoBom = New-Object System.Text.UTF8Encoding $false
        [System.IO.File]::WriteAllText($EnvFile, $content.TrimEnd() + "`n", $utf8NoBom)
        try {
            $acl = Get-Acl -LiteralPath $EnvFile
            $acl.SetAccessRuleProtection($true, $false)
            $rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
                ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name),
                'FullControl', 'Allow'
            )
            $acl.SetAccessRule($rule)
            Set-Acl -LiteralPath $EnvFile -AclObject $acl
        } catch {
            # Non-Windows or restricted hosts: file still written.
        }
    }

    Write-Output ''
    Write-Output 'Generated SIGNOPS_ADMIN_TOKEN (save this in a password manager):'
    Write-Output "  $token"
    Write-Output 'This is a SignOps admin token — not a Microsoft or Google app secret.'
    Write-Output 'Mode: local (native fallback)'
    Write-Output 'PUBLIC_BASE_URL=http://127.0.0.1:8742'
    Write-Output 'ALLOWED_HOSTS=127.0.0.1,localhost'
    Write-Output 'DATABASE_URL=sqlite:///./data/signops.db'
    if ($backupName) {
        Write-Output "Previous .env backed up to: $backupName"
    }
    if ($printEnv) {
        Write-Output ''
        Write-Output 'Copy-paste environment for managed hosts:'
        Write-Output "SIGNOPS_ADMIN_TOKEN=$token"
        Write-Output 'PUBLIC_BASE_URL=http://127.0.0.1:8742'
        Write-Output 'ALLOWED_HOSTS=127.0.0.1,localhost'
        Write-Output 'DATABASE_URL=sqlite:///./data/signops.db'
    }
    Write-Output ''
    Write-Output 'Next steps:'
    Write-Output '  1. Save SIGNOPS_ADMIN_TOKEN in your password manager.'
    Write-Output '  2. Start SignOps (install Python deps, or use your container image):'
    Write-Output '       uvicorn app.main:app --host 127.0.0.1 --port 8742'
    if (-not $noWrite) {
        Write-Output "  Config written to: $EnvFile"
    }
    Write-Output '  More detail: docs/setup.md'
}

if ($env:SIGNOPS_SETUP_FORCE_NATIVE -eq '1') {
    [Console]::Error.WriteLine('SIGNOPS_SETUP_FORCE_NATIVE=1: using native .env writer')
    if (-not $SetupArgs -or $SetupArgs.Count -eq 0) {
        $SetupArgs = @('--defaults')
    }
    Invoke-NativeSetup
    exit 0
}

$python = Find-Python
if ($null -ne $python) {
    $invoke = @($python.Args) + @($SetupArgs)
    & $python.Exe @invoke
    exit $LASTEXITCODE
}

if ($env:SIGNOPS_SETUP_SKIP_DOCKER -ne '1' -and (Test-DockerAvailable)) {
    if (Invoke-SetupViaDocker) {
        exit 0
    }
    [Console]::Error.WriteLine('Docker setup failed; falling back to native .env writer…')
}

[Console]::Error.WriteLine('Python 3.11+ and Docker unavailable; writing a basic local .env natively…')
if (-not $SetupArgs -or $SetupArgs.Count -eq 0) {
    $SetupArgs = @('--defaults')
}
Invoke-NativeSetup
