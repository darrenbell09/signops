# SignOps Phase 2: verification of the UNVERIFIED permission-map items

Source map: [`docs/phase2-permissions.md`](phase2-permissions.md) (main @ 29b1305), section 6.
Checked: 2026-10-21. Only official sources were used: learn.microsoft.com, developers.google.com, support.google.com and knowledge.workspace.google.com, which is where support.google.com/a/answer/1219251 now redirects. Every quote below was taken from a page fetched today. Third-party sites (graphpermissions.merill.net, exchangepermissions.alweys.ch) came up in searches. They were **not** used as evidence, only noted.

| # | Item | Verdict |
|---|---|---|
| 1 | `GroupMember.ReadBasic.All` exists | **Still unclear.** Official API docs name it, but the permissions reference doesn't list it |
| 2 | Least-privilege EXO role for `Set-MailboxMessageConfiguration` | **Still unclear.** Microsoft only documents a tenant query |
| 3 | Google custom admin role privileges for Directory reads by a service account | **Verified in a real tenant** (2026-10-21): Users › Read, Groups Read and Organizational Units › Read are enough for every Directory call SignOps makes. Needs the real customer ID, not `my_customer` |
| 4 | Transport-rule disclaimer is not visible in the sender's Sent Items | **Confirmed** |
| 5 | Restricted-scope verification for an internal, customer-owned DWD service account | **Confirmed with caveats** (internal exemption). Verification **is** required for a SignOps-hosted multi-tenant app |

---

## 1. Does `GroupMember.ReadBasic.All` exist?

**Original claim:** The transitiveMembers API page lists it as least privileged, but it's missing from the Graph permissions reference. Test it in a tenant. Fall back to `GroupMember.Read.All`.

**Verdict: Still unclear.** Official sources disagree.

- In favor: the v1.0 API pages list it as least privileged for both Delegated and Application:
  - [List group transitive members](https://learn.microsoft.com/en-us/graph/api/group-list-transitivemembers?view=graph-rest-1.0) (ms.date 2024-05-20): "Application | GroupMember.ReadBasic.All | Directory.Read.All, Group.Read.All, Group.ReadBasic.All, Group.ReadWrite.All, GroupMember.Read.All, GroupMember.ReadWrite.All"
  - [List group members](https://learn.microsoft.com/en-us/graph/api/group-list-members?view=graph-rest-1.0) has the same table.
- Against: the [Microsoft Graph permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference) (ms.date 2026-09-14) has no entry for `GroupMember.ReadBasic.All`. The only GroupMember.* entries are `GroupMember.Read.All`, `GroupMember.Read.AsGuest` and `GroupMember.ReadWrite.All`. `Group.ReadBasic.All` is also missing there, even though the API pages cite it. Its entry for GroupMember.Read.All reads: "Allows the app to read memberships and basic group properties for all groups without a signed-in user." AdminConsentRequired: Yes / Yes.
- Related point from [Permissions overview](https://learn.microsoft.com/en-us/graph/permissions-overview), "Limited information returned for inaccessible member objects": membership calls return only `id` and `@odata.type` for member types the app can't read. "To read the basic properties of a group's members that are users, User.ReadBasic.All is the least privileged permission." SignOps already holds `User.Read.All`, so user members come back in full.

**How to settle it, read-only, in a test tenant:** list the appRoles and oauth2PermissionScopes of the Microsoft Graph service principal (appId `00000003-0000-0000-c000-000000000000`). You can also try adding the permission under API permissions in the Entra app registration.

**Impact on Phase 2:** none. Keep `User.Read.All` + `GroupMember.Read.All`, the documented and safe baseline. `GroupMember.ReadBasic.All` would only narrow it slightly, so treat it as optional hardening after the tenant check.

**⚠ Security flag (found during this check):** the [List groups](https://learn.microsoft.com/en-us/graph/api/group-list?view=graph-rest-1.0) page currently shows **`Group-NestingSupport.ReadWrite.All`**, a *write* permission, in the "Least privileged" column. `GroupMember.Read.All` is in the "Higher privileged" column for the same API, so it is still a supported permission for `GET /groups`. SignOps must **not** follow that doc row: a write permission for a read-only sync breaks least privilege, and the map already lists Group-NestingSupport.ReadWrite.All under "Avoid".

## 2. Least-privilege EXO role for `Set-MailboxMessageConfiguration`

**Original claim:** the exact least-privilege role for this cmdlet (`-SignatureHtml`, `-AutoAddSignature`) is UNVERIFIED.

**Verdict: Still unclear.** No Microsoft primary page names the role.

- [Set-MailboxMessageConfiguration](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/set-mailboxmessageconfiguration?view=exchange-ps): "You need to be assigned permissions before you can run this cmdlet... To find the permissions required to run any cmdlet or parameter in your organization, see Find the permissions required to run any Exchange cmdlet."
- [Find the permissions required to run any Exchange cmdlet](https://learn.microsoft.com/en-us/powershell/exchange/find-exchange-cmdlet-permissions?view=exchange-ps) gives the method: `$Perms = Get-ManagementRole -Cmdlet <Cmdlet> [-CmdletParameters <Parameter1>,<Parameter2>,...]`, then `$Perms | foreach {Get-ManagementRoleAssignment -Role $_.Name -Delegating $false ...}`.
- Third-party, **not** primary and not relied on: some sites name the "User Options" and/or "Mail Recipients" roles.
- The same cmdlet page re-confirms the reason not to build on it: "This parameter doesn't work if the Outlook roaming signatures feature is enabled in your cloud-based organization."

**To settle it:** in a test tenant run `Get-ManagementRole -Cmdlet Set-MailboxMessageConfiguration -CmdletParameters SignatureHtml,AutoAddSignature`. This is read-only.

**Impact on Phase 2:** none. Path b′ remains "don't build on it". If it is ever used, grant only the role the query returns, through a custom role group on the service principal. Never grant Exchange Administrator.

## 3. Google custom admin role privileges for Directory reads by a service account

**Original claim:** a custom read-only admin role assigned to the service account works for Directory reads, but the exact privileges are UNVERIFIED.

**Verdict: Verified in a real tenant (2026-10-21).** The docs check below named the privileges; a live test then confirmed that they cover every call SignOps makes.

**Real-tenant result.** Test tenant: Google Workspace Business Starter, one customer, 4 users, 1 group, child OUs `/Sales` and `/Engineering`. The service account held only the custom role "SignOps Directory Read" (Users › Read, Groups Read, Organizational Units › Read), assigned directly with scope Entire organization, and called as itself (no `sub`) with only the four `admin.directory.*.readonly` scopes. Results:
- `users.list` (projection basic, `viewType=admin_view`), `groups.list`, `members.list` with `includeDerivedMembership=true` and `orgunits.list type=all` all returned 200. All 4 users, the group with its 3 members and both child OUs (plus Google's own `/Workspace Guests`) came through, with titles and departments mapped.
- No 403 at any point. The role assignment was already in effect at the first attempt, so propagation time wasn't measured.
- **New finding: the customer must be the real ID.** With `customer=my_customer`, Google answered `users.list` with `400 Invalid Input` (reason `invalid`), `groups.list` with `404 Domain not found.` (reason `notFound`), and `orgunits.list` with `404 Not Found`. With the real ID (`C…`) every call succeeded. `my_customer` resolves only for a user caller, so it fails for a service account calling as itself. SignOps now requires `GOOGLE_CUSTOMER_ID` in that mode and checks it before calling Google ([`self-hosted-setup.md`](self-hosted-setup.md) §2.5).
- `orgunits.list` doesn't return the root OU. SignOps now mirrors it as `/`, so users there (the first admin) belong to an OU.

- [Admin SDK credentials guide](https://developers.google.com/workspace/admin/directory/v1/guides/delegation): "You can assign any prebuilt or custom Google Workspace role to a service account, with the exception of the Super Admin role." It also says: "Assign an administrator role only if your app needs to perform domain-wide directory management (such as creating users using the Directory API)."
- [Administrator privilege definitions](https://knowledge.workspace.google.com/admin/users/administrator-privilege-definitions?hl=en) (redirect from support.google.com/a/answer/1219251):
  - General: "Admins can also perform corresponding actions in the Admin API." and "click individual actions (such as Create or Read) to allow only those selected actions."
  - **Users › Read**: "Create / Read / Update ... / Delete" ... "This privilege grants API permissions you can use to perform these operations with the Directory API." "You can let admins perform actions on all users in your account or only users in specific organizational units."
  - **Groups Read**: "Tip: To let admins view a user's groups but not edit them, give them the API privilege by clicking Groups Read API privilege." By contrast, "Admins with the Groups privilege have full control over groups", so don't grant the full Groups privilege.
  - **Organizational Units › Read**: "Organizational Units privileges: Read / Create / Update / Delete ... This privilege grants permissions to perform these actions with the Directory API."

**Least-privilege custom role for SignOps:** Users › Read, Groups › Read, and Organizational Units › Read. Nothing else, and no Create/Update/Delete. Users › Read can be limited to specific OUs, which suits a pilot.

**Tested (2026-10-21, see the real-tenant result above):** `members.list` with `includeDerivedMembership` and `orgunits.list` succeed with only these privileges, and the token requests only the four `admin.directory.*.readonly` scopes.

**Security note:** this route avoids DWD for directory reads. DWD is still needed for `gmail.settings.basic`, but that client entry can then be limited to that single scope.

## 4. Transport-rule disclaimers hidden from the sender's Sent Items

**Original claim:** the disclaimer is "not visible to sender in compose or Sent Items". UNVERIFIED.

**Verdict: Confirmed** by Microsoft primary docs.

- [Create organization-wide signatures and disclaimers (M365 admin)](https://learn.microsoft.com/en-us/microsoft-365/admin/setup/create-signatures-and-disclaimers?view=o365-worldwide) (ms.date 2026-05-07), "Limitations": "Users can't see server-side email signatures in their Sent Items folders." and "You can't insert the signature directly under the latest email reply or forward."
- [Exchange Server equivalent](https://learn.microsoft.com/en-us/exchange/policy-and-compliance/mail-flow-rules/signatures): rules can't "Display server-side email signatures in users' Sent Items folders."
- Compose-time invisibility follows from "a mail flow rule (also known as a transport rule) that adds the required information to messages" ([disclaimers](https://learn.microsoft.com/en-us/exchange/security-and-compliance/mail-flow-rules/disclaimers-signatures-footers-or-headers)). The Sent Items limitation above covers it in practice.

**Doc inconsistency to note (unresolved):** the same M365 page says "You can't embed images in email signatures". The EXO disclaimers page says "You can add images using the IMG tag." Most likely this means linked `<img src=https://…>` works and embedded or inline (CID) images don't, but Microsoft doesn't say so. Test before relying on images in the Phase 3 rule.

**Impact on Phase 2/3:** this supports the current design. The add-in is the user-visible signature (compose and Sent copy). The Phase 3 transport rule is only the enforcement and legal backstop, and it appears at the bottom of the thread, not under the latest reply.

## 5. Restricted-scope verification for an internal, customer-owned DWD service account

**Original claim:** whether an internal-only app using DWD in the customer's own project needs restricted-scope verification is UNVERIFIED.

**Verdict: Confirmed with caveats.** Self-hosted (customer-owned project, own users only) falls under Google's "internal use" exemption. A SignOps-hosted multi-tenant app does **not**.

- [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes): `gmail.settings.basic` is listed under "Restricted scopes". "Restricted: These scopes provide wide access to Google user data and require restricted scope OAuth App Verification" and "If you store restricted scope data on servers (or transmit), then you must go through a security assessment."
- [Restricted scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification), "Exceptions to verification requirements": "If your app is going to be used in any of the scenarios described in the following sections, you don't need to submit it for review."
  - "**Internal use only.** This means the app is used only by people in your Google Workspace or Cloud Identity organization. The project must be owned by the organization, and its OAuth consent screen needs to be configured for an Internal user type."
  - "**Domain-wide installation.** If you plan for your app to only target users of a Google Workspace or Cloud Identity organization and always use domain-wide installation, then your app won't require brand verification. **However, if your app utilizes restricted or sensitive scopes, app verification is required.**"
- [When is verification not needed](https://support.google.com/cloud/answer/13464323?hl=en): "Internal Use apps: The app is only used by people in your Google Workspace or Cloud Identity organization. The project must be owned by the organization, and its OAuth Consent Screen must be configured for internal use."
- [Unverified apps](https://support.google.com/cloud/answer/7454865?hl=en): "Internal apps: if your app is an internal web app for users in the same G Suite domain and the app is associated with a Cloud Organization that all of your users belong to, you don't need to go through verification."

**Ambiguity:** Google's exemption text is written around OAuth consent-screen apps. No fetched page explicitly addresses a DWD service account, which has no user consent screen, in a project owned by the customer's organization. Taken together, the exemption conditions (org-owned project, used only by the org's own users) apply. To be safe, SignOps self-hosted docs should require:
1. A GCP project created inside the customer's own Cloud Organization.
2. The consent screen set to the Internal user type, if one exists.
3. The service account and DWD entry living in that project.

**Impact on SignOps:**
- **Self-hosted first (Phase 2):** no Google verification or security assessment is expected, provided the setup rules above are followed.
- **Hosted multi-tenant (later):** a SignOps-owned project acting on other organizations' users, whether through a Marketplace domain-wide install or DWD, falls outside the internal exemption. The domain-wide installation text says restricted scopes require app verification, and storing or transmitting restricted-scope data server-side triggers the annual security assessment. Plan budget and time for this before the multi-tenant phase. No broader scope is needed; this is a process and compliance cost only.

---

## Least-privilege summary
- No finding requires broader permissions than the map already specifies.
- Flag: one Graph doc row (List groups) recommends the write permission `Group-NestingSupport.ReadWrite.All` as "least privileged". Ignore it and keep `GroupMember.Read.All`.
- Optional narrowing: `GroupMember.ReadBasic.All`, only after tenant confirmation. For Google directory reads, use a custom role with Users/Groups/OU **Read** only (OU-scopable) instead of DWD for directory scopes.
- Open tenant tests, all read-only: (1) Graph service principal permission lookup; (2) `Get-ManagementRole -Cmdlet Set-MailboxMessageConfiguration`; (3) transport-rule IMG behavior (Phase 3). The Google custom-role test (item 3) is done: verified on 2026-10-21.
