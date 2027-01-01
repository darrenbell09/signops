# SignOps: grant read-only Exchange Online access for optional delegate sync (B).
#
# Run interactively with a desktop browser (Entra + Exchange admin) on Windows, macOS,
# or Linux. Does NOT use device code. This script never passes -Device to
# Connect-ExchangeOnline.
# Refuses Cloud Shell, WSL without a browser, and non-interactive hosts.
# Get-ConnectionInformation documents State, TokenStatus, and CertificateAuthentication.
# Those documented fields cannot tell a device-code user session from a browser session.
# After connect the script refuses certificate, disconnected, device-code, and other
# non-interactive sessions. Browser vs device code also relies on host refusals and on
# never requesting device code.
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
# Tenants whose Exchange org is still dehydrated must run Enable-OrganizationCustomization
# once (irreversible). Pass -EnableOrganizationCustomization or confirm interactively.
#
# Usage:
#   .\scripts\grant-m365-exchange-read.ps1 -AppId <guid>
#   pwsh ./scripts/grant-m365-exchange-read.ps1 -AppId <guid> -EnableOrganizationCustomization
#
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')]
    [string]$AppId,

    [Parameter()]
    [string]$RoleGroupName = 'SignOps Exchange Recipient Read',

    [Parameter()]
    [string]$CustomRoleName = 'SignOps Get Recipient Permission',

    [Parameter()]
    [switch]$EnableOrganizationCustomization,

    [Parameter()]
    [switch]$StripCustomRoleEntries
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Test-IsWindowsHost {
    if ($PSVersionTable.PSEdition -eq 'Core' -or $PSVersionTable.PSVersion.Major -ge 6) {
        return [bool]$IsWindows
    }
    return ($env:OS -match '(?i)^Windows')
}

function Test-IsMacHost {
    if ($PSVersionTable.PSEdition -eq 'Core' -or $PSVersionTable.PSVersion.Major -ge 6) {
        return [bool]$IsMacOS
    }
    return $false
}

function Test-IsLinuxHost {
    if ($PSVersionTable.PSEdition -eq 'Core' -or $PSVersionTable.PSVersion.Major -ge 6) {
        return [bool]$IsLinux
    }
    return $false
}

function Test-IsWslHost {
    return [bool]($env:WSL_DISTRO_NAME -or $env:WSL_INTEROP)
}

function Test-DesktopBrowserAvailable {
    # Interactive browser sign-in needs a real desktop browser surface.
    if (Test-IsWindowsHost) {
        return -not (Test-IsWslHost)
    }
    if (Test-IsMacHost) {
        return $true
    }
    if (Test-IsLinuxHost -or (Test-IsWslHost)) {
        return [bool]($env:DISPLAY -or $env:WAYLAND_DISPLAY -or $env:BROWSER)
    }
    return $false
}

function Assert-InteractiveAdminHost {
    if ($env:ACC_CLOUD -or $env:AZUREPS_HOST_ENVIRONMENT -or $env:CLOUD_SHELL) {
        throw 'Cloud Shell is not supported. Run locally with a desktop browser (Windows, macOS, or Linux).'
    }
    if ([Environment]::UserInteractive -eq $false) {
        throw 'This script requires an interactive session with a desktop browser (not a non-interactive host).'
    }
    if (Test-IsWslHost -and -not (Test-DesktopBrowserAvailable)) {
        throw 'WSL without a browser is not supported. Use Windows PowerShell/pwsh, or WSL with a desktop browser (DISPLAY/WAYLAND_DISPLAY/BROWSER).'
    }
    if (-not (Test-IsWindowsHost) -and -not (Test-IsMacHost) -and -not (Test-IsLinuxHost)) {
        throw 'Run this script on Windows, macOS, or Linux with an interactive desktop browser session.'
    }
    if (-not (Test-DesktopBrowserAvailable)) {
        throw 'No desktop browser is available in this session. Device code sign-in is not allowed.'
    }
}

function Test-RefusedTokenCredentialType {
    param([string]$Kind)
    if ([string]::IsNullOrWhiteSpace($Kind)) { return $false }
    $k = $Kind.Trim()
    if ($k -match '(?i)(DeviceCode|^Device$)') { return $true }
    if ($k -match '(?i)^(ClientSecret|ClientCertificate|Certificate|ManagedIdentity|UsernamePassword|NetworkCredential|Basic|None)$') {
        return $true
    }
    return $false
}

function Assert-ExchangeInteractiveBrowserSignIn {
    # Documented Get-ConnectionInformation fields cannot distinguish every browser
    # session from every other interactive flow. Refuse certificate / disconnected /
    # device-code / non-interactive credential types when those fields are present.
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
            Write-Host "Exchange TokenCredentialType: $kind"
            if (Test-RefusedTokenCredentialType -Kind $kind) {
                throw "Exchange sign-in credential type '$kind' is not allowed. Device code and non-interactive sign-in are refused."
            }
        }
        foreach ($flag in @('Device', 'UseDeviceAuthentication', 'DeviceCode')) {
            if ($row.PSObject.Properties.Name -contains $flag -and $row.$flag) {
                throw 'Exchange sign-in used device code. Device code sign-in is not allowed.'
            }
        }
    }
}

function Confirm-OrRequireSwitch {
    param(
        [string]$Prompt,
        [switch]$SwitchValue,
        [string]$RefuseMessage
    )
    if ($SwitchValue) { return $true }
    if ([Environment]::UserInteractive) {
        $answer = Read-Host $Prompt
        if ($answer -match '^(?i)(y|yes)$') { return $true }
    }
    throw $RefuseMessage
}

function Remove-ExtraManagementRoleEntries {
    param([string]$RoleName)
    Get-ManagementRoleEntry "$RoleName\*" | Where-Object { $_.Name -ne 'Get-RecipientPermission' } | ForEach-Object {
        # EXO V3: Identity must be RoleName\CmdletName (role name alone is not enough).
        Remove-ManagementRoleEntry -Identity "$RoleName\$($_.Name)" -Confirm:$false
    }
}

function Assert-CustomRoleEntries {
    param([string]$RoleName)
    $entries = @(Get-ManagementRoleEntry "$RoleName\*")
    if ($entries.Count -ne 1 -or $entries[0].Name -ne 'Get-RecipientPermission') {
        $found = (@($entries | ForEach-Object { $_.Name }) -join ', ')
        throw "Custom role '$RoleName' must contain exactly Get-RecipientPermission. Found: $found"
    }
}

function Assert-ExactRoleGroup {
    param(
        $RoleGroup,
        [string]$RoleGroupName,
        [string]$CustomRoleName
    )
    $roles = @($RoleGroup.Roles | ForEach-Object { [string]$_ })
    $expected = @('View-Only Recipients', $CustomRoleName) | Sort-Object
    $actual = @($roles | Sort-Object)
    if ($actual.Count -ne $expected.Count -or (Compare-Object -ReferenceObject $expected -DifferenceObject $actual)) {
        $foundRoles = ($roles -join ', ')
        throw "Role group '$RoleGroupName' must contain exactly View-Only Recipients and '$CustomRoleName'. Found: $foundRoles. Remove extra roles before re-running."
    }
}

function Assert-ServicePrincipalReadOnlyAssignments {
    param(
        $ServicePrincipal,
        [string]$CustomRoleName,
        [string]$RoleGroupName
    )
    $allowedRoles = @('View-Only Recipients', $CustomRoleName, $RoleGroupName)
    try {
        $otherAssignments = @(
            Get-ManagementRoleAssignment -RoleAssignee $ServicePrincipal.Identity -ErrorAction Stop |
                Where-Object { $allowedRoles -notcontains [string]$_.Role }
        )
    } catch {
        throw "Could not read Exchange role assignments for the SignOps service principal. $($_.Exception.Message)"
    }
    if ($otherAssignments.Count -gt 0) {
        $names = ($otherAssignments | ForEach-Object { $_.Role }) -join ', '
        throw "Service principal already has Exchange role assignment(s) outside '$RoleGroupName': $names. Resolve these before granting SignOps read-only access."
    }
}

function New-SignOpsExchangeRoleGroup {
    param(
        [string]$RoleGroupName,
        [string]$CustomRoleName
    )
    # EXO V3: -Id is Security & Compliance only; never pass it (warning: not enabled).
    $roleNames = [string[]]@('View-Only Recipients', $CustomRoleName)
    New-RoleGroup -Name $RoleGroupName -Roles $roleNames | Out-Null
}

function Ensure-OrganizationCustomization {
    if (-not (Get-Command Get-OrganizationConfig -ErrorAction SilentlyContinue)) {
        throw 'Get-OrganizationConfig is required to detect a dehydrated Exchange organization.'
    }
    $config = Get-OrganizationConfig
    $dehydrated = $false
    if ($config -and $config.PSObject.Properties.Name -contains 'IsDehydrated') {
        $dehydrated = [bool]$config.IsDehydrated
    }
    if (-not $dehydrated) { return }

    Write-Host ''
    Write-Host 'This Exchange organization is dehydrated (IsDehydrated=True).'
    Write-Host 'New-ManagementRole requires a one-time Enable-OrganizationCustomization.'
    Write-Host 'That step is irreversible for the tenant and can take several minutes to finish.'
    Write-Host ''

    Confirm-OrRequireSwitch `
        -Prompt 'Run Enable-OrganizationCustomization now? [y/N]' `
        -SwitchValue:$EnableOrganizationCustomization `
        -RefuseMessage 'Organization is dehydrated. Re-run with -EnableOrganizationCustomization after reviewing that this one-time tenant prerequisite is acceptable, or confirm interactively.' | Out-Null

    Write-Host 'Running Enable-OrganizationCustomization…'
    Enable-OrganizationCustomization
    $deadline = (Get-Date).AddMinutes(20)
    do {
        Start-Sleep -Seconds 15
        $config = Get-OrganizationConfig
        $dehydrated = $false
        if ($config -and $config.PSObject.Properties.Name -contains 'IsDehydrated') {
            $dehydrated = [bool]$config.IsDehydrated
        }
        if (-not $dehydrated) {
            Write-Host 'Organization customization is active.'
            return
        }
        Write-Host 'Still dehydrated; waiting…'
        if ((Get-Date) -gt $deadline) {
            throw 'Timed out waiting for IsDehydrated to become false after Enable-OrganizationCustomization. Re-run this script once Exchange reports the org is ready.'
        }
    } while ($true)
}

Assert-InteractiveAdminHost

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
if (-not $context) {
    throw 'Microsoft Graph sign-in returned no context. Device code sign-in is not allowed.'
}
$graphKind = ''
if ($context.PSObject.Properties.Name -contains 'TokenCredentialType' -and $context.TokenCredentialType) {
    $graphKind = [string]$context.TokenCredentialType
}
Write-Host "Graph TokenCredentialType: $(if ($graphKind) { $graphKind } else { '(unset)' })"
if (Test-RefusedTokenCredentialType -Kind $graphKind) {
    Disconnect-MgGraph | Out-Null
    throw "Microsoft Graph credential type '$graphKind' is not allowed. Device code and non-interactive sign-in are refused."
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

Ensure-OrganizationCustomization

# Custom role: parent Mail Recipients, strip to Get-RecipientPermission only.
$custom = Get-ManagementRole -Identity $CustomRoleName -ErrorAction SilentlyContinue
$entries = @(Get-ManagementRoleEntry "$CustomRoleName\*" -ErrorAction SilentlyContinue)
if ($custom) {
    if ($entries.Count -ne 1 -or $entries[0].Name -ne 'Get-RecipientPermission') {
        $entryNames = (@($entries | ForEach-Object { $_.Name }) -join ', ')
        Write-Host "Custom role '$CustomRoleName' already exists with entries: $entryNames"
        Confirm-OrRequireSwitch `
            -Prompt "Strip extra entries so only Get-RecipientPermission remains? [y/N]" `
            -SwitchValue:$StripCustomRoleEntries `
            -RefuseMessage "Custom role '$CustomRoleName' already exists with unexpected entries: $entryNames. Re-run with -StripCustomRoleEntries (or confirm interactively) to remove extras, or delete the role manually." | Out-Null
        Remove-ExtraManagementRoleEntries -RoleName $CustomRoleName
        Assert-CustomRoleEntries -RoleName $CustomRoleName
    }
} else {
    Write-Host "Creating custom role '$CustomRoleName' (parent: Mail Recipients)…"
    New-ManagementRole -Name $CustomRoleName -Parent 'Mail Recipients' | Out-Null
    Remove-ExtraManagementRoleEntries -RoleName $CustomRoleName
    Assert-CustomRoleEntries -RoleName $CustomRoleName
}
Write-Host "Verified custom role entries: Get-RecipientPermission only."

$rg = Get-RoleGroup -Identity $RoleGroupName -ErrorAction SilentlyContinue
if (-not $rg) {
    Write-Host "Creating role group '$RoleGroupName'…"
    New-SignOpsExchangeRoleGroup -RoleGroupName $RoleGroupName -CustomRoleName $CustomRoleName
    $rg = Get-RoleGroup -Identity $RoleGroupName -ErrorAction Stop
}
Assert-ExactRoleGroup -RoleGroup $rg -RoleGroupName $RoleGroupName -CustomRoleName $CustomRoleName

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
Assert-ServicePrincipalReadOnlyAssignments -ServicePrincipal $exoAppSp -CustomRoleName $CustomRoleName -RoleGroupName $RoleGroupName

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
Write-Host 'Exchange / Entra permission changes can take a few minutes to propagate before SignOps can read delegates.'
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
