# SignOps: sync Exchange Online Send As / Send on Behalf into mailbox delegates.
#
# Opt-in IT tool. You sign in to Exchange Online in your browser; SignOps never
# receives Exchange credentials or Graph/Exchange permissions. Preview with -WhatIf.
#
# Usage (from a machine with ExchangeOnlineManagement and network to SignOps):
#   .\scripts\sync-m365-delegates.ps1 -SignOpsUrl https://signatures.example.com -WhatIf
#   .\scripts\sync-m365-delegates.ps1 -SignOpsUrl https://signatures.example.com
#   .\scripts\sync-m365-delegates.ps1 -SignOpsUrl http://127.0.0.1:8742 -SkipConnect
#
# Admin token: -AdminToken (SecureString or string) or $env:SIGNOPS_ADMIN_TOKEN.
# Never prints or logs the token.
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'Medium')]
param(
    [Parameter(Mandatory = $true)]
    [string]$SignOpsUrl,

    [Parameter()]
    [object]$AdminToken,

    [switch]$SkipConnect,

    # Sync only SharedMailbox recipient types (skip UserMailbox Send As / Send on Behalf).
    [switch]$SharedMailboxesOnly,

    # Leave is_shared_mailbox untouched; only update delegate mappings.
    [switch]$SkipSharedFlag,

    # Do not create missing SharedMailbox rows in SignOps (legacy skip behaviour).
    [switch]$SkipCreateMissing
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-SyncInfo([string]$Message) {
    Write-Host $Message
}

function Write-SyncWarn([string]$Message) {
    Write-Warning $Message
}

function Resolve-AdminToken {
    param([object]$Token)
    if ($null -ne $Token -and $Token -is [SecureString]) {
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Token)
        try {
            return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
        } finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) | Out-Null
        }
    }
    if ($null -ne $Token -and -not [string]::IsNullOrWhiteSpace([string]$Token)) {
        return [string]$Token
    }
    $envTok = $env:SIGNOPS_ADMIN_TOKEN
    if ([string]::IsNullOrWhiteSpace($envTok)) {
        throw "Admin token required: pass -AdminToken or set SIGNOPS_ADMIN_TOKEN."
    }
    return $envTok
}

function Normalize-SignOpsBaseUrl {
    param([string]$Url)
    $u = $Url.Trim().TrimEnd('/')
    if ([string]::IsNullOrWhiteSpace($u)) {
        throw "SignOpsUrl is required."
    }
    try {
        $uri = [Uri]$u
    } catch {
        throw "SignOpsUrl is not a valid URL: $Url"
    }
    $hostName = $uri.Host.ToLowerInvariant()
    $isLocal = ($hostName -eq 'localhost' -or $hostName -eq '127.0.0.1' -or $hostName -eq '::1')
    if ($uri.Scheme -ne 'https' -and -not $isLocal) {
        throw "SignOpsUrl must be https (or http only for localhost / 127.0.0.1)."
    }
    if ($uri.Scheme -ne 'http' -and $uri.Scheme -ne 'https') {
        throw "SignOpsUrl must be http or https."
    }
    return $u
}

function Normalize-Email([string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value)) { return '' }
    return $Value.Trim().ToLowerInvariant()
}

function Register-SmtpIndexKey {
    param(
        [string]$Key,
        [string]$Smtp,
        [hashtable]$Index
    )
    if ([string]::IsNullOrWhiteSpace($Key)) { return }
    $variants = @([string]$Key)
    $norm = Normalize-Email $Key
    if ($norm -and $norm -ne $Key) { $variants += $norm }
    foreach ($v in $variants) {
        if ([string]::IsNullOrWhiteSpace($v)) { continue }
        if ($Index.ContainsKey($v)) {
            if ($Index[$v] -ne $Smtp) {
                throw ("SMTP index collision: key '{0}' maps to {1} and {2}. Refusing to guess." -f $v, $Index[$v], $Smtp)
            }
        } else {
            $Index[$v] = $Smtp
        }
    }
}

function Get-SignOpsHeaders {
    param([string]$Token)
    return @{
        Authorization = "Bearer $Token"
        Accept        = 'application/json'
        'Content-Type' = 'application/json'
    }
}

function Invoke-SignOpsJson {
    param(
        [string]$Method,
        [string]$Url,
        [hashtable]$Headers,
        [object]$Body = $null
    )
    $params = @{
        Method  = $Method
        Uri     = $Url
        Headers = $Headers
    }
    if ($null -ne $Body) {
        $params['Body'] = ($Body | ConvertTo-Json -Compress -Depth 6)
    }
    return Invoke-RestMethod @params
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

function Test-RecipientNotFound {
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

function Get-TrusteeLookupIdentity {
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
        [hashtable]$SmtpByKey
    )
    if ([string]::IsNullOrWhiteSpace($Identity)) { return '' }
    $raw = $Identity.Trim()
    $key = Normalize-Email $raw
    if ($key -and $SmtpByKey.ContainsKey($key)) { return $SmtpByKey[$key] }
    if ($SmtpByKey.ContainsKey($raw)) { return $SmtpByKey[$raw] }
    # Already an SMTP address (delegate may be a licensed user not in this mailbox query).
    if (Test-SmtpIdentity $raw) { return $key }
    # Names, aliases, GUIDs, and DNs: accept only an exact unique Get-EXORecipient hit.
    try {
        # Get-EXORecipient rejects UserPrincipalName in -Properties (InvalidProperties).
        $found = @(Get-EXORecipient -Identity $raw -Properties PrimarySmtpAddress, ExternalDirectoryObjectId, DisplayName, Name, Alias, DistinguishedName, Guid -ErrorAction Stop)
        if ($found.Count -ne 1) {
            throw ("Get-EXORecipient for '{0}' returned {1} recipient(s). Refusing to guess." -f $raw, $found.Count)
        }
        if (-not (Test-ResolvedRecipientMatchesIdentity -Recipient $found[0] -Identity $raw)) {
            throw ("Get-EXORecipient for '{0}' returned a recipient that does not match that identity. Refusing dump-all." -f $raw)
        }
        $smtp = Get-PrimarySmtp $found[0]
        if ($smtp) { return $smtp }
        if ($found[0].PSObject.Properties.Name -contains 'PrimarySmtpAddress' -and $found[0].PrimarySmtpAddress) {
            return Normalize-Email ([string]$found[0].PrimarySmtpAddress)
        }
        throw ("Get-EXORecipient for '{0}' returned a recipient without PrimarySmtpAddress." -f $raw)
    } catch {
        if (Test-RecipientNotFound -ErrorRecord $_) {
            throw ("Get-EXORecipient for '{0}' was not found. Refusing to skip a name lookup." -f $raw)
        }
        throw
    }
}

# ---- main --------------------------------------------------------------------------------------

$baseUrl = Normalize-SignOpsBaseUrl -Url $SignOpsUrl
$token = Resolve-AdminToken -Token $AdminToken
$headers = Get-SignOpsHeaders -Token $token
# Drop plaintext token variable copies where practical; headers still hold Bearer for API calls.
$token = $null
$AdminToken = $null

$types = @('SharedMailbox')
if (-not $SharedMailboxesOnly) {
    $types += 'UserMailbox'
}

if (-not $SkipConnect) {
    Write-SyncInfo 'Connecting to Exchange Online (interactive browser sign-in)…'
    Connect-ExchangeOnline -ShowBanner:$false | Out-Null
}

Write-SyncInfo ("Reading Exchange mailboxes ({0})…" -f ($types -join ', '))
$mailboxes = @(Get-EXOMailbox -ResultSize Unlimited -RecipientTypeDetails $types -Properties GrantSendOnBehalfTo, ExternalDirectoryObjectId)
Write-SyncInfo ("  {0} mailbox(es)" -f $mailboxes.Count)

# Index for SMTP resolution (unique identifiers only → primary SMTP).
$smtpByKey = @{}
$mbBySmtp = @{}
$indexProps = @('PrimarySmtpAddress', 'UserPrincipalName', 'Guid', 'ExternalDirectoryObjectId', 'DistinguishedName')
foreach ($mb in $mailboxes) {
    $smtp = Get-PrimarySmtp $mb
    if (-not $smtp) { continue }
    $mbBySmtp[$smtp] = $mb
    Register-SmtpIndexKey -Key $smtp -Smtp $smtp -Index $smtpByKey
    foreach ($prop in $indexProps) {
        if ($mb.PSObject.Properties.Name -contains $prop -and $mb.$prop) {
            Register-SmtpIndexKey -Key ([string]$mb.$prop) -Smtp $smtp -Index $smtpByKey
        }
    }
}

Write-SyncInfo 'Reading Send As permissions…'
$sendAsByMailbox = @{}  # smtp -> set of delegate smtps
$sendAsReadFailed = @{}
$missingAccessControlType = @{}  # smtp -> $true when a permission row omitted AccessControlType
$usableAllowRows = @{}  # smtp -> count of Allow Send As rows
try {
    $perms = @(Get-EXORecipientPermission -ResultSize Unlimited)
} catch {
    # Some tenants/modules require per-mailbox; fall back.
    Write-SyncWarn 'Get-EXORecipientPermission -ResultSize Unlimited failed; scanning per mailbox.'
    $perms = @()
    foreach ($mb in $mailboxes) {
        $smtp = Get-PrimarySmtp $mb
        if (-not $smtp) { continue }
        try {
            $perms += @(Get-EXORecipientPermission -Identity $smtp -ErrorAction Stop)
        } catch {
            $sendAsReadFailed[$smtp] = $true
            Write-SyncWarn ("  skipped Send As for {0}: {1}" -f $smtp, $_.Exception.Message)
        }
    }
}

if ($mailboxes.Count -gt 0 -and $perms.Count -eq 0) {
    $sendAsDumpError = 'Get-EXORecipientPermission returned no permission rows while {0} mailbox(es) were found. Refusing to treat this as no Send As permissions; re-run when Exchange read access is healthy. Clearing delegate lists needs an explicit override in SignOps, not an empty dump.' -f $mailboxes.Count
    throw $sendAsDumpError
}

foreach ($p in $perms) {
    $mbSmtp = ''
    if ($p.PSObject.Properties.Name -contains 'Identity' -and $p.Identity) {
        $mbSmtp = Resolve-TrusteeSmtp -Identity ([string]$p.Identity) -SmtpByKey $smtpByKey
        if (-not $mbSmtp) { $mbSmtp = Normalize-Email ([string]$p.Identity) }
    }
    $act = ''
    if ($p.PSObject.Properties.Name -contains 'AccessControlType' -and $null -ne $p.AccessControlType) {
        $act = [string]$p.AccessControlType
    }
    if (-not $act) {
        if ($mbSmtp -and $mbBySmtp.ContainsKey($mbSmtp)) {
            $missingAccessControlType[$mbSmtp] = $true
        }
        continue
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
    if (-not $mbSmtp -or -not $mbBySmtp.ContainsKey($mbSmtp)) { continue }
    if (-not $usableAllowRows.ContainsKey($mbSmtp)) { $usableAllowRows[$mbSmtp] = 0 }
    $usableAllowRows[$mbSmtp] = [int]$usableAllowRows[$mbSmtp] + 1
    $delegateSmtp = Resolve-TrusteeSmtp -Identity $trustee -SmtpByKey $smtpByKey
    if (-not $delegateSmtp) {
        if ($trustee -match '@') {
            Write-SyncWarn ("  unresolved Send As trustee on {0}: {1}" -f $mbSmtp, $trustee)
        }
        continue
    }
    if (-not $sendAsByMailbox.ContainsKey($mbSmtp)) {
        $sendAsByMailbox[$mbSmtp] = New-Object 'System.Collections.Generic.HashSet[string]'
    }
    [void]$sendAsByMailbox[$mbSmtp].Add($delegateSmtp)
}

# Desired delegates: union of Send As + Send on Behalf per mailbox SMTP.
$desired = @{}  # smtp -> HashSet[string]
foreach ($mb in $mailboxes) {
    $smtp = Get-PrimarySmtp $mb
    if (-not $smtp) { continue }
    $set = New-Object 'System.Collections.Generic.HashSet[string]'
    if ($sendAsByMailbox.ContainsKey($smtp)) {
        foreach ($d in $sendAsByMailbox[$smtp]) { [void]$set.Add($d) }
    }
    $behalf = @()
    if ($mb.PSObject.Properties.Name -contains 'GrantSendOnBehalfTo' -and $null -ne $mb.GrantSendOnBehalfTo) {
        $behalf = @($mb.GrantSendOnBehalfTo)
    }
    foreach ($entry in $behalf) {
        $id = Get-TrusteeLookupIdentity -Entry $entry
        if ([string]::IsNullOrWhiteSpace($id)) { continue }
        $delegateSmtp = Resolve-TrusteeSmtp -Identity $id -SmtpByKey $smtpByKey
        if (-not $delegateSmtp) {
            Write-SyncWarn ("  unresolved Send on Behalf on {0}: {1}" -f $smtp, $id)
            continue
        }
        [void]$set.Add($delegateSmtp)
    }
    $desired[$smtp] = $set
}

Write-SyncInfo 'Fetching SignOps employees…'
$employees = @(Invoke-SignOpsJson -Method GET -Url "$baseUrl/api/employees" -Headers $headers)
$byEmail = @{}
foreach ($emp in $employees) {
    $e = Normalize-Email ([string]$emp.email)
    if ($e) { $byEmail[$e] = $emp }
}
Write-SyncInfo ("  {0} employee(s) in SignOps" -f $employees.Count)

# L2: any omitted AccessControlType for a mailbox → never PUT a (possibly shorter) list.
# Fail closed for that mailbox (same skip pattern as a Send As read failure).
foreach ($smtp in @($missingAccessControlType.Keys)) {
    if (-not $desired.ContainsKey($smtp)) { continue }
    $null = $desired.Remove($smtp)
    Write-SyncWarn (
        '  skipping delegate update for {0}: Get-EXORecipientPermission omitted AccessControlType; refusing a partial plan' -f $smtp
    )
}

$stats = [ordered]@{
    mailboxes_seen          = $desired.Count
    missing_in_signops      = 0
    flag_updates            = 0
    delegate_updates        = 0
    unchanged               = 0
    skipped_self            = 0
    skipped_shared_delegate = 0
    skipped_unknown_delegate = 0
}

foreach ($smtp in ($desired.Keys | Sort-Object)) {
    $mb = $mbBySmtp[$smtp]
    if (-not $byEmail.ContainsKey($smtp)) {
        $isSharedType = $false
        if ($mb -and $mb.PSObject.Properties.Name -contains 'RecipientTypeDetails') {
            $isSharedType = ([string]$mb.RecipientTypeDetails -eq 'SharedMailbox')
        }
        if ($isSharedType -and -not $SkipCreateMissing) {
            $extId = ''
            if ($mb.PSObject.Properties.Name -contains 'ExternalDirectoryObjectId' -and $mb.ExternalDirectoryObjectId) {
                $extId = [string]$mb.ExternalDirectoryObjectId
            }
            if ([string]::IsNullOrWhiteSpace($extId)) {
                $stats.missing_in_signops++
                Write-SyncWarn ("  shared mailbox not in SignOps (no external id, skipped): {0}" -f $smtp)
                continue
            }
            $display = ''
            if ($mb.PSObject.Properties.Name -contains 'DisplayName' -and $mb.DisplayName) {
                $display = [string]$mb.DisplayName
            }
            $createBody = @{
                email        = $smtp
                external_id  = $extId
                display_name = $display
            }
            $createMsg = "Create shared mailbox employee email=$smtp external_id=$extId"
            if ($PSCmdlet.ShouldProcess($smtp, $createMsg)) {
                $created = Invoke-SignOpsJson -Method POST -Url "$baseUrl/api/employees/shared-mailbox" -Headers $headers -Body $createBody
                $byEmail[$smtp] = $created
                $employees += @($created)
                Write-SyncInfo ("  created in SignOps: {0}" -f $smtp)
            } else {
                Write-SyncInfo ("  what-if create: {0}" -f $smtp)
                continue
            }
        } else {
            $stats.missing_in_signops++
            Write-SyncWarn ("  mailbox not in SignOps (skipped): {0}" -f $smtp)
            continue
        }
    }
    $target = $byEmail[$smtp]
    $targetId = [int]$target.id
    $isSharedType = $false
    if (-not $mb) { $mb = $mbBySmtp[$smtp] }
    if ($mb -and $mb.PSObject.Properties.Name -contains 'RecipientTypeDetails') {
        $isSharedType = ([string]$mb.RecipientTypeDetails -eq 'SharedMailbox')
    }

    $delegateIds = New-Object 'System.Collections.Generic.List[int]'
    foreach ($dSmtp in ($desired[$smtp] | Sort-Object)) {
        if ($dSmtp -eq $smtp) {
            $stats.skipped_self++
            continue
        }
        if (-not $byEmail.ContainsKey($dSmtp)) {
            $stats.skipped_unknown_delegate++
            Write-SyncWarn ("  delegate not in SignOps (skipped): {0} -> {1}" -f $smtp, $dSmtp)
            continue
        }
        $delegate = $byEmail[$dSmtp]
        if ($delegate.is_shared_mailbox -eq $true) {
            $stats.skipped_shared_delegate++
            Write-SyncWarn ("  shared mailbox cannot be a delegate (skipped): {0} -> {1}" -f $smtp, $dSmtp)
            continue
        }
        # A user mailbox that itself has delegates may still be a delegate of a shared mailbox.
        $delegateIds.Add([int]$delegate.id)
    }
    $delegateIds = @($delegateIds | Select-Object -Unique | Sort-Object)

    if ($sendAsReadFailed.ContainsKey($smtp)) {
        Write-SyncWarn ("  skipping delegate update for {0}: Send As permissions could not be read" -f $smtp)
        continue
    }

    $current = Invoke-SignOpsJson -Method GET -Url "$baseUrl/api/employees/$targetId/shared-mailbox-delegates" -Headers $headers
    $currentIds = @(@($current.delegates) | ForEach-Object { [int]$_.employee_id } | Sort-Object)
    $wantFlag = $isSharedType
    $haveFlag = [bool]$target.is_shared_mailbox
    $flagDiff = (-not $SkipSharedFlag) -and ($wantFlag -ne $haveFlag)
    $delegatesDiff = (($delegateIds -join ',') -ne ($currentIds -join ','))

    if (-not $flagDiff -and -not $delegatesDiff) {
        $stats.unchanged++
        continue
    }

    $summary = "mailbox=$smtp flag=$haveFlag->$wantFlag delegates=$($currentIds.Count)->$($delegateIds.Count)"
    if ($PSCmdlet.ShouldProcess($smtp, "Sync SignOps delegates ($summary)")) {
        if ($flagDiff) {
            $updated = Invoke-SignOpsJson -Method PATCH -Url "$baseUrl/api/employees/$targetId" -Headers $headers -Body @{
                is_shared_mailbox = $wantFlag
            }
            $target.is_shared_mailbox = $updated.is_shared_mailbox
            $stats.flag_updates++
        }
        if ($delegatesDiff) {
            Invoke-SignOpsJson -Method PUT -Url "$baseUrl/api/employees/$targetId/shared-mailbox-delegates" -Headers $headers -Body @{
                delegate_ids = @($delegateIds)
            } | Out-Null
            $stats.delegate_updates++
        }
        Write-SyncInfo ("  applied: {0}" -f $summary)
    } else {
        Write-SyncInfo ("  what-if: {0}" -f $summary)
        if ($flagDiff) { $stats.flag_updates++ }
        if ($delegatesDiff) { $stats.delegate_updates++ }
    }
}

Write-SyncInfo ''
Write-SyncInfo 'Summary'
foreach ($k in $stats.Keys) {
    Write-SyncInfo ("  {0}={1}" -f $k, $stats[$k])
}
Write-SyncInfo 'Done. SignOps holds no Exchange permissions; this script used your interactive session only.'
