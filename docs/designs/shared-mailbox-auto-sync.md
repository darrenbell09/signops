# Shared mailbox auto-sync (A) + opt-in Exchange delegates (B)

Owner decision: production shared-mailbox handling is automatic, not a manual-only script.
Tier: HIGH-RISK (directory sync that can deactivate records; optional Exchange access).

Amended after `docs/security/shared-mailbox-auto-sync-prebuild-review.md` (**Pass with changes**). All §7 required items are incorporated below.

## Goals

1. **(A) Graph-only auto-add.** Scheduled and manual M365 directory sync creates shared mailbox employees with `is_shared_mailbox=true`, using only existing Graph application permissions: `User.Read.All` and `GroupMember.Read.All`. No new Graph permissions.
2. **(B) Opt-in Exchange read.** When enabled, the same sync also refreshes Send As and Send on Behalf delegates. Off by default. When off, behaviour equals (A) and `scripts/sync-m365-delegates.ps1` remains the manual path (can create missing shared mailboxes via a dedicated admin API).
3. Fail closed. Never write to Exchange. Never print secrets. Never auto-promote a disabled former licensed user into a shared mailbox.

## Trust boundaries

| Surface | Trust | Control |
|---|---|---|
| Microsoft Graph (`/users`, `/groups`) | Untrusted directory truth | App-only cert; only `User.Read.All` + `GroupMember.Read.All`; URL host/path guards; `$select` includes heuristic fields; missing property ≠ empty/false |
| Exchange Online PowerShell (optional) | Untrusted mailbox metadata | Env opt-in; certificate only; `Exchange.ManageAsApp` + narrow custom RBAC (§ below); Get-EXO\* only; `pwsh -File` argv; fail-closed |
| SignOps DB employees / delegates | Trusted after validation | Never delete employees; mass-deactivation **and** mass-create guards on effective sets; shared rows stay active while effectively seen |
| Admin Connect UI / APIs | Admin session or bearer | Existing auth/CSRF; status names/booleans only; AppMeta ack ≠ enable |
| Grant script (`scripts/grant-m365-exchange-read.ps1`) | Interactive Entra/EXO admin | Browser sign-in on Windows/macOS/Linux with a desktop browser; never passes `-Device`; refuse Cloud Shell / WSL without a browser / non-interactive; documented `Get-ConnectionInformation` fields cannot distinguish device code from a browser session; never posts Exchange tokens to SignOps |
| Manual `sync-m365-delegates.ps1` | Interactive EXO admin | Creates via dedicated admin API (`source=m365` + object id); WhatIf + `-SkipCreateMissing` |

## Data model

### `DirectoryPerson`

- Add `is_shared_mailbox: bool = False` (provider-proposed candidate flag only).

### `Employee`

- Keep `is_shared_mailbox`.
- Add `shared_mailbox_sync: str` = `auto` \| `exclude` \| `force` (`server_default='auto'`). Enum-validated on PATCH. Audited. Not in `SYNC_FIELDS`.

### Sync run / status

- Persist `exchange_status` on the directory sync run (or sibling): `off` \| `connected` \| `missing_permission` \| `unavailable` \| `error`. Graph success with Exchange failure still overall success for Graph fields; UI must not show Exchange as Connected.

### Config

- `M365_EXCHANGE_DELEGATE_SYNC=0` (default). **Only** this env enables the worker. AppMeta may record grant acknowledgment for UI copy; it never enables the worker.
- `M365_EXCHANGE_ORGANIZATION` = primary `*.onmicrosoft.com` domain (regex-validated). Not tenant GUID, not vanity domain, not a URL.
- Certificate required for (B). Client-secret-only installs refuse Exchange sync.
- Reuse `M365_CLIENT_CERT_PATH` (PEM→temporary PFX for EXO if needed; mode 0600; delete after; password not on argv).

## (A) Graph heuristic

Candidate when **all** of:

1. `mail` non-empty
2. `userType` is Member (missing → Member; Guest skipped entirely)
3. `accountEnabled` key **present** and value is `False` (missing key → not a candidate)
4. `assignedLicenses` key **present** and value is `[]` (missing key → not a candidate)

`$select` includes `assignedLicenses` (and existing fields). Still only `User.Read.All` + `GroupMember.Read.All`.

### Apply algorithm (order matters)

1. **Classify** each Graph person against DB (`auto`/`exclude`/`force`, candidate vs licensed, create vs update).
2. Build **effective_seen_ids**: ids that will remain active after this run (licensed users kept; shared kept; force kept; **exclude** candidates and **auto non-promote** candidates are **not** effectively seen).
3. Run **mass-deactivation guard** on `active_synced` vs `effective_seen_ids` (same limit/`allow_deactivations` as today). Fail → nothing written.
4. Run **mass-create guard** on new shared candidates (same formula/`allow_shared_creates` override, default 0 on schedule). Fail → nothing written.
5. Write creates/updates/deactivations.
6. Commit Graph apply.
7. If env enables (B), run Exchange step under the same directory lease with renewal; never roll back Graph; never apply partial delegate replaces.

| Case | Behaviour |
|---|---|
| New external_id, candidate, `auto` | Create `active=True`, `is_shared_mailbox=True` |
| Existing `is_shared_mailbox=true`, still effectively seen | Stay active; sync `SYNC_FIELDS`; keep badge |
| Existing non-shared, candidate, `auto` | **Do not promote**; not effectively seen → deactivation path (guarded) |
| `shared_mailbox_sync=force` + appears with mail | Keep/set shared; effectively seen |
| `shared_mailbox_sync=exclude` | Never set shared from sync; disabled-only presence → not effectively seen |
| Enabled Member + `auto` after prior auto-shared | **Clear** `is_shared_mailbox` (re-hire / conversion); stay as normal person |
| Enabled Member + `force` | Keep shared badge |
| CSV/email collision with shared candidate | **Conflict**; no adopt; no promote |
| Missing entirely from Graph | Deactivate if was active synced (guard applies) |

## (B) Exchange read-only delegates

### Permission / role (narrowest documented)

1. Entra application permission: `Office 365 Exchange Online` → `Exchange.ManageAsApp` only.
2. Exchange: `New-ServicePrincipal` using enterprise application **object id** (not app registration object id).
3. Custom role group `SignOps Exchange Recipient Read` containing:
   - Built-in **View-Only Recipients**
   - Custom management role **parented on Mail Recipients**, then strip every entry except **`Get-RecipientPermission`**
4. Grant script verifies `Get-ManagementRoleEntry` and existing service-principal role assignments before `Add-RoleGroupMember`. It assigns `Exchange.ManageAsApp` only after those Exchange checks succeed. Refuses if any Set-/Add-/Remove-/New- entry remains on the custom role.
5. Do **not** assign Exchange Administrator, Exchange Recipient Administrator, Global Reader, or full Mail Recipients.

Worker cmdlets only: `Get-EXOMailbox`, `Get-EXORecipientPermission`, `Get-EXORecipient`. No `ConnectionUri` / `AzureADAuthorizationEndpointUri` from config. Organization = `M365_EXCHANGE_ORGANIZATION`.

### Apply vs type

- `RecipientTypeDetails = SharedMailbox` → may set/keep `is_shared_mailbox` (unless `exclude`) **only when the SignOps row is matched by `source=m365` and `external_id`** (O1). Then replace delegates only after a first-run preview (`exchange_status=preview`) and a later confirm (`confirm_exchange_delegates=1`), subject to the delegate-removal guard (`allow_delegate_removals`; see O2). Checking confirm on the first run still only previews. Confirm applies only when the current plan fingerprint still matches the stored preview (organization, mailbox delegate ids, current SignOps mappings, and projected shared flags), including after the org is already confirmed. A changed plan or a mapping/flag change since the preview is previewed again. Scheduled runs after the first confirm keep applying later Exchange reads under the removal-limit guard. The org is marked confirmed only after a successful apply; a blocked removal does not consume confirm. The removal limit and total-wipe check count mappings on mailboxes in the Exchange plan, so an unrelated CSV mapping does not hide a wipe of Exchange-managed lists. The directory lease is re-checked immediately before apply.
- `UserMailbox` → refresh delegates for a matched row; never set shared flag. Email-only matches on an existing row do not promote. When the match is `m365` + `external_id`, the badge source is `sync` or `exchange`, and `shared_mailbox_sync` is `auto`, Exchange may clear the shared flag. `force` keeps the badge. `exclude` leaves the flag unchanged.
- Room/Equipment → no flag, no delegates from Exchange step.
- Completeness: script must return `ok: true` and `errors: []` or Python applies **nothing**.
- Never call Get-EXO\* with empty Identity.
- Skip trustees not in SignOps; report counts. No self-delegate; shared cannot be a delegate.
  Shared-mailbox trustees and other unresolved trustees appear in preview as
  `skipped_unknown_delegates` (intended). Worker `permissions` lists every `(delegate, right)`
  pair; flat `delegates` stays unique for apply/fingerprint.

### Runtime

- Default image: no pwsh. Env=1 without tools → `unavailable`.
- `subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-File", script, ...], shell=False)` only.
- Checked-in `scripts/exchange-readonly-delegates.ps1`; static tests ban mutating cmdlets / UseDeviceCode / ConnectionUri.

## Manual script + create API

- Prefer (A) for auto-create.
- Dedicated admin POST (CSRF-gated): create shared mailbox employee with `source=m365`, `external_id` = directory object id (stored lower case), `is_shared_mailbox=true`, validated email. Used by `sync-m365-delegates.ps1` when creating missing SharedMailbox rows. When Microsoft 365 is configured, SignOps looks the object id up in Graph and rejects a missing id, an id with empty mail and UPN, or an id whose mail does not match the posted email.
- **Link to Microsoft 365** (O3): admin `POST /api/employees/{id}/link-m365` attaches an Entra object id to an existing shared row so directory sync stops reporting a conflict. Only shared rows can be linked. Relink is allowed. When Microsoft 365 is configured, SignOps looks the object id up in Graph and rejects a missing id, an id with empty mail and UPN, or an id whose mail does not match the row. Linking does not re-run joiner template rules, so an existing template pin stays in place.
- `-WhatIf` / `-SkipCreateMissing` on the script. A successful but empty Send As dump fails closed and does not PUT an empty delegate list. Trustees resolve by SMTP/object id/DN when present, otherwise by a unique `Get-EXORecipient` hit (live `GrantSendOnBehalfTo` often returns names). Ambiguous lookups fail closed. Missing `AccessControlType` is not treated as Allow. If omitted `AccessControlType` leaves zero usable Send As rows for a mailbox that already has SignOps delegates, the script fails closed and does not PUT an empty list.
- Worker Send As reads every in-scope mailbox from `Get-EXOMailbox` (`UserMailbox` and `SharedMailbox`) via per-mailbox `Get-EXORecipientPermission -Identity` (ExternalDirectoryObjectId or PrimarySmtpAddress). Unlimited dumps that include system recipients (`ExchangeOnline-<guid>`, etc.) are not used; out-of-scope Identities are ignored, never R4 errors. A failed lookup for an in-scope mailbox still fails the run.

## Connect UI

- Optional Exchange step after Graph validate: locked one-liner until M365 is connected; then a full-width optional card (Off/On, setup disclosure with grant script + Copy, Advanced for env/pwsh). Directory sync preview runs expose **Review delegates** → live adds/removes → Confirm on the existing `confirm_exchange_delegates=1` path (admin, Origin/CSRF, fingerprint).
- Graph prepare script **unchanged** (two Graph roles only).

## Fail-closed invariants

See pre-build review §5 (all 18). Summary: two Graph roles; heuristic unknown≠empty; Graph never promotes existing rows under `auto` (Exchange may flag SharedMailbox only on `m365`+`external_id` match); guards on effective sets; no Exchange writes; Exchange failure never clears delegates; env-only enable; secrets never logged; argv-only subprocess; add-in stays 403 without mapping.

## Out of scope

- Writing to Exchange; `MailboxSettings.Read`; device code; stored delegated admin creds; Google directory changes; separate Entra app (document cert-reuse blast radius instead).
