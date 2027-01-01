# SignOps: grant read-only Exchange Online access for optional delegate sync (B).
#
# Run interactively on Windows with a browser (Entra + Exchange admin).
# Does NOT use device code. This script never passes -Device to Connect-ExchangeOnline.
# Refuses Cloud Shell, WSL, Linux, and non-interactive hosts.
# Get-ConnectionInformation documents State, TokenStatus, and CertificateAuthentication.
# Those documented fields cannot tell a device-code user session from a browser session.
# After connect the script refuses certificate or disconnected sessions. Browser vs
# device code relies on the host refusals and on never requesting device code.
# Never prints secrets. Does not talk to SignOps.
#
# What this grants (least privilege for app-only Connect-ExchangeOnline):
#   1. Entra application permission: Office 365 Exchange Online → Exchange.ManageAsApp
#   2. Exchange role group "SignOps Exchange Recipient Read" containing:
#        - built-in View-Only Recipients
#        - custom role parented on Mail Recipients, stripped to ONLY Get-RecipientPermission
#   3. Exchange service principal for the existing SignOps app, added to that role group
#
# Prerequisites: the SignOps Entra app already exists (Graph User.Read.All + GroupMember.Read.All
# and a certificate). Pass that Application (client) ID below.
#
# Usage:
#   .\scripts\grant-m365-exchange-read.ps1 -AppId <guid>
#
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')]
    [string]$AppId,

    [Parameter()]
    [string]$RoleGroupName = 'SignOps Exchange Recipient Read',

    [Parameter()]
    [string]$CustomRoleName = 'SignOps Get Recipient Permission'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Test-IsWindowsHost {
    if ($PSVersionTable.PSEdition -eq 'Core' -or $PSVersionTable.PSVersion.Major -ge 6) {
        return [bool]$IsWindows
    }
    return ($env:OS -match '(?i)^Windows')
}

function Assert-InteractiveWindowsAdminHost {
    if (-not (Test-IsWindowsHost)) {
        throw 'Run this script on Windows with an interactive desktop session (not Linux, WSL, or Cloud Shell).'
    }
    if ([Environment]::UserInteractive -eq $false) {
        throw 'This script requires an interactive Windows session (browser sign-in).'
    }
    if ($env:ACC_CLOUD -or $env:AZUREPS_HOST_ENVIRONMENT -or $env:CLOUD_SHELL) {
        throw 'Cloud Shell is not supported. Run locally on Windows with a browser.'
    }
    if ($env:WSL_DISTRO_NAME -or $env:WSL_INTEROP) {
        throw 'WSL is not supported. Run in Windows PowerShell or pwsh on Windows.'
    }
}

function Assert-ExchangeInteractiveBrowserSignIn {
    # Documented Get-ConnectionInformation fields cannot distinguish device code
    # from a browser session. Refuse certificate / disconnected sessions. Device
    # markers are checked only when a module happens to expose them.
    if (-not (Get-Command Get-ConnectionInformation -ErrorAction SilentlyContinue)) {
        throw 'Get-ConnectionInformation is required to verify Exchange sign-in. Device code sign-in is not allowed.'
    }
    $info = @(Get-ConnectionInformation)
    if ($info.Count -lt 1) {
        throw 'Exchange Online did not report a connection. Device code and non-interactive sign-in are not allowed.'
    }
    foreach ($row in $info) {
        $state = ''
        if ($row.PSObject.Properties.Name -contains 'State' -and $row.State) {
            $state = [string]$row.State
        }
        if ($state -and $state -notmatch '(?i)^Connected$') {
            throw 'Exchange sign-in is not connected. Device code and non-interactive sign-in are not allowed.'
        }
        if ($row.PSObject.Properties.Name -contains 'TokenStatus' -and $row.TokenStatus) {
            if ([string]$row.TokenStatus -notmatch '(?i)^Active$') {
                throw 'Exchange sign-in token is not active. Device code sign-in is not allowed.'
            }
        }
        if ($row.PSObject.Properties.Name -contains 'CertificateAuthentication' -and $row.CertificateAuthentication) {
            throw 'Exchange sign-in used certificate authentication. This grant script requires interactive browser sign-in.'
        }
        if ($row.PSObject.Properties.Name -contains 'TokenCredentialType' -and $row.TokenCredentialType) {
            $kind = [string]$row.TokenCredentialType
            if ($kind -ne 'InteractiveBrowser') {
                throw 'Exchange sign-in did not use a browser. Device code sign-in is not allowed.'
            }
        }
        foreach ($flag in @('Device', 'UseDeviceAuthentication', 'DeviceCode')) {
            if ($row.PSObject.Properties.Name -contains $flag -and $row.$flag) {
                throw 'Exchange sign-in used device code. Device code sign-in is not allowed.'
            }
        }
    }
}

Assert-InteractiveWindowsAdminHost

Write-Host 'SignOps Exchange read grant'
Write-Host 'This grants the SignOps app permission to VIEW mailbox recipient settings'
Write-Host '(who may Send As / Send on Behalf). It cannot change mailboxes, permissions, or mail flow.'
Write-Host ''

# Microsoft Graph PowerShell for consenting Exchange.ManageAsApp on the existing app.
if (-not (Get-Module -ListAvailable -Name Microsoft.Graph.Applications)) {
    throw 'Install Microsoft.Graph.Applications (and Microsoft.Graph.Identity.DirectoryManagement) first.'
}
if (-not (Get-Module -ListAvailable -Name ExchangeOnlineManagement)) {
    throw 'Install ExchangeOnlineManagement first.'
}

try {
Write-Host 'Signing in to Microsoft Graph (interactive browser)…'
Import-Module Microsoft.Graph.Applications -ErrorAction Stop
Connect-MgGraph -Scopes 'Application.ReadWrite.All', 'AppRoleAssignment.ReadWrite.All' -NoWelcome -ContextScope Process
$context = Get-MgContext
if (-not $context -or -not $context.TokenCredentialType -or ([string]$context.TokenCredentialType -ne 'InteractiveBrowser')) {
    if ($context) { Disconnect-MgGraph | Out-Null }
    throw 'Microsoft sign-in did not use a browser. Device code sign-in is not allowed.'
}

# Office 365 Exchange Online resource app + Exchange.ManageAsApp role.
$exoResourceAppId = '00000002-0000-0ff1-ce00-000000000000'
$exoManageAsAppRoleId = 'dc50a0fb-09a3-484d-be87-e023b12c6440'

$app = Get-MgApplication -Filter "appId eq '$AppId'"
if (-not $app) {
    throw "Entra application not found for AppId $AppId"
}
$sp = Get-MgServicePrincipal -Filter "appId eq '$AppId'"
if (-not $sp) {
    throw "Enterprise application (service principal) not found for AppId $AppId. Open the app in Entra once, then retry."
}
$exoSp = Get-MgServicePrincipal -Filter "appId eq '$exoResourceAppId'"
if (-not $exoSp) {
    throw 'Office 365 Exchange Online service principal not found in this tenant.'
}

Write-Host 'Signing in to Exchange Online (interactive browser)…'
Import-Module ExchangeOnlineManagement -ErrorAction Stop
Connect-ExchangeOnline -ShowBanner:$false | Out-Null
Assert-ExchangeInteractiveBrowserSignIn

# Custom role: parent Mail Recipients, strip to Get-RecipientPermission only.
$custom = Get-ManagementRole -Identity $CustomRoleName -ErrorAction SilentlyContinue
$entries = @(Get-ManagementRoleEntry "$CustomRoleName\*" -ErrorAction SilentlyContinue)
if ($custom) {
    if ($entries.Count -ne 1 -or $entries[0].Name -ne 'Get-RecipientPermission') {
        $entryNames = (@($entries | ForEach-Object { $_.Name }) -join ', ')
        throw "Custom role '$CustomRoleName' already exists with unexpected entries: $entryNames. Remove extra entries before re-running."
    }
} else {
    Write-Host "Creating custom role '$CustomRoleName' (parent: Mail Recipients)…"
    New-ManagementRole -Name $CustomRoleName -Parent 'Mail Recipients' | Out-Null
    Get-ManagementRoleEntry "$CustomRoleName\*" | Where-Object { $_.Name -ne 'Get-RecipientPermission' } | ForEach-Object {
        Remove-ManagementRoleEntry -Identity "$($_.Identity)" -Confirm:$false
    }
    $entries = @(Get-ManagementRoleEntry "$CustomRoleName\*")
    if ($entries.Count -ne 1 -or $entries[0].Name -ne 'Get-RecipientPermission') {
        throw "Custom role '$CustomRoleName' must contain exactly Get-RecipientPermission. Found: $($entries.Name -join ', ')"
    }
}
Write-Host "Verified custom role entries: Get-RecipientPermission only."

$rg = Get-RoleGroup -Identity $RoleGroupName -ErrorAction SilentlyContinue
if (-not $rg) {
    Write-Host "Creating role group '$RoleGroupName'…"
    New-RoleGroup -Name $RoleGroupName -Roles 'View-Only Recipients', $CustomRoleName | Out-Null
} else {
    $roles = @($rg.Roles | ForEach-Object { [string]$_ })
    $expected = @('View-Only Recipients', $CustomRoleName) | Sort-Object
    $actual = @($roles | Sort-Object)
    if ($actual.Count -ne $expected.Count -or (Compare-Object -ReferenceObject $expected -DifferenceObject $actual)) {
        $foundRoles = ($roles -join ', ')
        throw "Role group '$RoleGroupName' must contain exactly View-Only Recipients and '$CustomRoleName'. Found: $foundRoles. Remove extra roles before re-running."
    }
}

# Exchange service principal object (Enterprise application object id).
$exoAppSp = Get-ServicePrincipal -ErrorAction SilentlyContinue | Where-Object { $_.AppId -eq $AppId }
if (-not $exoAppSp) {
    Write-Host 'Registering Exchange service principal for the SignOps app…'
    # -ObjectId must be the enterprise application object id (tenant-local SP), not the app registration object id.
    New-ServicePrincipal -AppId $AppId -ObjectId $sp.Id -DisplayName "SignOps Exchange ($AppId)" | Out-Null
    $exoAppSp = Get-ServicePrincipal | Where-Object { $_.AppId -eq $AppId }
}
if (-not $exoAppSp) {
    throw 'Failed to create or find the Exchange service principal.'
}

$member = Get-RoleGroupMember -Identity $RoleGroupName -ErrorAction SilentlyContinue |
    Where-Object { $_.Guid -eq $exoAppSp.Identity -or $_.Name -eq $exoAppSp.DisplayName -or $_.Guid -eq $exoAppSp.ObjectId }
# Identity for Add-RoleGroupMember is the service principal's Identity / ObjectId from Get-ServicePrincipal.
$already = $false
foreach ($m in @(Get-RoleGroupMember -Identity $RoleGroupName -ResultSize Unlimited -ErrorAction SilentlyContinue)) {
    if ([string]$m.Guid -eq [string]$exoAppSp.ObjectId -or [string]$m.Name -eq [string]$exoAppSp.DisplayName) {
        $already = $true
        break
    }
}
$allowedRoles = @('View-Only Recipients', $CustomRoleName, $RoleGroupName)
try {
    $otherAssignments = @(
        Get-ManagementRoleAssignment -RoleAssignee $exoAppSp.Identity -ErrorAction Stop |
            Where-Object { $allowedRoles -notcontains [string]$_.Role }
    )
} catch {
    throw "Could not read Exchange role assignments for the SignOps service principal. $($_.Exception.Message)"
}
if ($otherAssignments.Count -gt 0) {
    $names = ($otherAssignments | ForEach-Object { $_.Role }) -join ', '
    throw "Service principal already has Exchange role assignment(s) outside '$RoleGroupName': $names. Resolve these before granting SignOps read-only access."
}

$existing = Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $sp.Id -All |
    Where-Object { $_.AppRoleId -eq $exoManageAsAppRoleId -and $_.ResourceId -eq $exoSp.Id }
if (-not $existing) {
    Write-Host 'Assigning Exchange.ManageAsApp (application)…'
    New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $sp.Id -PrincipalId $sp.Id `
        -ResourceId $exoSp.Id -AppRoleId $exoManageAsAppRoleId | Out-Null
    Write-Host 'Granted Exchange.ManageAsApp. An Entra admin must ensure admin consent is complete for this app.'
} else {
    Write-Host 'Exchange.ManageAsApp already assigned on the service principal.'
}

if (-not $already) {
    Write-Host "Adding service principal to '$RoleGroupName'…"
    Add-RoleGroupMember -Identity $RoleGroupName -Member $exoAppSp.Identity
} else {
    Write-Host 'Service principal already in the role group.'
}

Write-Host ''
Write-Host 'Done.'
Write-Host 'Next on the SignOps host:'
Write-Host '  1. Set M365_EXCHANGE_ORGANIZATION to your primary example.onmicrosoft.com domain'
Write-Host '  2. Set M365_EXCHANGE_DELEGATE_SYNC=1'
Write-Host '  3. Ensure pwsh + ExchangeOnlineManagement are available (optional image/host)'
Write-Host '  4. Run Directory sync (Graph still uses only User.Read.All + GroupMember.Read.All)'
Write-Host ''
Write-Host 'This app can view recipient Send As / Send on Behalf settings. It cannot change them.'
} finally {
    try { Disconnect-ExchangeOnline -Confirm:$false | Out-Null } catch { }
    try { Disconnect-MgGraph | Out-Null } catch { }
}
