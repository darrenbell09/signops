# Shared mailbox auto-sync pre-build security & architecture review

> **Phase 6 (v0.6.0) pointer:** references to `SIGNOPS_ADMIN_TOKEN` and bearer upload in this review are historical for pre–v0.6.0. Console and API access are IT sign-in only; see [`docs/PROJECT_PLAN.md`](../PROJECT_PLAN.md) Phase 6 and [`phase6-signin-only-prebuild-review.md`](phase6-signin-only-prebuild-review.md).

Scope: `docs/designs/shared-mailbox-auto-sync.md` (authoritative). Applies to Graph-only auto-add of shared mailbox employees **(A)** and opt-in Exchange Online read of Send As / Send on Behalf **(B)** before any implementation. Auth, CSRF, session, directory lease, and the mass-deactivation guard in `app/directory_sync.py` stay fail-closed; this phase must not weaken them.

Existing code cited: `app/providers/directory_m365.py`, `app/directory_sync.py` (`apply_snapshot` + deactivation guard), `app/services.py` (shared mailbox delegates), `app/outlook_addin.py`, `app/connect_guide.py`, `scripts/sync-m365-delegates.ps1`, `app/config.py`, `app/models.py` (`Employee`, `SharedMailboxDelegate`).

Placeholders in this review are `example.com` / `example.onmicrosoft.com` only. No real tenant names.

**Result: Pass with changes.** Direction is sound (Graph heuristic with no-promote-existing; Exchange opt-in and read-only; no device code). The design as written must not be coded until the REQUIRED changes in §7 are applied. Two of those are High: the mass-deactivation guard would be bypassed, and the custom Exchange role cannot be parented the way the design describes.

---

## 1. Trust boundaries

| Surface | Trust | Control |
|---|---|---|
| Microsoft Graph `GET /users`, `GET /groups`, paging `@odata.nextLink` | Untrusted directory truth | App-only cert (preferred) or client secret; exactly `User.Read.All` + `GroupMember.Read.All`; `require_api_url` already pins `graph.microsoft.com` / `/v1.0/` (`app/providers/directory_http.py`, `app/providers/directory_m365.py`). `$select` must include every heuristic field; a missing property is unknown, not false/empty. |
| Entra token endpoint `login.microsoftonline.com/{tenant}/oauth2/v2.0/token` | Untrusted IdP | Tenant GUID from config; Graph scope is `https://graph.microsoft.com/.default` only. Exchange must request a **separate** token for `https://outlook.office365.com/.default` (module-internal). Never reuse a Graph access token for EXO. |
| Exchange Online PowerShell V3 (optional, env-gated) | Untrusted mailbox metadata + hostile cmdlet surface | Off by default (`M365_EXCHANGE_DELEGATE_SYNC=0`). Certificate only (no client secret). `Exchange.ManageAsApp` **plus** a valid custom RBAC construction (see §4). Worker allowlists Get-EXO\* only. Subprocess is `pwsh -File` with a checked-in script; no `-Command`, no `shell=True`. Fail-closed: missing binary, connect error, or cmdlet denied → **do not** write delegates. |
| SignOps SQLite/Postgres `employees` / `shared_mailbox_delegates` | Trusted after validation | Sync never deletes employees (today: deactivate only). Guard must use the **post-heuristic seen set**, not raw Graph ids. Delegate replace is org-scoped, no self-delegate, shared cannot be a delegate (`app/services.py`). |
| Outlook add-in `GET /api/addin/outlook/signature?from_email=` | Untrusted caller token | Existing NAA verification + `caller_may_use_shared_mailbox` (`app/outlook_addin.py`). Auto-created shared rows with no delegate mapping stay fail-closed (403). Must not start serving a colleague's personal signature because a leaver was mis-flagged. |
| Admin Connect UI / `/api/connect/*` | Admin session, setup cookie, or bearer | Existing `admin_gate` (`app/auth.py`); SSO unsafe methods need `X-CSRF-Token` + Origin + Sec-Fetch-Site (`app/sso.py`); setup-mode connect already copies that CSRF pattern (`app/connect_guide.py`). Status returns names and booleans, never cert PEM private keys or tokens. |
| Grant script `scripts/grant-m365-exchange-read.ps1` (proposed) | Interactive Entra **and** EXO admin on an IT machine with a browser | Same Cloud Shell / WSL / Linux / non-interactive / device-code refusals as `m365_script()` in `app/connect_guide.py`. Never posts Exchange tokens to SignOps. Graph easy-connect script stays two Graph roles only. |
| Manual `scripts/sync-m365-delegates.ps1` | Interactive EXO admin + SignOps admin token | Existing model. HTTPS (or loopback HTTP) to SignOps. Token from SecureString / env; never printed. WhatIf + opt-out. Must not invent a public create API. |
| `pwsh` child process on the SignOps host | Same privilege as the SignOps uid (Dockerfile 10001) | Argv-only parameters; cert path confined to `M365_CLIENT_CERT_PATH`; organization is a validated `*.onmicrosoft.com` domain, never a URL. Stdout JSON size-capped; stderr scrubbed before `DirectorySyncRun.error`. |
| Default Docker image (`Dockerfile`) | No Exchange tools | Image stays without `pwsh` / `ExchangeOnlineManagement`. Env=1 without the tools is `unavailable`, not `connected`. |

---

## 2. Threat model

| ID | Threat | Sev | Required control |
|---|---|---|---|
| T1 | **False shared-mailbox promotion of leavers.** A disabled former licensed user (licenses stripped) is treated as a SharedMailbox. Existing people in SignOps must not become shared; never-synced leavers and rooms/equipment can still be **created** as shared on first (A) run. | High | Keep the design's no-promote rule for existing `is_shared_mailbox=false` + `shared_mailbox_sync=auto`. **Do not** CSV-adopt a Graph candidate onto an existing non-shared row (conflict instead). Treat `assignedLicenses` / `accountEnabled` as unknown when the property is absent from the Graph object even if `$select` listed it — skip the candidate path. `exclude` always wins. Re-hire: if Graph later returns an **enabled** Member, clear `is_shared_mailbox` unless `force` (otherwise a false create can never become a person, and they cannot be a delegate). Mass-create guard for new shared candidates (mirror `directory_sync_max_deactivate_pct` / `allow_deactivations`). |
| T2 | **Mass deactivation via heuristic + omit-from-seen.** Today the guard in `apply_snapshot` uses `returned_ids` from `snapshot.people` **before** apply (`app/directory_sync.py`). The design then omits existing non-shared candidates from `seen_ids`, so they deactivate **without** counting as `pending`. A license-strip of >10% of the roster would offboard everyone in one scheduled run (`allow_deactivations=0`). | High | Compute the deactivation guard on the **effective seen set** after heuristic / `auto`/`exclude`/`force` classification, **before any write**. Same `not returned_ids` empty-snapshot rule. Tests must prove a 20-of-40 license-strip of existing people fails the run and changes nothing. |
| T3 | **Exchange write if RBAC is over-granted or the custom role is built wrong.** `Exchange.ManageAsApp` only opens the door; Exchange RBAC decides cmdlets. The design's "parent `View-Only Recipients` + add `Get-RecipientPermission`" is **not possible** (see §4). A child of `Mail Recipients` that is not stripped includes `Set-Mailbox`, `Add-RecipientPermission`, `Remove-RecipientPermission`. | High | Correct construction in §4. Grant script must print `Get-ManagementRoleEntry` of the custom role and refuse to add the service principal if any `Set-`/`Add-`/`Remove-`/`New-` (except `New-ServicePrincipal` used by the admin, not the app) remains. Worker script contains no mutating cmdlets; static tests fail the tree if `Set-`/`Add-`/`Remove-`/`New-` appear in `scripts/exchange-readonly-delegates.ps1`. Defense in depth, not a substitute for RBAC. |
| T4 | **Secret leakage** (cert, cert password, client secret, admin token, EXO/Graph access tokens) via argv, logs, `DirectorySyncRun.error`, Connect UI, grant/manual scripts. | High | No secrets on argv. Cert password only via env or in-process `SecureString`. Never log tokens. Connect status: names, GUIDs, booleans — not PEM private keys (`app/connect_guide.py` already serves **public** PEM only on prepare). `DirectorySyncRun.error` stays admin-safe (`safe_error_code` style); scrub pwsh stderr. Manual script already avoids printing `SIGNOPS_ADMIN_TOKEN` — keep that. Exchange JSON stdout is mailbox SMTPs, not tokens; cap size. |
| T5 | **Connect UI CSRF / auth** enabling Exchange, rotating certs, or displaying a grant script that an admin then runs. | High | New Connect routes inherit `_require_admin_or_setup` + existing CSRF (`app/sso.py` `csrf_ok`, setup-mode copy in `connect_guide.py`). Console mutations go through `api()` / `rawFetch` (`static/common.js` sends `X-CSRF-Token` on unsafe methods). Viewers stay read-only. **Worker enablement is env-only** (`M365_EXCHANGE_DELEGATE_SYNC=1`); AppMeta is a display ack that the grant script ran, never an enable bit. No new public `/api/connect/*` path. Graph prepare script **must not** grow `Exchange.ManageAsApp` into the `foreach` role assignment. |
| T6 | **Subprocess injection** when calling `pwsh`. Concatenating organization / path / app id into `-Command`, `shell=True`, or unsanitized env. | High | `subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-File", script, ...], shell=False)` only. Script path is the checked-in file under `scripts/`. `-AppId` is a GUID. `-Organization` matches `^[a-z0-9]([a-z0-9-]*[a-z0-9])?\.onmicrosoft\.com$` (plus documented GCC/DoD/China environment **names**, never a URI). `-CertificateFilePath` is the resolved `M365_CLIENT_CERT_PATH` (no `..`, must be a file). Timeout + kill process group. |
| T7 | **SSRF** via EXO module (`-ConnectionUri`, `-AzureADAuthorizationEndpointUri`, attacker `Organization`, Graph paging already guarded). | High | Do not pass `ConnectionUri` / `AzureADAuthorizationEndpointUri` from config or UI. Pin `Connect-ExchangeOnline` to cert + AppId + Organization. `ExchangeEnvironmentName` only from an allowlist if a sovereign cloud is ever needed (default commercial). Graph paging stays on `require_api_url`. Organization is a domain, not a URL — Microsoft requires the primary `.onmicrosoft.com` domain for app-only connect ([App-only authentication](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2)). |
| T8 | **Fail-open if Exchange is missing** (no `pwsh`, no module, 403 cmdlet, timeout) while UI shows Connected and/or delegates are cleared. | High | Env off → status `off`, skip subprocess. Env on + missing tools / connect / cmdlet denied / non-zero / invalid JSON → status `missing_permission` or `unavailable`; **leave delegates unchanged**; Graph apply already committed. Overall run must **not** look like Exchange succeeded: persist `exchange_status` on the sync run or a sibling field the Connect / Directory UI reads. Empty successful snapshot is allowed only when the script completed with zero cmdlet errors. |
| T9 | **Partial Exchange snapshot full-replaces delegates to empty.** `Get-EXORecipientPermission` tenant dump fails mid-way, or `-Identity $null` returns everything / nothing (Microsoft documents that a non-existent/`$null` Identity behaves like “all”). Per-mailbox fallback in the manual script already warns and skips. | High | Script exit non-zero on any cmdlet error. Python applies **nothing** unless `ok: true` and `errors: []`. Replace delegates only for mailboxes present in a complete snapshot. Never call Get-EXO\* with empty Identity. Do not treat “0 permissions” as success if mailbox enumeration also failed. |
| T10 | **Privilege escalation via add-in From:** a false shared row plus env allowlist or a bad delegate replace lets a caller fetch another person's signature. | High | Keep `caller_may_use_shared_mailbox` fail-closed (`app/services.py`, `app/outlook_addin.py`). Auto-sync must not write delegates for RoomMailbox / EquipmentMailbox / UserMailbox flagged as shared. UserMailbox Send As may update **delegates only**, never `is_shared_mailbox`. Regression: create-via-sync still 403 without a mapping. |
| T11 | **Host compromise of the directory cert now includes Exchange.** Same PEM used for Graph JWT and `Connect-ExchangeOnline`. Microsoft: anyone with the cert and private key can use every permission granted to the app ([App-only authentication](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2)). | Med | Accept reuse **only** with the stripped custom role. Document that SignOps host compromise becomes Graph read **and** recipient-ACL read. Do not also grant Entra Exchange Administrator / Recipient Administrator / Global Reader. CNG note: EXO app-only does not support CNG certs; Python PKCS8 PEM must be converted to a CSP/PFX form the module accepts, temp file mode 0600, deleted after, password not on argv. |
| T12 | **Device-code / Cloud Shell fallback** on grant or Connect-ExchangeOnline interactive scripts. Existing Graph script already refuses Cloud Shell, WSL, Linux, non-interactive, non-`InteractiveBrowser` (`app/connect_guide.py` `m365_script` + `_assert_safe_script`). | High | Grant script copies those guards for **both** `Connect-MgGraph` and `Connect-ExchangeOnline`. `_assert_safe_script` must keep banning `UseDeviceCode` / “device authentication”. Do not embed the grant script inside Graph prepare. |
| T13 | **Joiner / rules side effects.** New shared rows go through `rules.assign_joiners` in the same Graph transaction (`app/directory_sync.py`). Rooms/leavers get default templates and appear in group membership (transitive members include disabled users). | Med | Accept joiner assignment (signatures for shared mailboxes are intended). Do not activate Gmail push for `is_shared_mailbox` rows (Google path unchanged; out of scope). People UI must show the shared badge so IT can `exclude`. |
| T14 | **Manual script create-missing without a create API.** There is no `POST /api/employees` (`app/main.py` has PATCH, import, delegates PUT only). A new general create endpoint is an authz/CSRF surface and, without `external_id`, collides with the next Graph sync (CSV adopt / conflict). | High | Prefer **(A)** as the only auto-create path. If the manual script must create: dedicated admin-only POST, CSRF-gated, `is_shared_mailbox=true`, `source=m365`, `external_id` = Exchange `ExternalDirectoryObjectId` (Graph object id), email validated, `-WhatIf` / `-SkipCreateMissing`. Do not POST a CSV row and hope sync heals it. |
| T15 | **Connect / status XSS and HTML sinks** for mailbox names, Exchange error strings, script text. | Med | Render tenant strings with `el()` / `textContent` (`static/common.js`). Script blocks stay `<pre>` text. No `innerHTML` for Graph/Exchange errors. Same CSP as UI v6 (`app/security_headers.py`). |
| T16 | **Scheduled sync timeout / lease loss leaving a half-applied Exchange replace.** `directory_sync_timeout_seconds` is 900; lease TTL default 120 with keep-alive (`app/config.py`, `app/directory_sync.py`). A tenant-wide `Get-EXORecipientPermission -ResultSize Unlimited` can exceed either. | Med | Graph `apply_snapshot` **commits first**. Exchange is a second step under the same directory lease (so it does not race People PUT) with lease renewal and its own timeout. Exchange exception must not roll back Graph and must not apply a partial delegate replace. Scheduled runs keep `allow_deactivations=0` (`app/scheduler.py`). |
| T17 | **`shared_mailbox_sync` / `force` privilege.** PATCH already forbids extra fields (`EmployeeUpdate` `extra=forbid`). A free-string column plus viewer PATCH would let a read-only user force-share. | Med | Enum `auto\|exclude\|force` only, server-validated. Unsafe methods already require console admin + CSRF (`app/sso.py`). Audit `shared_mailbox_sync` changes like `shared_mailbox_flag_changed`. `force` still requires the object to appear in Graph with mail (design). |
| T18 | **Graph permission creep.** Adding `assignedLicenses` to `$select` is fine under `User.Read.All` ([user resource](https://learn.microsoft.com/en-us/graph/api/resources/user?view=graph-rest-1.0) — property requires `$select`, not a new role). Temptation: `MailboxSettings.Read` / `userPurpose` for rooms vs shared. | Med | Stay on two Graph application roles unless (B) is opted in. `mailboxSettings` cannot be returned in a user **collection** anyway ([list users](https://learn.microsoft.com/en-us/graph/api/user-list?view=graph-rest-1.0)). Out of scope stands. |

---

## 3. Architecture decisions

Each item is **accept**, **reject**, or **demand** (must land in the design note before coding).

1. **(A) Graph-only auto-add with existing `User.Read.All` + `GroupMember.Read.All`.** **Accept.** Matches `REQUIRED_PERMISSIONS` in `app/providers/directory_m365.py` and `docs/phase2-permissions.md`. `assignedLicenses` on `$select` does not add a Graph role.

2. **Heuristic: mail + Member + `accountEnabled is False` + empty licenses.** **Accept with demands.** It is the least-privilege Graph signal available without `MailboxSettings.Read`. Documented false positives (rooms, equipment, never-synced leavers) are real. **Demand:** missing properties ≠ empty/false (T1). **Demand:** mass-create guard. **Demand:** enabled Member later clears the badge unless `force`.

3. **No-promote-existing under `auto`.** **Accept.** This is the correct fail-closed rule for people already in SignOps. **Demand:** implement it by classifying first, then running the deactivation guard on the effective seen set (T2) — not by omitting from `seen_ids` after the current guard.

4. **`shared_mailbox_sync` = `auto` \| `exclude` \| `force`.** **Accept.** `exclude` always wins is required. **Demand:** enum-validated PATCH; not in `SYNC_FIELDS` except the explicit create/`force` paths.

5. **(B) off by default; Graph still succeeds if Exchange is absent.** **Accept** as fail-closed for **delegates**. **Demand:** distinct `exchange_status`; UI must not show Connected; never clear delegates (T8).

6. **Why not Graph for Send As.** **Accept.** Microsoft documents that Graph cannot query which mailboxes a user has Send As / Send on Behalf on ([Send mail from another user](https://learn.microsoft.com/en-us/graph/outlook-send-mail-from-other-user): “It's not currently possible to use Microsoft Graph to query which mailboxes the authenticated user has permissions for.”). `mailboxSettings` has no recipient-permission property ([mailboxSettings](https://learn.microsoft.com/en-us/graph/api/resources/mailboxsettings?view=graph-rest-1.0)). Do not invent a Graph application API for this.

7. **Entra permission `Office 365 Exchange Online` → `Exchange.ManageAsApp` (application).** **Accept** as the **only documented** application permission for `Connect-ExchangeOnline` ([App-only authentication](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2)). There is no documented `Exchange.ReadAsApp` / `Exchange.RecipientRead` application role for EXO PowerShell. Resource app id `00000002-0000-0ff1-ce00-000000000000`, role id `dc50a0fb-09a3-484d-be87-e023b12c6440` as on that page.

8. **Custom Exchange RBAC instead of Exchange Administrator / Recipient Administrator / Global Reader.** **Accept** the intent. Microsoft recommends custom role groups on the service principal when you need to restrict commands (same Learn page, Option 2: `New-ServicePrincipal` + `Add-RoleGroupMember`).

9. **Custom role parented on `View-Only Recipients` plus `Get-RecipientPermission` copied from `Mail Recipients`.** **Reject.** Microsoft: “You can only add a role entry to a management role if the role entry exists in the role's parent role” ([Add-ManagementRoleEntry](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/add-managementroleentry)). `Get-RecipientPermission` lives on **Mail Recipients**, not View-Only Recipients (community confirmation matches `Get-ManagementRole -Cmdlet Get-RecipientPermission`; View-Only Recipients has `Get-MailboxPermission` but not `Get-RecipientPermission`). **Demand** the construction in §4.

10. **Worker cmdlets: `Get-EXOMailbox`, `Get-EXORecipientPermission`, `Get-EXORecipient` only.** **Accept.** `Get-EXORecipientPermission` is the documented V3 replacement for `Get-RecipientPermission` ([Get-EXORecipientPermission](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/get-exorecipientpermission)). REST cmdlets still evaluate Exchange RBAC. Never `Set-*` / `Add-*` / `Remove-*` / `New-*`.

11. **Shell out to checked-in `scripts/exchange-readonly-delegates.ps1` via `pwsh -File`.** **Accept** with T6/T7/T11 controls. Default image stays lean (**accept**). Client-secret-only installs **must** refuse (B) (**demand**): EXO app-only is certificate-based on the Microsoft page; SignOps Graph already prefers cert (`app/providers/directory_m365.py`).

12. **`M365_EXCHANGE_ORGANIZATION` as an arbitrary “org domain”.** **Demand change.** App-only connect requires the primary `.onmicrosoft.com` domain, not a tenant GUID and not a customer vanity domain ([App-only authentication](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2)). Add an explicit setting, regex-validated. Do not call `GET /organization` (that would add `Organization.Read.All`).

13. **AppMeta as enablement if env is unset.** **Reject.** Worker reads env only. AppMeta may record “grant script acknowledged” for the badge. A CSRF'd Connect toggle must not turn on Exchange reads.

14. **Reuse Graph cert for Exchange.** **Accept** (same host already holds the Graph private key) with T11 documentation. Separate Entra app is nicer isolation but out of scope unless product asks.

15. **Full replace of delegates for mailboxes in a successful Exchange read; no clear on failure.** **Accept** with T9 completeness. Same skip rules as `scripts/sync-m365-delegates.ps1` (unknown trustee, self, shared-as-delegate).

16. **Manual script creates missing shared mailboxes.** **Demand change** (T14). No `POST /api/employees` exists. Prefer (A) as create; otherwise a dedicated m365+external_id create path. Keep `-SkipCreateMissing` and `-WhatIf`.

17. **Connect UI optional Exchange step after Graph validate.** **Accept** as documentation + link to the grant script. **Reject** merging Exchange.ManageAsApp into `m365_script()` / `_assert_safe_script`'s allowed Graph foreach. Copy device-code guards.

18. **Empty title/phone on shared employees; add-in From resolution unchanged.** **Accept.** Add regression tests as the design says.

19. **Google directory unchanged.** **Accept.** Out of scope.

---

## 4. Verdict on the chosen Exchange permission / role

**Question:** is `Exchange.ManageAsApp` + a custom role “from View-Only Recipients + Get-RecipientPermission” the narrowest **documented** option?

**Entra application permission: yes, it is the narrowest documented option** — because it is the **only** documented application permission for unattended `Connect-ExchangeOnline`. Microsoft's page does not offer a read-only EXO application role. Built-in Entra directory roles (Exchange Administrator, Exchange Recipient Administrator, Global Reader, Global Administrator) “can't customize or scope” ([App-only authentication](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2) Option 1). Option 2 (custom role group on the service principal) is the documented least-privilege path.

**Exchange RBAC construction as written: no, it is not valid, therefore it is not the narrowest option.** You cannot add `Get-RecipientPermission` to a child of View-Only Recipients. Coding the grant script that way will fail at `Add-ManagementRoleEntry`, and a panicked fallback of “just assign Mail Recipients / Recipient Management” would grant writes (`Set-Mailbox`, permission changes) — T3.

**Required construction (documented pattern, parent-constraint honoured):**

1. Entra: Office 365 Exchange Online application role `Exchange.ManageAsApp` only (not Mail.Read / Mail.Send / mailbox-data RBAC-for-Applications roles).
2. Exchange service principal: `New-ServicePrincipal -AppId <application-id> -ObjectId <enterprise-application-object-id>` — Microsoft warns not to use the **app registration** object id ([App-only authentication](https://learn.microsoft.com/en-us/powershell/exchange/app-only-auth-powershell-v2)).
3. Custom **role group** (name owned by SignOps docs, e.g. `SignOps Exchange Recipient Read`) containing:
   - Built-in **View-Only Recipients** (read recipient properties; includes the Get-Mailbox / Get-Recipient entries the EXO V3 Get-EXOMailbox / Get-EXORecipient cmdlets map to; no recipient writes). Microsoft allows “any combination of built-in and custom roles” on that custom group.
   - A **custom management role** whose **parent is Mail Recipients**, then **remove every role entry except `Get-RecipientPermission`**. This is the documented way to grant Send As enumeration without Mail Recipients writes (same parent-entry rule as [Add-ManagementRoleEntry](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/add-managementroleentry); this is also how View-Only Organization Management is commonly extended for Send As in Exchange Online).
4. `Add-RoleGroupMember` of the **service principal** to that group. Do not assign Exchange Administrator, Exchange Recipient Administrator, Global Reader, or the full Mail Recipients / Recipient Management roles.
5. Grant script **verifies** `Get-ManagementRoleEntry` on the custom role is exactly `Get-RecipientPermission` (and that View-Only Recipients is present on the group) before adding the member.
6. SignOps worker still never emits mutating cmdlets.

**Narrower options considered and rejected (with sources):**

| Option | Why not |
|---|---|
| View-Only Recipients alone | No `Get-RecipientPermission`; Send As stays stale. Design § “Why not View-Only Recipients alone?” is correct. |
| Mail Recipients / Recipient Management unstripped | Write cmdlets. Design correctly rejects. |
| Global Reader Entra role | Tenant-wide Microsoft 365 read; cannot trim. Microsoft Option 1 table. |
| Graph `MailboxSettings.Read` / `userPurpose` | Different problem (mailbox purpose, not Send As); collection query cannot return `mailboxSettings`; out of scope. |
| Graph Mail.Read / Mail.Send / Application Mail.* RBAC | Mailbox data / send, not recipient ACL listing. Broader and wrong. Microsoft also says Graph cannot list those ACLs. |
| EWS / REST Admin API | Not documented as a least-privilege Send As listing API for this product; do not invent one. |

**Certificate:** reuse `M365_CLIENT_CERT_PATH`. Refuse (B) when only `M365_CLIENT_SECRET` is set. EXO app-only does not support CNG certificates; implementation must feed the module a compatible cert object/PFX without putting the password on argv.

---

## 5. Fail-closed invariants implementation MUST preserve

These are additive to the design note's list. If a PR violates any, it fails review.

1. Graph application roles remain exactly `User.Read.All` and `GroupMember.Read.All` unless (B) is opted in by **environment**, in which case the Entra app may add **only** `Exchange.ManageAsApp`. Easy-connect `m365_script()` foreach stays the two Graph roles (`app/connect_guide.py`).
2. `assignedLicenses` and `accountEnabled` participate in the heuristic only when present on the Graph object. Absent → not a candidate. Guests never enter the candidate path (`userType == Guest` still skipped).
3. Existing employee with `is_shared_mailbox=false` and `shared_mailbox_sync=auto` is **never** promoted by Graph heuristic. `exclude` always wins over heuristic. Exchange may set `is_shared_mailbox` only when `source=m365` and `external_id` match (see design **Apply vs type**).
4. Mass-deactivation guard uses the **effective** seen set (post-heuristic). Empty/unusable snapshot still fails the run and writes nothing (`app/directory_sync.py` today: `not returned_ids`). Scheduled sync never passes `allow_deactivations>0`.
5. New shared-candidate creates over the create limit fail the run (nothing created) unless an explicit allow override, analogous to deactivations.
6. Sync never **deletes** employees. Shared rows that remain effectively seen stay `active=True` even when Entra `accountEnabled` is false.
7. `is_shared_mailbox` and `shared_mailbox_sync` are not in `SYNC_FIELDS`. Enabled Member + `auto` **clears** a previously auto-set shared badge (re-hire / conversion). `force` keeps it. PATCH of the badge still does not clear delegates (`app/main.py` today).
8. Exchange worker never mutates Exchange (no Set/Add/Remove/New against EXO).
9. Exchange failure / missing `pwsh` / invalid JSON / non-empty `errors` **never** wipes or replaces SignOps delegates.
10. Delegate apply uses the same invariants as `replace_shared_mailbox_delegates`: same org, both active, no self, shared cannot be a delegate (`app/services.py`). Skip trustees not in SignOps; count them.
11. Secrets only via env / in-process SecureString. Never logged, never in `DirectorySyncRun.error`, never in Connect JSON except the **public** certificate on prepare (existing).
12. Subprocess: list argv, `-File` only, pinned script path, GUID app id, `.onmicrosoft.com` organization, cert path confinement, timeout.
13. No device code, no Cloud Shell grant path, no stored delegated EXO admin credentials (design out of scope — keep it).
14. Add-in From: unauthorized `from_email` remains 403 `shared_mailbox_forbidden` with no existence oracle (`app/outlook_addin.py`). Auto-created shared with zero delegates stays 403 unless env allowlist (existing, treat as IT-explicit).
15. Placeholders in scripts, tests, and docs: `example.com` / `example.onmicrosoft.com` only.
16. Worker enablement is `M365_EXCHANGE_DELEGATE_SYNC=1` only. AppMeta never enables Exchange reads.
17. Graph apply commits even when Exchange fails; Exchange never rolls back Graph; Exchange never applies a partial replace.
18. Do not pass `ConnectionUri` into `Connect-ExchangeOnline`.

---

## 6. Test expectations

Implementation PRs are incomplete without these. Prefer extending `tests/test_directory_sync.py`, `tests/test_directory_m365.py`, `tests/test_outlook_addin.py`, `tests/test_sync_m365_delegates.py`, `tests/test_server_rule.py` (pwsh parser pattern), Connect tests — not a live tenant.

**Graph heuristic / apply (`apply_snapshot`)**

- Disabled + empty `assignedLicenses` + mail + Member, **new** `external_id` → created `active=True`, `is_shared_mailbox=True`, `shared_mailbox_sync=auto`.
- Same Graph shape, **existing** licensed person (`is_shared_mailbox=false`, `auto`) → **not** promoted; deactivation path; **guard sees them as pending**.
- 20 of 40 existing people become disabled unlicensed candidates → run `failed`, **zero** field writes, **zero** deactivations (T2 regression on today's `test_partial_result_over_limit_changes_nothing`).
- `assignedLicenses` key missing despite `$select` → not a candidate (stay skipped / deactivate via not-seen, guard applies).
- `accountEnabled` missing → not a candidate.
- Guest with mail, disabled, no licenses → skipped.
- `exclude` on a candidate → never set shared; omit from seen if only present as disabled candidate.
- `force` + appears in Graph with mail → `is_shared_mailbox=True`, stays active even if heuristic misses (e.g. leftover license).
- `force` but missing from Graph entirely → deactivate like any missing object; guard applies.
- Enabled Member after a previous auto-shared create → badge cleared, still a normal person in snapshot.
- CSV row same email as new shared candidate → **conflict**, no adopt, no silent promote.
- `$select` includes `assignedLicenses` and existing fields; Graph calls remain GET-only; token scope still `https://graph.microsoft.com/.default`.
- Mass-create of N new candidates over limit → failed, nothing created, unless explicit allow.

**Exchange worker / script**

- `pwsh` parser: `scripts/exchange-readonly-delegates.ps1` parses; AST/text forbids `Set-`/`Add-`/`Remove-`/`New-`/`Invoke-Expression`/`-Command`/`UseDeviceCode`/`ConnectionUri`.
- Mock cmdlets: SharedMailbox Send As + GrantSendOnBehalfTo → JSON; UserMailbox delegates without flipping shared flag; rooms/equipment omitted from flag+delegates.
- Python: `ok:false` / non-zero / truncated JSON / extra keys → no DB write to `shared_mailbox_delegates`.
- Python: `pwsh` missing → `unavailable`, Graph run still `success` if apply succeeded, delegates unchanged.
- Subprocess tests: reject `shell=True`; reject `-Command`; reject organization `https://example.com` or a GUID; reject cert path outside configured file.
- Grant script: Cloud Shell / WSL / Linux / non-interactive throw; `_assert_safe_script`-equivalent bans device code; does not assign Graph Mail.\* or Directory.ReadWrite.

**Manual script**

- Existing WhatIf / apply tests in `tests/test_sync_m365_delegates.py` still pass.
- `-SkipCreateMissing` keeps skip behaviour.
- Create path (if kept) uses dedicated API with `external_id`; `-WhatIf` does not POST.

**Connect / CSRF / auth**

- New routes 401/403 without admin; viewers 403 `read_only` on POST; CSRF missing → 403 `csrf`.
- Status payload has no `BEGIN PRIVATE KEY`, no client secret, no access token.
- Graph prepare script still assigns only the two Graph roles (`tests` already cover `_assert_safe_script` — do not loosen it to allow Mail.\*).

**Add-in / renderer**

- Shared employee empty title/phone still renders; add-in 200 for mapped caller, 403 for unmapped colleague, 403 for unknown `from_email` (no oracle).
- Create-via-sync mailbox authorizes only through `shared_mailbox_delegates` or env allowlist.

**UI**

- No `innerHTML` for tenant/Exchange strings in Connect / People / Directory modules (same rule as UI v6 T2).
- Mutations use `api()` (CSRF header), no new raw `fetch()`.

---

## 7. Result: **Pass with changes**

Do not start implementation until `docs/designs/shared-mailbox-auto-sync.md` is amended with the following. After that, (A) and (B) are acceptable for a HIGH-RISK slice.

### REQUIRED design changes before coding

1. **Fix the mass-deactivation guard interaction (T2).** Classify snapshot people (`auto` / `exclude` / `force` / candidate / licensed) first. Run `deactivation_limit` on the effective seen id set. Then write. Do not omit from `seen_ids` after the current `returned_ids` guard — that bypasses it.
2. **Correct Exchange custom RBAC (T3, §4).** Role group = built-in View-Only Recipients **plus** a custom role **parented on Mail Recipients** stripped to **only** `Get-RecipientPermission`. Delete the sentence that adds `Get-RecipientPermission` onto a View-Only Recipients child. Grant script verifies entries before `Add-RoleGroupMember`. Still no Exchange Administrator / Recipient Administrator / Global Reader / full Mail Recipients.
3. **Heuristic fail-closed on missing Graph properties (T1).** `assignedLicenses` must be `$select`ed. Missing key or missing `accountEnabled` → not a candidate. Empty array after a present key → unlicensed.
4. **Mass-create guard** for new shared-mailbox candidates, with an explicit allow override like `allow_deactivations`. First enablement of (A) on a tenant full of rooms/leavers must not silently create thousands of employees.
5. **CSV / email collision:** do not adopt a Graph shared candidate onto an existing non-shared CSV/person row; conflict and skip.
6. **Re-hire / conversion:** enabled Member + `auto` clears auto-set `is_shared_mailbox`. `force` is the IT override.
7. **Exchange organization setting:** primary `.onmicrosoft.com` domain, regex-validated. Not tenant GUID, not vanity domain, not a URL. No extra Graph permission to discover it.
8. **(B) certificate-only.** Refuse Exchange sync when auth is client-secret. Handle PEM→PFX/CSP for EXO without leaking passwords; note CNG unsupported.
9. **Worker enablement = env only.** AppMeta is acknowledgment, not a switch. Connect toggle must not enable the worker by itself.
10. **Graph commit then Exchange.** Distinct `exchange_status` (`off` \| `connected` \| `missing_permission` \| `unavailable`). Failure never replaces delegates. Completeness: script `ok` + `errors: []` or Python applies nothing. No empty-Identity Get-EXO\* calls.
11. **Subprocess and SSRF contract** written into the design (T6, T7, invariant 12 and 18).
12. **Manual create-missing:** either drop it (rely on A) or specify a dedicated admin create API with `source=m365` + Graph/EXO object id. There is no `POST /api/employees` today.
13. **Keep Graph easy-connect script unchanged** (two Graph roles). Separate grant script with device-code / Cloud Shell refusals for both Graph consent and EXO RBAC.
14. **Exchange apply vs type:** `is_shared_mailbox` true only for `RecipientTypeDetails = SharedMailbox`. UserMailbox may refresh delegates. Rooms/equipment: no flag, no delegates.

### Non-blocking follow-ups (may be implementation notes, not merge blockers once the design is fixed)

- People UI copy: rooms/equipment may appear until IT `exclude`s; (B) does not automatically unflag Graph-created rooms unless change 14 is implemented when (B) is on — implement 14.
- Host-compromise blast radius of cert reuse (T11): document in `docs/self-hosted-setup.md` when (B) is written up; no separate Entra app required for this slice.
- Tenant-wide `Get-EXORecipientPermission -ResultSize Unlimited` cost: per-mailbox fallback already exists in the manual script; the worker may use it if the dump fails, still fail-closed if too many mailbox-level errors.

### Out of scope (unchanged)

- Writing signatures or delegates to Exchange.
- `MailboxSettings.Read` / `userPurpose`.
- Device code or stored delegated admin credentials.
- Changing Google directory behaviour.
- Assigning Entra Exchange Administrator to the SignOps app.
