# SignOps Phase 2: Least-Privilege Permission Map (M365 + Google Workspace)

Scope: directory sync and signature push only. SharePoint image picking is **out of scope** because Phase 2 only registers image URLs, so this map includes no SharePoint or Sites permissions.
Docs checked: 2026-10-20. Each claim links to an official Microsoft Learn or Google developer/support page that was fetched. Anything I couldn't confirm is marked **UNVERIFIED**.

## 0. Architecture context (from `docs/PROJECT_PLAN.md`)

- SignOps is a FastAPI + SQLite control plane that currently runs locally (`http://127.0.0.1:8742`). It uses ports for Directory, Assets, Deploy, and Auth.
- Phase 2 covers four pieces: an Entra ID/Graph directory adapter that reads users and groups, a Google Workspace directory adapter, a Gmail API signature push (DeployProvider), and an M365 mailbox or Outlook add-in deploy path. The plan notes a dependency on "admin consent for Graph or Google APIs".
- **The plan doesn't say whether it uses delegated or app-only permissions, or whether it's a hosted or desktop app.** The map below gives both options where both exist and says which one to prefer.

---

## 1. Microsoft 365

### 1.1 Directory sync (Entra ID via Microsoft Graph)

| Action | Permission (exact) | Type | Tenant-wide admin consent? | Notes / source |
|---|---|---|---|---|
| List users with signature fields (displayName, jobTitle, department, phones, mail) | `User.Read.All` | Application **or** Delegated | **Yes** for both types | `GET /users`: least→most privileged is User.ReadBasic.All, User.Read.All, …, Directory.ReadWrite.All. [user-list](https://learn.microsoft.com/en-us/graph/api/user-list?view=graph-rest-1.0) · AdminConsentRequired Yes/Yes: [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference) |
| (Alternative, delegated only) basic user list | `User.ReadBasic.All` | Delegated | No (delegated), Yes (application) | Covers only display name, first/last name, email, open extensions, and photo. **It doesn't include jobTitle, department, or phones**, which signatures need, so in practice SignOps needs User.Read.All. [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference) |
| Group membership for group → template rules (`GET /groups/{id}/transitiveMembers`) | `GroupMember.Read.All` | Application or Delegated | **Yes** for both types | Reads memberships and basic group properties only. It doesn't include conversations or files, unlike Group.Read.All. [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference) · [group-list-transitivemembers](https://learn.microsoft.com/en-us/graph/api/group-list-transitivemembers?view=graph-rest-1.0) |
| (Note) `GroupMember.ReadBasic.All` | Application/Delegated | **UNVERIFIED** | The transitiveMembers API page lists it as least privileged, but I couldn't find it in the Graph permissions reference. Test it in a tenant before relying on it. Fall back to GroupMember.Read.All. |
| List groups (`GET /groups`) | `GroupMember.Read.All` (also listed as valid) | Application or Delegated | Yes | The group-list page's "least privileged" entry is `Group-NestingSupport.ReadWrite.All`, which is odd for a read. Don't use a ReadWrite permission. GroupMember.Read.All appears in the accepted list. [group-list](https://learn.microsoft.com/en-us/graph/api/group-list?view=graph-rest-1.0) |
| Hidden-membership groups | `Member.Read.Hidden` | Only if needed | n/a | Required to list members of hidden-membership groups. [group-list-transitivemembers](https://learn.microsoft.com/en-us/graph/api/group-list-transitivemembers?view=graph-rest-1.0) |

Consent: only an admin can consent to application permissions. Delegated permissions marked AdminConsentRequired also need an admin. [Permissions & consent overview](https://learn.microsoft.com/en-us/entra/identity-platform/permissions-consent-overview)

**Directory sync recommendation:** use 2 permissions, `User.Read.All` + `GroupMember.Read.All`. For a locally run IT tool, **delegated** access with an IT admin signing in keeps the app from storing a tenant-wide secret. Use **application** access with a certificate only if sync has to run unattended. Either way an admin grants consent once.

**Optional shared-mailbox delegate refresh (Exchange read-only, off by default).** Graph alone cannot list Send As / Send on Behalf. When `M365_EXCHANGE_DELEGATE_SYNC=1`, SignOps runs read-only Exchange Online PowerShell after each successful M365 directory sync. This adds **one** Entra application permission on the **same** app registration: `Office 365 Exchange Online` → `Exchange.ManageAsApp` (not added by the Graph connect script). Exchange RBAC must be a custom role group (for example `SignOps Exchange Recipient Read`) with built-in **View-Only Recipients** plus a custom management role **parented on Mail Recipients** stripped to **only** `Get-RecipientPermission`. Do **not** assign Exchange Administrator, Exchange Recipient Administrator, Global Reader, or full Mail Recipients. Grant with `scripts/grant-m365-exchange-read.ps1` on Windows, macOS, or Linux with a desktop browser. Set `M365_EXCHANGE_ORGANIZATION` to the primary `*.onmicrosoft.com` domain (for example `example.onmicrosoft.com`). Certificate auth is required; client-secret-only installs refuse this step. Design: [shared-mailbox-auto-sync.md](designs/shared-mailbox-auto-sync.md) and [prebuild review](security/shared-mailbox-auto-sync-prebuild-review.md).

### 1.2 Signature push: which M365 paths are real today

| Path | Real & documented? | What it needs | Limits (documented) |
|---|---|---|---|
| **(a) Outlook add-in, event-based activation** (`OnNewMessageCompose` + `body.setSignatureAsync`) | **Yes. Microsoft recommends this path for ISVs.** | Add-in manifest permission **read/write item** (`ReadWriteItem`) is the minimum for `setSignatureAsync` ([Office.Body ref](https://learn.microsoft.com/en-us/javascript/api/outlook/office.body?view=outlook-js-preview)). It needs Mailbox requirement set **1.10** ([req set 1.10](https://learn.microsoft.com/en-us/javascript/api/requirement-sets/outlook/outlook-requirement-set-1-10)). **Admin-managed deployment** goes through M365 admin center → Settings → Integrated apps ([autolaunch](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/autolaunch?tabs=xmlmanifest)). No Graph permission is needed to insert the signature. | "Event-based add-ins work only when deployed by an administrator". If users install them from Marketplace they don't auto-launch, unless the add-in has an unrestricted Marketplace listing ([autolaunch](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/autolaunch?tabs=xmlmanifest)). `OnNewMessageCompose` runs on web, Windows (new and classic), new Mac UI, Android and iOS, and fires on new/reply/forward but not when editing a draft ([event-based activation](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/event-based-activation)). In Outlook on the web and new Outlook, `setSignatureAsync` only works on messages, not appointments. The signature string is capped at 30,000 characters ([Office.Body](https://learn.microsoft.com/en-us/javascript/api/outlook/office.body?view=outlook-js-preview)). The add-in also needs an internet connection to launch ([autolaunch](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/autolaunch?tabs=xmlmanifest)). |
| **(b) Roaming / cloud signatures via API** | **No supported API.** Microsoft: "We have no plans to support roaming signature management in the Microsoft Graph API" and "We recommend that ISVs onboard to the signature API based on event-based hooks." ([Set-OrganizationConfig](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/set-organizationconfig?view=exchange-ps)) | n/a | Graph `mailboxSettings` has **no signature property**. Its properties are archiveFolder, automaticRepliesSetting, dateFormat, delegateMeetingMessageDeliveryOptions, language, timeFormat, timeZone, userPurpose, and workingHours ([mailboxSettings](https://learn.microsoft.com/en-us/graph/api/resources/mailboxsettings?view=graph-rest-1.0)). **So `MailboxSettings.ReadWrite` doesn't give access to signatures.** |
| **(b′) `Set-MailboxMessageConfiguration -SignatureHtml / -AutoAddSignature`** (EXO PowerShell) | **Legacy, conditional.** | `-PostponeRoamingSignaturesUntilLater $true` (org-wide `Set-OrganizationConfig`) turns roaming signatures off for OWA and new Outlook. While roaming is off, admins can use the SignatureHtml/AutoAddSignature parameters ([Set-OrganizationConfig](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/set-organizationconfig?view=exchange-ps)). App-only use requires `Exchange.ManageAsApp` + an RBAC role (see 1.3). **The exact least-privilege role for this cmdlet is UNVERIFIED** ([Find permissions for any cmdlet](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/set-mailboxmessageconfiguration?view=exchange-ps)). | "This parameter doesn't work if the Outlook roaming signatures feature is enabled". The settings "are applied in Outlook on the web only. Some settings also apply to the new Outlook client", not to classic Outlook or other clients ([Set-MailboxMessageConfiguration](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/set-mailboxmessageconfiguration?view=exchange-ps)). It's an org-wide opt-out of a Microsoft default, so **don't build on it**. |
| **(c) Exchange Online mail flow (transport) rule disclaimer** (`New-TransportRule -ApplyHtmlDisclaimerText`) | **Yes. Real, server-side.** | Mail flow rules permission = **Organization Management** role group ([feature permissions](https://learn.microsoft.com/en-us/exchange/permissions-exo/feature-permissions)). For least privilege, assign the **`Transport Rules`** management role to a custom role group ([role groups example](https://learn.microsoft.com/en-us/exchange/permissions-exo/role-groups)). App-only: `Office 365 Exchange Online > Exchange.ManageAsApp` (Application, **tenant-wide admin consent**) + an Entra role or custom role group on the service principal ([EXO app-only auth](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2?view=exchange-ps)). | Applies to messages "that enter or leave your organization", in both directions by default, so it needs an external-recipient condition. To avoid stacking in threads, add an exception that matches unique disclaimer text. HTML, inline CSS, IMG, and sender tokens like `%%DisplayName%%` and `%%Title%%` are supported ([disclaimers](https://learn.microsoft.com/en-us/exchange/security-and-compliance/mail-flow-rules/disclaimers-signatures-footers-or-headers)). If the message can't be modified (encrypted/signed), the fallback is **Wrap** (default), Ignore, or Reject. Don't use Wrap for inbound external mail ([New-TransportRule](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/new-transportrule?view=exchange-ps)). The claim that the disclaimer is "not visible to sender in compose or Sent Items" is **UNVERIFIED**: the pages I fetched don't say it, although it follows from the rule acting in transport. |

### 1.3 EXO app-only scoping controls

- **Entra roles for EXO app-only:** the supported roles include Exchange Administrator, Exchange Recipient Administrator, Global Reader, and others. "You can't customize or scope these roles." Microsoft recommends **custom role groups on a service principal** (`New-ServicePrincipal` + `Add-RoleGroupMember`) when you need to restrict commands or use a write scope ([EXO app-only auth](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2?view=exchange-ps)). For SignOps that means a custom role group that holds only `Transport Rules`, rather than Exchange Administrator.
- **RBAC for Applications** (scope an app to a set of mailboxes with a management scope or administrative unit) "replaces Application Access Policies" ([application RBAC](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac)). It scopes Graph/EWS mailbox-data roles such as `Application MailboxSettings.ReadWrite` and `Application Mail.Read`. **SignOps' recommended paths (add-in and transport rule) need none of those mailbox-data permissions**, so this only matters if someone proposes a mailbox-data permission. In that case, scope it this way and don't grant it unscoped in Entra.

### 1.4 Optional shared-mailbox delegate sync (read-only Exchange)

Off by default (`M365_EXCHANGE_DELEGATE_SYNC=0`). Graph directory sync stays on `User.Read.All` + `GroupMember.Read.All` only and auto-creates shared mailbox employees from the disabled + empty-`assignedLicenses` heuristic (see `docs/designs/shared-mailbox-auto-sync.md`). When (B) is enabled:

| Need | Permission / role | Why this is the narrowest documented option |
|---|---|---|
| App-only `Connect-ExchangeOnline` | Office 365 Exchange Online application permission **`Exchange.ManageAsApp`** | Only documented application permission for unattended EXO PowerShell ([App-only auth](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2)) |
| Read recipients / mailboxes | Built-in **View-Only Recipients** on a custom role group | Read recipient properties; no recipient writes |
| Enumerate Send As | Custom management role **parented on Mail Recipients**, stripped to **`Get-RecipientPermission` only** | `Get-RecipientPermission` is not on View-Only Recipients; you cannot add a role entry that is missing from the parent ([Add-ManagementRoleEntry](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/add-managementroleentry)) |
| Avoid | Exchange Administrator, Exchange Recipient Administrator, Global Reader, full Mail Recipients / Recipient Management | Cannot trim Entra built-ins; unstripped Mail Recipients includes write cmdlets |

Grant with `scripts/grant-m365-exchange-read.ps1` (interactive browser sign-in on Windows, macOS, or Linux with a desktop browser; also available from Connect → Exchange delegates → Show setup steps). Permissions can take a few minutes to propagate after the grant. Worker uses `scripts/exchange-readonly-delegates.ps1` (Get-EXO\* only). Certificate auth required; client secret alone is refused. The first successful Exchange read always returns `exchange_status=preview` (confirm on that same run still only previews). On Directory sync, **Review delegates** opens the live add/remove preview; **Confirm** (or a later sync with `confirm_exchange_delegates=1`) applies delegates only when the plan, current SignOps mappings, and projected shared flags still match the stored preview, including after the org is already confirmed. A stale reviewed fingerprint returns HTTP 409 and stores a fresh preview. Scheduled runs after the first confirm keep applying later Exchange reads under the removal-limit guard. The org is marked confirmed only after a successful apply. Delegate removals above `directory_sync_max_delegate_remove_pct` of mappings on mailboxes in the Exchange plan (default 10%, floor 5) need `allow_delegate_removals=N` on manual sync, where N is at least the number of mappings that would be removed. Removing every mapping on those mailboxes always needs that override. Manual fallback remains `scripts/sync-m365-delegates.ps1`.

---

## 2. Google Workspace

### 2.1 Directory sync (Admin SDK Directory API)

| Action | Scope (exact) | Delegation / role | Source |
|---|---|---|---|
| List users (incl. `orgUnitPath`, name, title, phones) `users.list` | `https://www.googleapis.com/auth/admin.directory.user.readonly` | Directory API calls need admin privileges. Either (a) the service account impersonates an admin via **DWD**, or (b) a **custom read-only admin role is assigned directly to the service account** (any role except Super Admin can be assigned) | [users.list](https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/list) · [credentials / assign admin role to SA](https://developers.google.com/workspace/admin/directory/v1/guides/delegation) |
| List groups `groups.list` | `https://www.googleapis.com/auth/admin.directory.group.readonly` | same | [groups.list](https://developers.google.com/workspace/admin/directory/reference/rest/v1/groups/list) |
| List group members (`includeDerivedMembership` for nested) `members.list` | `https://www.googleapis.com/auth/admin.directory.group.member.readonly` (narrowest) | same | [members.list](https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/list) |
| List OUs for OU → template rules `orgunits.list` | `https://www.googleapis.com/auth/admin.directory.orgunit.readonly` | same | [orgunits.list](https://developers.google.com/workspace/admin/directory/reference/rest/v1/orgunits/list) |

Option (b) above, the admin role assigned to the service account, avoids DWD for directory reads. The fact that it works for Directory reads comes from the credentials guide. The exact privileges needed in a custom role are **UNVERIFIED**.

### 2.2 Signature push (Gmail API)

| Action | Scope (exact) | Delegation | Source |
|---|---|---|---|
| Set the signature on a user's primary send-as (`users.settings.sendAs.update` or `.patch` with `signature`) | **`https://www.googleapis.com/auth/gmail.settings.basic`** | **Org-wide push without each user's consent requires a service account with domain-wide delegation** that impersonates each user. A per-user OAuth consent flow also works, but only for that user's own `me`. | The method accepts `gmail.settings.basic` **or** `gmail.settings.sharing` ([sendAs.update](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings.sendAs/update)). Google's own signature sample uses `GMAIL_SETTINGS_BASIC` ([aliases & signatures guide](https://developers.google.com/workspace/gmail/api/guides/alias_and_signature_settings)). DWD lets apps "access your Workspace users' data without requiring their consent" ([DWD](https://support.google.com/a/answer/162106)). |
| Signatures on **non-primary** aliases | `gmail.settings.basic` (accepted by the method) | **DWD required.** "Addresses other than the primary address … can only be updated by service account clients that have been delegated domain-wide authority." | [sendAs.update](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings.sendAs/update) |
| `gmail.settings.sharing` | **Not needed for signatures.** | Google: "Manage your sensitive mail settings, including who can manage your mail… restricted to administrative use only… service account with domain-wide delegation." It's broader than needed, so **avoid it.** | [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) |

Both settings scopes are classed as **Restricted**. Google says this triggers restricted-scope verification for public apps, plus a security assessment if the data is stored or transmitted server-side ([Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)). Whether an internal-only app that uses DWD in the customer's own project needs that verification is **UNVERIFIED**.

Behaviour: Gmail sanitizes signature HTML before saving it ([sendAs.update](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings.sendAs/update)), so the render engine output should be tested against that sanitization.

**DWD scoping control:** a super admin enters the client ID and an explicit list of scopes, and Google advises "should be appropriately narrow". Changes can take up to 24 h. With multi-party approval enabled, a second super admin has to approve. Google also says to review clients regularly and delete unused ones ([DWD](https://support.google.com/a/answer/162106)). For SignOps, authorize **only** `gmail.settings.basic`, plus the four `*.readonly` Directory scopes if DWD is also used for directory reads.

---

## 3. Requires tenant-wide admin consent / domain-wide delegation

**Microsoft (tenant-wide admin consent)**
- `User.Read.All`: Application and Delegated
- `GroupMember.Read.All`: Application and Delegated
- `Exchange.ManageAsApp` (Office 365 Exchange Online): Application. Only needed for transport-rule automation or app-only EXO PowerShell
- Outlook add-in: **admin-managed deployment** in the M365 admin center is required for event-based activation. This is an admin deployment action, not a Graph consent.
- `Set-OrganizationConfig -PostponeRoamingSignaturesUntilLater`: org-wide admin setting (only if path b′ is used, which isn't recommended)

**Google (super admin / DWD)**
- DWD client entry with `https://www.googleapis.com/auth/gmail.settings.basic`. Required for org-wide signature push and for any non-primary alias.
- Directory reads: either DWD with `admin.directory.user.readonly`, `admin.directory.group.readonly`, `admin.directory.group.member.readonly`, and `admin.directory.orgunit.readonly`, **or** a read-only admin role assigned directly to the service account.

## 4. Avoid (broader than SignOps needs)

| Avoid | Why / use instead |
|---|---|
| `Directory.Read.All`, `Directory.ReadWrite.All` | Graph cautions that Directory permissions "grant broad access". Use `User.Read.All` + `GroupMember.Read.All` ([permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference)) |
| `User.ReadWrite.All`, `Group.ReadWrite.All`, `GroupMember.ReadWrite.All`, `Group-NestingSupport.ReadWrite.All` | SignOps only reads the directory |
| `Group.Read.All` | Also reads group conversations, calendars, and files. Use `GroupMember.Read.All` |
| `MailboxSettings.ReadWrite` (esp. Application) | Gives no access to signatures, since `mailboxSettings` has no signature property ([mailboxSettings](https://learn.microsoft.com/en-us/graph/api/resources/mailboxsettings?view=graph-rest-1.0)). If one is ever granted, scope it with RBAC for Applications |
| `Mail.ReadWrite`, `Mail.Send` (Application) | Not needed for either signature path |
| Exchange Administrator / Global Administrator Entra role on the EXO app | Use a custom role group containing only `Transport Rules` ([EXO app-only auth](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2?view=exchange-ps)) |
| Add-in permission `ReadWriteMailbox` | `setSignatureAsync` only needs `ReadWriteItem`. That ReadWriteMailbox is broader is general knowledge and wasn't checked on a fetched page for this map |
| Gmail `https://mail.google.com/`, `gmail.modify`, `gmail.readonly`, `gmail.compose` | These read or send mail. Use `gmail.settings.basic` ([Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)) |
| Gmail `gmail.settings.sharing` | Covers delegation and forwarding-class settings and isn't needed for signatures |
| `admin.directory.user`, `admin.directory.group`, `admin.directory.group.member`, `admin.directory.orgunit` (write) | Use the `.readonly` variants |
| `https://www.googleapis.com/auth/cloud-platform` | Listed as accepted on `users.list` but far broader |
| Super Admin on the service account | Not assignable anyway. Use a custom read-only role ([credentials guide](https://developers.google.com/workspace/admin/directory/v1/guides/delegation)) |

## 5. Recommendation: M365 signature path

1. **Primary (Phase 2): Outlook add-in with event-based activation** (`OnNewMessageCompose` + `setSignatureAsync`, `ReadWriteItem`, admin-managed deployment, targeted to the pilot group first). This is the path Microsoft explicitly points ISVs to, and the signature shows in compose and the sent copy. It needs **no** Graph mailbox permission: the add-in fetches the rendered HTML from SignOps for the signed-in user. Limits: it depends on the client (requirement set 1.10, internet connection, messages only on web/new Outlook), and it isn't enforcement.
2. **Phase 3 enforcement: an EXO transport-rule disclaimer** for the legal notice and the `SIGNOPS-LEGAL` dedup marker, using the documented "except if body contains unique text" exception. Use app-only `Exchange.ManageAsApp` with a custom role group holding only `Transport Rules`, or have IT apply the rule manually. Remember the Wrap fallback on encrypted mail.
3. **Don't build on roaming-signature APIs** (there are none) or on `Set-MailboxMessageConfiguration -SignatureHtml`. That route only works if the tenant opts out of roaming signatures org-wide, and it only covers OWA and part of new Outlook.

**Google:** a service account with DWD limited to `gmail.settings.basic` for `sendAs.patch`, plus read-only Directory scopes, preferably through a custom read-only admin role on the service account. Pilot with 10–20 users, as the plan says.

## 6. Open / UNVERIFIED items

- Whether `GroupMember.ReadBasic.All` exists. It's on the transitiveMembers page but missing from the permissions reference.
- The least-privilege EXO role for `Set-MailboxMessageConfiguration` (not recommended anyway).
- The exact privileges a Google custom admin role needs for Directory reads by a service account.
- Whether transport-rule disclaimers are hidden from the sender's Sent Items. Not stated on the fetched pages.
- Whether Google restricted-scope verification applies to an internal, customer-owned DWD service account.
