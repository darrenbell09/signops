# SignOps: read-only Exchange Online dump of SharedMailbox / UserMailbox delegates.
#
# Invoked by SignOps (pwsh -File) with app-only certificate auth. Never mutates Exchange.
# Never prints certificate passwords or access tokens. stdout is one JSON object.
#
# Required parameters (argv only):
#   -AppId              Entra application (client) id (GUID)
#   -Organization       Primary *.onmicrosoft.com domain
#   -CertificateFilePath Path to PFX or PEM used for Connect-ExchangeOnline
#
# Optional:
#   -CertificatePasswordEnv  Name of env var holding the cert password (never log it)
#
# Output JSON shape:
#   { "ok": true|false, "errors": [string], "mailboxes": [
#       { "smtp": "...", "external_id": "...", "recipient_type": "SharedMailbox"|"UserMailbox",
#         "delegates": ["a@example.com", ...],
#         "permissions": [{ "email": "a@example.com", "permission": "Send As"|"Send on Behalf" }, ...] }
#     ], "skipped_unknown_delegates": N }
#   delegates stays a flat unique SMTP list for apply/fingerprint.
#   permissions lists every (delegate, right) pair (both rights when a delegate has both).
#
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')]
    [string]$AppId,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[a-z0-9]([a-z0-9-]*[a-z0-9])?\.onmicrosoft\.com$')]
    [string]$Organization,

    [Parameter(Mandatory = $true)]
    [string]$CertificateFilePath,

    [Parameter()]
    [string]$CertificatePasswordEnv = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-JsonResult {
    param([hashtable]$Payload)
    $Payload | ConvertTo-Json -Compress -Depth 8
}

function Fail([string]$Message) {
    Write-JsonResult @{
        ok                         = $false
        errors                     = @($Message)
        mailboxes                  = @()
        skipped_unknown_delegates  = 0
    }
    exit 1
}

# Refuse interactive / device-code / custom URI surfaces if someone pastes this wrongly.
if ($PSBoundParameters.ContainsKey('ConnectionUri') -or $PSBoundParameters.ContainsKey('AzureADAuthorizationEndpointUri')) {
    Fail 'ConnectionUri and AzureADAuthorizationEndpointUri are not allowed.'
}

if (-not (Test-Path -LiteralPath $CertificateFilePath -PathType Leaf)) {
    Fail 'Certificate file not found.'
}

if (-not (Get-Module -ListAvailable -Name ExchangeOnlineManagement)) {
    Fail 'ExchangeOnlineManagement module is not installed.'
}

Import-Module ExchangeOnlineManagement -ErrorAction Stop

$certPassword = $null
if (-not [string]::IsNullOrWhiteSpace($CertificatePasswordEnv)) {
    $raw = [Environment]::GetEnvironmentVariable($CertificatePasswordEnv)
    if (-not [string]::IsNullOrEmpty($raw)) {
        $certPassword = ConvertTo-SecureString -String $raw -AsPlainText -Force
    }
}

try {
    $connect = @{
        AppId                 = $AppId
        Organization          = $Organization
        CertificateFilePath   = $CertificateFilePath
        ShowBanner            = $false
    }
    if ($null -ne $certPassword) {
        $connect['CertificatePassword'] = $certPassword
    }
    Connect-ExchangeOnline @connect | Out-Null
} catch {
    Fail ("Connect-ExchangeOnline failed: " + $_.Exception.Message)
} finally {
    $certPassword = $null
}

function Normalize-Email([string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value)) { return '' }
    return $Value.Trim().ToLowerInvariant()
}

function Test-RecipientNotFound {
    # Fail closed: only treat the Exchange ObjectNotFound / ManagementObjectNotFound
    # category+id as a missing trustee. Message text that merely says "not found"
    # (throttling, ambiguous names, service errors) must NOT count as unknown.
    param($ErrorRecord)
    if ($null -eq $ErrorRecord) { return $false }
    $category = $null
    $fqid = ''
    if ($ErrorRecord -is [System.Management.Automation.ErrorRecord]) {
        $category = $ErrorRecord.CategoryInfo.Category
        $fqid = [string]$ErrorRecord.FullyQualifiedErrorId
    } elseif ($ErrorRecord.PSObject.Properties['CategoryInfo']) {
        $category = $ErrorRecord.CategoryInfo.Category
        $fqid = [string]$ErrorRecord.FullyQualifiedErrorId
    } else {
        return $false
    }
    if ($category -eq [System.Management.Automation.ErrorCategory]::ObjectNotFound) {
        return $true
    }
    if ($fqid -match '(?i)ManagementObjectNotFound') {
        return $true
    }
    return $false
}

function Get-PrimarySmtp {
    param($Mailbox)
    if ($null -eq $Mailbox) { return '' }
    if ($Mailbox.PSObject.Properties.Name -contains 'PrimarySmtpAddress' -and $Mailbox.PrimarySmtpAddress) {
        return Normalize-Email ([string]$Mailbox.PrimarySmtpAddress)
    }
    if ($Mailbox.PSObject.Properties.Name -contains 'UserPrincipalName' -and $Mailbox.UserPrincipalName) {
        return Normalize-Email ([string]$Mailbox.UserPrincipalName)
    }
    return ''
}

function Register-SmtpIndexKey {
    param(
        [string]$Key,
        [string]$Smtp,
        [hashtable]$Index,
        [System.Collections.Generic.List[string]]$ErrorList
    )
    if ([string]::IsNullOrWhiteSpace($Key)) { return }
    $variants = @([string]$Key)
    $norm = Normalize-Email $Key
    if ($norm -and $norm -ne $Key) { $variants += $norm }
    foreach ($v in $variants) {
        if ([string]::IsNullOrWhiteSpace($v)) { continue }
        if ($Index.ContainsKey($v)) {
            if ($Index[$v] -ne $Smtp) {
                $ErrorList.Add("SMTP index collision: key '$v' maps to both $($Index[$v]) and $Smtp")
            }
        } else {
            $Index[$v] = $Smtp
        }
    }
}

function Get-MailboxPermissionIdentityKeys {
    # Live Get-EXORecipientPermission Identity may be SMTP, GUID, DN, Name, Alias,
    # DisplayName, domain\user, or a canonical path. Index this mailbox only.
    param(
        $Mailbox,
        [string]$Smtp,
        [string]$LookupId
    )
    $keys = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach ($v in @($Smtp, $LookupId)) {
        if (-not [string]::IsNullOrWhiteSpace($v)) { [void]$keys.Add($v.Trim()) }
    }
    if ($null -eq $Mailbox) { return $keys }
    foreach ($prop in @(
            'PrimarySmtpAddress', 'UserPrincipalName', 'Name', 'Alias', 'DisplayName',
            'DistinguishedName', 'Guid', 'ExternalDirectoryObjectId', 'Identity'
        )) {
        if ($Mailbox.PSObject.Properties.Name -contains $prop -and $Mailbox.$prop) {
            [void]$keys.Add(([string]$Mailbox.$prop).Trim())
        }
    }
    if ($Smtp -and $Smtp.Contains('@')) {
        [void]$keys.Add($Smtp.Split('@')[0])
    }
    return $keys
}

function Get-PermissionIdentityTail([string]$Identity) {
    $raw = $Identity.Trim()
    if ($raw -match '[\\/]([^\\/]+)$') { return $Matches[1].Trim() }
    return $raw
}

function Test-PermissionIdentityMatchesMailbox {
    param(
        [string]$Identity,
        $Keys
    )
    if ([string]::IsNullOrWhiteSpace($Identity) -or $null -eq $Keys) { return $false }
    $raw = $Identity.Trim()
    if ($Keys.Contains($raw)) { return $true }
    $norm = Normalize-Email $raw
    if ($norm -and $Keys.Contains($norm)) { return $true }
    $tail = Get-PermissionIdentityTail $raw
    if ($tail -and $Keys.Contains($tail)) { return $true }
    $tailNorm = Normalize-Email $tail
    if ($tailNorm -and $Keys.Contains($tailNorm)) { return $true }
    return $false
}

function Resolve-PermissionIdentityOtherMailbox {
    # Unique index hits only (SMTP/UPN/GUID/DN). Display names are not unique.
    param(
        [string]$Identity,
        [hashtable]$SmtpByKey,
        [string]$ThisSmtp
    )
    if ([string]::IsNullOrWhiteSpace($Identity)) { return '' }
    $candidates = @($Identity.Trim(), (Get-PermissionIdentityTail $Identity))
    foreach ($candidate in $candidates) {
        if ([string]::IsNullOrWhiteSpace($candidate)) { continue }
        $norm = Normalize-Email $candidate
        $hit = ''
        if ($norm -and $SmtpByKey.ContainsKey($norm)) { $hit = $SmtpByKey[$norm] }
        elseif ($SmtpByKey.ContainsKey($candidate)) { $hit = $SmtpByKey[$candidate] }
        if ($hit -and $hit -ne $ThisSmtp) { return $hit }
    }
    return ''
}

function Get-TrusteeLookupIdentity {
    # GrantSendOnBehalfTo / trustees may be SMTP, GUID, DN, or a recipient object that
    # stringifies to a display name. Prefer unique identifiers when present on the object.
    param($Entry)
    if ($null -eq $Entry) { return '' }
    if ($Entry -is [string]) { return $Entry.Trim() }
    foreach ($prop in @('ExternalDirectoryObjectId', 'Guid', 'PrimarySmtpAddress', 'UserPrincipalName', 'DistinguishedName')) {
        if ($Entry.PSObject.Properties.Name -contains $prop -and $Entry.$prop) {
            return ([string]$Entry.$prop).Trim()
        }
    }
    $asString = [string]$Entry
    if ([string]::IsNullOrWhiteSpace($asString)) { return '' }
    return $asString.Trim()
}

function Test-SmtpIdentity([string]$Value) {
    $key = Normalize-Email $Value
    return [bool]($key -match '^[^@\s]+@[^@\s]+\.[^@\s]+$')
}

function Test-ResolvedRecipientMatchesIdentity {
    # Tiny tenants can dump the only recipient for a non-existent -Identity. Accept a
    # unique hit only when a returned identifier equals the lookup key.
    param(
        $Recipient,
        [string]$Identity
    )
    if ($null -eq $Recipient -or [string]::IsNullOrWhiteSpace($Identity)) { return $false }
    $raw = $Identity.Trim()
    $norm = Normalize-Email $raw
    foreach ($prop in @(
            'PrimarySmtpAddress', 'UserPrincipalName', 'ExternalDirectoryObjectId', 'Guid',
            'DistinguishedName', 'Name', 'DisplayName', 'Alias', 'Identity'
        )) {
        if ($Recipient.PSObject.Properties.Name -contains $prop -and $Recipient.$prop) {
            $val = ([string]$Recipient.$prop).Trim()
            if ($val -eq $raw) { return $true }
            if ((Normalize-Email $val) -eq $norm) { return $true }
        }
    }
    return $false
}

function Resolve-TrusteeSmtp {
    param(
        [string]$Identity,
        [hashtable]$SmtpByKey,
        [System.Collections.Generic.List[string]]$ErrorList
    )
    if ([string]::IsNullOrWhiteSpace($Identity)) { return '' }
    $raw = $Identity.Trim()
    $key = Normalize-Email $raw
    if ($key -and $SmtpByKey.ContainsKey($key)) { return $SmtpByKey[$key] }
    if ($SmtpByKey.ContainsKey($raw)) { return $SmtpByKey[$raw] }
    if (Test-SmtpIdentity $raw) { return $key }
    # Names, aliases, GUIDs, and DNs: resolve only when Get-EXORecipient returns exactly one
    # recipient (GrantSendOnBehalfTo often returns display-name-like strings on live tenants).
    try {
        # Get-EXORecipient rejects UserPrincipalName in -Properties (InvalidProperties).
        $found = @(Get-EXORecipient -Identity $raw -Properties PrimarySmtpAddress, ExternalDirectoryObjectId, DisplayName, Name, Alias, DistinguishedName, Guid -ErrorAction Stop)
        if ($found.Count -ne 1) {
            $ErrorList.Add("Get-EXORecipient for '$raw' returned $($found.Count) recipient(s); refusing to guess.")
            return ''
        }
        if (-not (Test-ResolvedRecipientMatchesIdentity -Recipient $found[0] -Identity $raw)) {
            $ErrorList.Add("Get-EXORecipient for '$raw' returned a recipient that does not match that identity; refusing dump-all.")
            return ''
        }
        $smtp = Get-PrimarySmtp $found[0]
        if ($smtp) { return $smtp }
        $ErrorList.Add("Get-EXORecipient for '$raw' returned a recipient without PrimarySmtpAddress.")
        return ''
    } catch {
        if (Test-RecipientNotFound -ErrorRecord $_) {
            # SMTP-shaped trustees already returned above. A name/GUID/DN miss is not an
            # unknown SignOps trustee; fail closed so a live grant is not dropped.
            $ErrorList.Add("Get-EXORecipient for '$raw' was not found; refusing to skip a name lookup.")
            return ''
        }
        $ErrorList.Add("Get-EXORecipient failed for '$raw': " + $_.Exception.Message)
        return ''
    }
}

$errors = New-Object 'System.Collections.Generic.List[string]'
$skippedUnknown = 0

try {
    $types = @('SharedMailbox', 'UserMailbox')
    $mailboxes = @(Get-EXOMailbox -ResultSize Unlimited -RecipientTypeDetails $types -Properties GrantSendOnBehalfTo, ExternalDirectoryObjectId)
} catch {
    Fail ("Get-EXOMailbox failed: " + $_.Exception.Message)
}

$smtpByKey = @{}
$mbBySmtp = @{}
$indexProps = @('PrimarySmtpAddress', 'UserPrincipalName', 'Guid', 'ExternalDirectoryObjectId', 'DistinguishedName')
foreach ($mb in $mailboxes) {
    $smtp = Get-PrimarySmtp $mb
    if (-not $smtp) { continue }
    $mbBySmtp[$smtp] = $mb
    Register-SmtpIndexKey -Key $smtp -Smtp $smtp -Index $smtpByKey -ErrorList $errors
    foreach ($prop in $indexProps) {
        if ($mb.PSObject.Properties.Name -contains $prop -and $mb.$prop) {
            Register-SmtpIndexKey -Key ([string]$mb.$prop) -Smtp $smtp -Index $smtpByKey -ErrorList $errors
        }
    }
}

if ($errors.Count -gt 0) {
    Write-JsonResult @{
        ok                        = $false
        errors                    = @($errors)
        mailboxes                 = @()
        skipped_unknown_delegates = 0
    }
    try { Disconnect-ExchangeOnline -Confirm:$false | Out-Null } catch { }
    exit 1
}

# Query Send As per in-scope mailbox (UserMailbox + SharedMailbox). An unlimited
# dump also returns system/service recipients (ExchangeOnline-<guid>, etc.); those
# Identities are not unique SMTP/object id/DN and must not enter R4 resolution.
$sendAsByMailbox = @{}
$sendAsDumpRows = 0
foreach ($mb in $mailboxes) {
    $mbSmtp = Get-PrimarySmtp $mb
    if (-not $mbSmtp) { continue }
    if (-not $mbBySmtp.ContainsKey($mbSmtp)) { continue }
    $lookupId = ''
    if ($mb.PSObject.Properties.Name -contains 'ExternalDirectoryObjectId' -and $mb.ExternalDirectoryObjectId) {
        $lookupId = [string]$mb.ExternalDirectoryObjectId
    }
    if ([string]::IsNullOrWhiteSpace($lookupId)) {
        $lookupId = $mbSmtp
    }
    try {
        $perms = @(Get-EXORecipientPermission -Identity $lookupId -ResultSize Unlimited -ErrorAction Stop)
    } catch {
        $errors.Add(("Get-EXORecipientPermission failed for in-scope mailbox '{0}': {1}" -f $mbSmtp, $_.Exception.Message))
        Write-JsonResult @{
            ok                        = $false
            errors                    = @($errors)
            mailboxes                 = @()
            skipped_unknown_delegates = $skippedUnknown
        }
        try { Disconnect-ExchangeOnline -Confirm:$false | Out-Null } catch { }
        exit 1
    }
    $sendAsDumpRows += $perms.Count
    foreach ($p in $perms) {
        $permIdentity = ''
        if ($p.PSObject.Properties.Name -contains 'Identity' -and $p.Identity) {
            $permIdentity = [string]$p.Identity
        }
        if ($permIdentity) {
            $mbKeys = Get-MailboxPermissionIdentityKeys -Mailbox $mb -Smtp $mbSmtp -LookupId $lookupId
            if (-not (Test-PermissionIdentityMatchesMailbox -Identity $permIdentity -Keys $mbKeys)) {
                $otherMb = Resolve-PermissionIdentityOtherMailbox -Identity $permIdentity -SmtpByKey $smtpByKey -ThisSmtp $mbSmtp
                if ($otherMb) {
                    $errors.Add(("Get-EXORecipientPermission for '{0}' returned a row for '{1}'; refusing dump-all." -f $mbSmtp, $permIdentity))
                    Write-JsonResult @{
                        ok                        = $false
                        errors                    = @($errors)
                        mailboxes                 = @()
                        skipped_unknown_delegates = $skippedUnknown
                    }
                    try { Disconnect-ExchangeOnline -Confirm:$false | Out-Null } catch { }
                    exit 1
                }
                # Unrecognized Identity that does not resolve to another mailbox: keep the
                # row. The query was already scoped with -Identity $lookupId.
            }
        }
        $act = ''
        if ($p.PSObject.Properties.Name -contains 'AccessControlType' -and $null -ne $p.AccessControlType) {
            $act = [string]$p.AccessControlType
        }
        if ($act -notmatch '(?i)^Allow$') { continue }
        $rights = @($p.AccessRights)
        $hasSendAs = $false
        foreach ($r in $rights) {
            if ([string]$r -match '(?i)SendAs') { $hasSendAs = $true; break }
        }
        if (-not $hasSendAs) { continue }
        $trustee = [string]$p.Trustee
        if ($trustee -match '(?i)^NT AUTHORITY\\SELF$') { continue }
        # Rows are already scoped to this mailbox; do not resolve Identity via R4.
        $errBefore = $errors.Count
        $delegateSmtp = Resolve-TrusteeSmtp -Identity $trustee -SmtpByKey $smtpByKey -ErrorList $errors
        if (-not $delegateSmtp) {
            if ($errors.Count -eq $errBefore) { $skippedUnknown++ }
            continue
        }
        if (-not $sendAsByMailbox.ContainsKey($mbSmtp)) {
            $sendAsByMailbox[$mbSmtp] = New-Object 'System.Collections.Generic.HashSet[string]'
        }
        [void]$sendAsByMailbox[$mbSmtp].Add($delegateSmtp)
    }
}

if ($mailboxes.Count -gt 0 -and $sendAsDumpRows -eq 0) {
    $errors.Add('Get-EXORecipientPermission returned no rows but mailboxes were found; refusing empty permission dump.')
    Write-JsonResult @{
        ok                        = $false
        errors                    = @($errors)
        mailboxes                 = @()
        skipped_unknown_delegates = $skippedUnknown
    }
    try { Disconnect-ExchangeOnline -Confirm:$false | Out-Null } catch { }
    exit 1
}

$outMailboxes = New-Object 'System.Collections.Generic.List[object]'
foreach ($smtp in ($mbBySmtp.Keys | Sort-Object)) {
    $mb = $mbBySmtp[$smtp]
    $rtype = [string]$mb.RecipientTypeDetails
    if ($rtype -ne 'SharedMailbox' -and $rtype -ne 'UserMailbox') { continue }
    $set = New-Object 'System.Collections.Generic.HashSet[string]'
    $seenPerm = New-Object 'System.Collections.Generic.HashSet[string]'
    $permissionRows = New-Object 'System.Collections.Generic.List[object]'
    if ($sendAsByMailbox.ContainsKey($smtp)) {
        foreach ($d in ($sendAsByMailbox[$smtp] | Sort-Object)) {
            [void]$set.Add($d)
            $pairKey = "$d|Send As"
            if ($seenPerm.Add($pairKey)) {
                $permissionRows.Add([pscustomobject]@{ email = $d; permission = 'Send As' })
            }
        }
    }
    if ($mb.PSObject.Properties.Name -contains 'GrantSendOnBehalfTo' -and $null -ne $mb.GrantSendOnBehalfTo) {
        foreach ($entry in @($mb.GrantSendOnBehalfTo)) {
            $id = Get-TrusteeLookupIdentity -Entry $entry
            if ([string]::IsNullOrWhiteSpace($id)) { continue }
            $errBefore = $errors.Count
            $delegateSmtp = Resolve-TrusteeSmtp -Identity $id -SmtpByKey $smtpByKey -ErrorList $errors
            if (-not $delegateSmtp) {
                if ($errors.Count -eq $errBefore) { $skippedUnknown++ }
                continue
            }
            [void]$set.Add($delegateSmtp)
            # List every right; do not collapse Send on Behalf when Send As also exists.
            $pairKey = "$delegateSmtp|Send on Behalf"
            if ($seenPerm.Add($pairKey)) {
                $permissionRows.Add([pscustomobject]@{ email = $delegateSmtp; permission = 'Send on Behalf' })
            }
        }
    }
    $ext = ''
    if ($mb.PSObject.Properties.Name -contains 'ExternalDirectoryObjectId' -and $mb.ExternalDirectoryObjectId) {
        $ext = [string]$mb.ExternalDirectoryObjectId
    }
    $permissions = @(
        $permissionRows | Sort-Object -Property email, permission
    )
    $outMailboxes.Add([ordered]@{
        smtp            = $smtp
        external_id     = $ext
        recipient_type  = $rtype
        delegates       = @($set | Sort-Object)
        permissions     = $permissions
    })
}

try { Disconnect-ExchangeOnline -Confirm:$false | Out-Null } catch { }

if ($errors.Count -gt 0) {
    Write-JsonResult @{
        ok                        = $false
        errors                    = @($errors)
        mailboxes                 = @()
        skipped_unknown_delegates = $skippedUnknown
    }
    exit 1
}

Write-JsonResult @{
    ok                        = $true
    errors                    = @()
    mailboxes                 = $outMailboxes.ToArray()
    skipped_unknown_delegates = $skippedUnknown
}
exit 0