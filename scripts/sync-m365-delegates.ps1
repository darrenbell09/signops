# SignOps: Microsoft 365 mailbox delegates (Phase 6)
#
# This script no longer uploads to SignOps with a shared admin token.
# Preferred path: enable server-side Exchange delegate sync during M365 directory sync
#   M365_EXCHANGE_DELEGATE_SYNC=1
#   M365_EXCHANGE_ORGANIZATION=example.onmicrosoft.com
#   (certificate auth + Exchange.ManageAsApp + narrow EXO RBAC; see docs/self-hosted-setup.md)
# Manual path: sign in to the SignOps console as an admin and use People › Delegates.
#
# Kept as an exit-with-guidance shim so older runbooks fail closed instead of sending a token.
[CmdletBinding()]
param(
    [Parameter()]
    [string]$SignOpsUrl,

    [Parameter()]
    [object]$AdminToken,

    [switch]$SkipConnect,
    [switch]$SharedMailboxesOnly,
    [switch]$SkipSharedFlag,
    [switch]$SkipCreateMissing
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Write-Warning @"
scripts/sync-m365-delegates.ps1 no longer calls the SignOps API.
The shared admin token path was removed in SignOps v0.6.0.

Use one of:
  1) Server-side Exchange delegate sync (M365_EXCHANGE_DELEGATE_SYNC=1) during directory sync
  2) Sign in to the console and edit People › Delegates

Do not set SIGNOPS_ADMIN_TOKEN; it has no effect.
"@

if ($PSBoundParameters.ContainsKey('AdminToken') -or -not [string]::IsNullOrWhiteSpace($env:SIGNOPS_ADMIN_TOKEN)) {
    Write-Warning 'Ignoring -AdminToken / SIGNOPS_ADMIN_TOKEN (removed in v0.6.0).'
}

exit 2
