# Phase 2d: Outlook add-in (event-based signature insertion)

Status: on main, **off by default**. Verified live in **Outlook on the web** on 2026-10-22 in a
Microsoft 365 test tenant (section 11.1). Classic Outlook on Windows, new Outlook, Mac and mobile
are not yet verified (section 11).

The add-in inserts the SignOps signature when someone starts a new message, reply or forward in
Outlook, and updates it when they change the From account. SignOps renders the signature
server-side from the locked template, exactly as for the Gmail push (2b). By default that is the
signed-in user's own signature; IT can authorize shared mailboxes (section 3.6). The add-in holds
**no Microsoft Graph permission** and never reads mail.

Background: [`phase2-permissions.md`](phase2-permissions.md) sections 1.2 and 5 (why the add-in is the
supported path for Outlook) and [`PROJECT_PLAN.md`](PROJECT_PLAN.md) slice 2d.

---

## 1. Decisions at a glance

| Question | Decision | Why |
|---|---|---|
| Activation | Event-based: `OnNewMessageCompose` + `OnMessageFromChanged` | Compose fires on new, reply, reply all and forward on every Outlook client, including Android and iOS ([event-based activation](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/event-based-activation)). From-changed swaps the signature when the user picks another From account (Mailbox 1.13+; older clients simply never fire it). |
| Appointments (`OnNewAppointmentOrganizer`) | **Not in this slice** | The event exists on web, Windows and new Mac only (not mobile), and on Outlook on the web and new Outlook `setSignatureAsync` works on messages only, not appointments ([Office.Body](https://learn.microsoft.com/en-us/javascript/api/outlook/office.body?view=outlook-js-preview)). The result would differ by client. Easy to add later in the manifest and handler if customers ask. |
| Manifest | **Add-in only (XML) manifest** | "Add-ins that use the unified manifest for Microsoft 365 aren't supported in Outlook on Mac and on mobile devices. To make your add-in available on Mac and on mobile platforms, you must create a second version that uses the add-in only manifest" ([event-based activation](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/event-based-activation), [mobile](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/mobile-event-based)). One XML manifest covers web, new and classic Windows, Mac and mobile; maintaining two manifests buys nothing today. |
| Permission | **`ReadWriteItem`** | The minimum for `body.setSignatureAsync` ([Office.Body](https://learn.microsoft.com/en-us/javascript/api/outlook/office.body?view=outlook-js-preview)) and `item.from.getAsync`. `ReadWriteMailbox` (used by Microsoft's signature sample) is broader and not needed. |
| Deployment | **Central, admin-managed** via Microsoft 365 admin center → Settings → **Integrated apps** → Upload custom apps → *Office Add-in* | "Event-based add-ins work only when deployed by an administrator" ([event-based activation](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/event-based-activation)). No per-user install. Target a pilot group first. |
| Auth | **Nested app authentication (NAA)** with MSAL.js, `acquireTokenSilent` only, for SignOps' own API scope | The only SSO path on every client: legacy Office SSO (`IdentityAPI 1.3`) "isn't supported in Outlook on Android or on iOS" ([Identity API sets](https://learn.microsoft.com/en-us/javascript/api/requirement-sets/common/identity-api-requirement-sets)), while NestedAppAuth 1.1 is GA on Outlook web, Windows, Mac, iOS and Android ([NAA sets](https://learn.microsoft.com/en-us/javascript/api/requirement-sets/common/nested-app-auth-requirement-sets)). Microsoft's sample does exactly this in `OnNewMessageCompose` ([Outlook-Event-SSO-NAA](https://learn.microsoft.com/en-us/samples/officedev/office-add-in-samples/outlook-event-sso-naa/)). |
| Graph | **None** | The token's audience is SignOps' own API, not Graph. SignOps renders from its synced directory (2a). No `Mail.*`, `MailboxSettings.*` or `User.*` permission. |
| Identity | From the **validated token** only (`oid`, then `preferred_username`) | The caller is always the signed-in user. Optional `from_email` may name a **shared** mailbox only when IT has authorized it (section 3.6); personal colleagues stay fail-closed (403). |
| Failure | **Fail safe**: on any error the add-in inserts nothing and completes | On compose, the user's own Outlook signature (if any) stays. On From-changed, a previous SignOps signature is cleared so the wrong brand does not linger. Sending is never blocked. |

## 2. Client support matrix

Sources: [event-based activation](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/event-based-activation),
[mobile event-based](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/mobile-event-based),
[NAA requirement sets](https://learn.microsoft.com/en-us/javascript/api/requirement-sets/common/nested-app-auth-requirement-sets),
[Office.Body](https://learn.microsoft.com/en-us/javascript/api/outlook/office.body?view=outlook-js-preview).

| Client | `OnNewMessageCompose` | NAA (token) | Notes and limits |
|---|---|---|---|
| Outlook on the web | Yes (Mailbox 1.10) | Supported | Only on standard compose surfaces; may not fire for e.g. "RSVP with note" or forwarding a meeting from the calendar. |
| New Outlook on Windows | Yes | Supported | Same surface limits as the web. |
| Classic Outlook on Windows | Yes | Microsoft 365: Version 2409 (Build 18025.20000)+; retail perpetual 2501+; LTSC 2408+ | Needs Windows 10 1903+ / Server 2019 1903+. The handler runs in a **JavaScript-only runtime**: one JS file, no imports, `Office.onReady` not run, absolute fetch URLs, and the JS file must be listed at `/.well-known/microsoft-officeaddins-allowed.json` for SSO/CORS ([SSO/CORS in event-based](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/use-sso-in-event-based-activation)). Older builds have no NAA: nothing is inserted. |
| Outlook on Mac | New Mac UI only | Version 16.89+ | Classic Mac UI is not supported. XML manifest required. |
| Outlook on iOS / Android | Yes, version 4.2352.0+ | Build 4.2433.0+ | XML manifest only. Handler limit 60 s. Not fired for the iOS Share sheet. If the user taps Reply at the bottom of a message the signature is added but only visible in full-screen compose. A draft isn't saved if the user changes nothing. |
| Outlook.com / Gmail accounts in Outlook | n/a | NAA not supported | Out of scope (work accounts only). |

Common limits:

- Fires on new, reply, reply all and forward, **not when reopening a draft** (that would need `OnMessageCompose`, Mailbox 1.12, not available on mobile).
- The signature must be at most **30,000 characters** ([Office.Body](https://learn.microsoft.com/en-us/javascript/api/outlook/office.body?view=outlook-js-preview)); SignOps sanitizes and refuses larger output.
- Needs an internet connection; desktop handlers time out after about 300 s, mobile after 60 s; the user must stay on the item until the handler finishes.
- At most five event-based add-ins run at once and the order between add-ins is not deterministic.
- Any manifest change on an admin-deployed event-based add-in needs the admin to accept it again; users are blocked from the add-in until then ([event-based activation](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/event-based-activation)). SignOps keeps the manifest stable (fixed version, deterministic ID) and bumps the version only for a release admins must pick up.
- The manifest requires **Mailbox 1.5** (`DefaultMinVersion="1.5"` in `VersionOverridesV1_1`) on purpose, even though `setSignatureAsync` is a Mailbox 1.10 API: Microsoft documents that Outlook on Android and iOS "only support up to Mailbox requirement set 1.5" for event-based add-ins, with `setSignatureAsync` enabled there as an exception, and its mobile event-based manifest uses 1.5 ([mobile](https://learn.microsoft.com/en-us/office/dev/add-ins/outlook/mobile-event-based)). A higher manifest requirement would stop the add-in from activating on mobile. If a newer API is ever needed, check for it at runtime in `launchevent.js` (e.g. `Office.context.requirements.isSetSupported("Mailbox", "1.x")` or a feature check) and fail safe, rather than raising `DefaultMinVersion`.
- Manifest version **1.0.1.0** shipped the `Office.onReady()` fix (section 11.1). Version **1.0.2.0** adds `OnMessageFromChanged`, `SupportsSharedFolders`, and shared-mailbox `from_email` support (section 3.6). Version **1.0.3.0** adds `OnMessageRecipientsChanged` and optional internal vs. external signature rules (section 3.8). **Admins who already deployed an earlier version must upload the updated manifest and accept it again** (section 8, step 6); users are blocked from the add-in until they do. Keep `DefaultMinVersion="1.5"` so Outlook Android and iOS continue to load the add-in.

## 3. How it works

```
Outlook compose  --OnNewMessageCompose / OnMessageFromChanged / OnMessageRecipientsChanged-->  launchevent.js
   launchevent.js --NAA acquireTokenSilent(api://<client-id>/access_as_user)--> Outlook (broker) --> Entra ID
   launchevent.js -- item.from.getAsync --> From address
   launchevent.js -- detect compose_type (new | reply | forward; fail-safe → new)
   launchevent.js --GET /api/addin/outlook/signature?from_email=<From>&compose_type=<…>
                    (Authorization: Bearer <token>)--> SignOps
   SignOps: verify token -> caller Employee by oid / UPN
            if from_email is caller (or omitted): caller's signature
            else: only if from_email is an IT-authorized shared mailbox for this caller
            if compose_type is reply|forward AND template.compact_reply_enabled: compact variant
            else: full signature (default; backwards-compatible)
            render + sanitize (cached per employee+variant+internal settings)
            -> {html, email, addresses}  (+ optional internal_mode / internal_domains / internal_html)
   launchevent.js: From in addresses ?
            read To/Cc/Bcc (fail-closed) → pick external html vs internal compact/none
            re-read recipients just before setSignatureAsync (race guard)
            setSignatureAsync(chosen)  : insert nothing (From-changed: clear)
   always event.completed()
```

### 3.1 Add-in files (all served by SignOps, same origin as the API)

| URL | What |
|---|---|
| `/addin/outlook/manifest.xml` | The XML manifest, generated from settings (host, client ID). **Admin only** (console sign-in or admin token). IT downloads it once and uploads it in Integrated apps. |
| `/addin/outlook/commands.html` | Runtime page for web, new Outlook, Mac and mobile: loads Office.js from Microsoft's CDN and `launchevent.js`. |
| `/addin/outlook/launchevent.js` | The handler (MSAL bundled in, one file, no imports, as classic Windows requires), with the host, client ID and tenant prepended as a JSON config line. |
| `/addin/outlook/icon-{16,32,64,80,128}.png` | Plain icons the manifest requires. |
| `/.well-known/microsoft-officeaddins-allowed.json` | Lists exactly the `launchevent.js` URL, so classic Windows lets it use SSO and CORS. |
| `GET /api/addin/outlook/signature` | The one data endpoint (section 4). |

All of these return 404 unless the add-in is enabled and fully configured.

The handler source is `addin/outlook/src/launchevent.js` (readable, about 150 lines). The served
file is `addin/outlook/launchevent.bundle.js`: that source bundled with `@azure/msal-browser`
pinned to exactly 5.25.1 (5.26.0 was a day old when this slice was built, so it waits) by `addin/outlook/build.sh` (esbuild, lockfile with integrity hashes,
`npm ci --ignore-scripts`). Self-hosted installs don't need Node; only someone changing the
handler does. A test checks the bundle's header carries the SHA-256 of the current source and the
MSAL version in `package.json` and `package-lock.json`. SignOps prepends the config line when it
serves the file as `/addin/outlook/launchevent.js` (JSON with `<`, `>` and `&` escaped).

The handler calls `Office.onReady()` once at top level, and `Office.actions.associate` also at top
level (not inside the `onReady` callback). Both are required. In Outlook on the web and new
Outlook, office.js only sets up nested app auth after the add-in has called `Office.onReady()` or
set `Office.initialize`. The classic Windows JavaScript-only runtime doesn't run `onReady`
callbacks, so registering the handler inside one would never register it there (section 11.1).

The MSAL client is created once per runtime and reused across composes, but only while it works:
if `acquireTokenSilent` fails (or returns no token), the handler drops the cached client and the
next compose creates a new one. Otherwise a client that fell back to MSAL's non-nested mode (an
event that fired before office.js had set up nested app auth) would make every later compose in
that runtime fail silently. Guarded by `addin/outlook/test/launchevent.test.js` and the bundle
smoke test.

### 3.2 Token validation (server)

`app/outlook_addin.py` verifies the access token locally, reusing 2e's JWKS cache and RS256
check (`app/sso.py`); no new dependency:

- compact JWT, at most 16 KB; header `alg` must be `RS256`, no `crit`, a `kid`; no `nonce` header (Graph-style tokens can't be verified and are refused);
- signature against `https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys` (cached 1 h, unknown-kid refetch rate-limited);
- `iss` = `https://login.microsoftonline.com/{tenant}/v2.0` and `ver` = `2.0` (the app registration sets `accessTokenAcceptedVersion: 2`);
- `aud` = the add-in client ID; `azp` = the add-in client ID (only our add-in can have requested it);
- `tid` = the configured tenant (single tenant);
- `scp` contains `access_as_user`; app-only tokens (`idtyp=app`, or `roles` without `scp`) are refused;
- `exp`, `iat`, `nbf` with 120 s skew;
- guests refused (`idp` from another issuer, or `acct=1`);
- `oid` must be a GUID and `preferred_username` an email.

Refusals return 401 with a short reason code; the token itself is never logged or echoed.

### 3.3 Lookup and caching (server)

1. Employee with `source = m365` and `external_id = oid` (rows from the 2a Microsoft 365 sync), active.
2. Otherwise exactly one active employee whose `email` equals the token's `preferred_username` (UPN), for CSV-only installs, and only if that row has **no directory identity** (not an `m365` row with an `external_id`). A Microsoft 365 synced row belongs to its object ID alone: a token with a different `oid` and the same UPN (a recreated account, a reassigned address) gets 404 and the log records `linked_to_other_identity`. Google and CSV rows can match by email; Google identities never appear in Entra tokens.
3. Otherwise 404 `no_signature`; inactive people also get 404. Two active rows with the same email also get 404 (ambiguous).

An inactive linked row that shares an email with an active CSV row: the linked person's own token (same `oid`) stops at step 1 and gets 404, with no fallback to the CSV row. A token with a different `oid` and that UPN reaches step 2, which only sees active rows, so it gets the active CSV row's signature (the inactive linked row doesn't make it ambiguous). Remove or deactivate the leftover CSV row if that person should get nothing.

The rendered, sanitized HTML is cached in process per employee + variant + internal settings +
effective sender email for `OUTLOOK_ADDIN_CACHE_SECONDS` (default 300, clamped 0..3600, bounded
at 2,000 entries). Responses carry `Cache-Control: private, max-age=<ttl>`, an `ETag`, and answer
`If-None-Match` with 304. A template or brand-kit change reaches users within the cache time.
The token check runs on every request, cached or not.

Rendering uses the same `build_render_context` + `render_signature` + `sanitize_signature` chain
as the Gmail push (https images and links only, http links refused, scripts and styles
stripped), with the Outlook limit of 30,000 characters. Brand kit resolution runs inside
`build_render_context`: employee assignment → exact sender-domain match → template → organization
fallback. The effective sender is the authorized `from_email` when provided (so a
`preferred_username` on another domain, or a shared/delegated mailbox From:, selects that
mailbox's brand — never the delegate's), otherwise the resolved employee's email. Full,
compact reply/forward, and internal `compact`/`none` signatures share that brand context. A
signature that fails sanitizing is not served (404 `render_failed`); the user keeps their own
Outlook signature.

### 3.4 Fail safe (client)

- Every path ends in `event.completed()`; a guard timer completes the event after 20 s even if a promise never settles.
- Token timeout 10 s (creating the MSAL client plus the silent call): a call that hangs fails with `token_timeout` and drops the cached client, so the next compose starts fresh instead of hanging on it too.
- Fetch timeout 8 s; any network error, non-200, bad JSON or missing field means insert nothing. Token plus fetch limits (18 s) stay under the 20 s guard.
- No interactive sign-in from the event (event code can't show UI; `acquireTokenPopup` is not called).
- If the From address can't be read, nothing is inserted (no fallback to the mailbox owner's address).
- If From is the signed-in user's own address, their signature is inserted. If From is an **IT-authorized shared mailbox** for that user (section 3.6), that mailbox's signature is inserted. Any other From (a personal colleague, an unauthorized shared address) gets HTTP 403 from the API and the add-in inserts nothing; on `OnMessageFromChanged` it also clears a previous SignOps signature so the wrong brand does not linger.
- The client signature is **not** disabled (`disableClientSignatureAsync` isn't called), so a SignOps outage leaves the user's existing Outlook signature in place. `setSignatureAsync` replaces the signature in the item when it succeeds.

### 3.6 Shared and delegated mailboxes (fail closed)

IT can let licensed users who compose **From:** a shared mailbox (for example `support@company.com`) **or** a delegated user mailbox (for example an executive with an EA’s `Send As` / `Send on Behalf`) get that mailbox’s SignOps signature. Without an explicit authorization, personal mailboxes stay locked: an authenticated user can never pass a colleague’s email and read their signature.

**Authorization (server, every request):**

1. Derive the **caller** from the verified token only (`oid`, then `preferred_username`), same as before.
2. Optional query parameter `from_email`:
   - Omitted, or equal to the caller's own SignOps email / `preferred_username` → return the caller's signature (identical to pre-1.0.2.0 behaviour).
   - Different from the caller → **only** return that address's signature when all of the following hold:
     - There is exactly one **active** employee in the **same organization** with that email.
     - That employee is authorized for this caller by **either**:
       - **People UI / admin API:** a `shared_mailbox_delegates` row maps this caller → that mailbox (the target may be a shared mailbox *or* a regular licensed user mailbox; `is_shared_mailbox` is only the People badge and is **not** required for the row to authorize), or
       - **Env allowlist:** `OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES` contains that email (comma-separated). Any authenticated licensed caller in the same org may then request it. Prefer the People UI when you need per-delegate control. **Never** list personal mailboxes here unless you intend every licensed caller to fetch them.
     - Otherwise **403** `shared_mailbox_forbidden` (same response whether the address is unknown, inactive, another org, or a personal colleague — fail closed, no enumeration).

Invariants for delegate rows: a mailbox cannot be its own delegate; inactive / missing / cross-org IDs are rejected; an `is_shared_mailbox` row cannot be assigned *as* a delegate (shared mailboxes do not sign in), but a user mailbox that *has* delegates may still be a delegate of a shared mailbox (for example CEO → `board@`).

The add-in app registration still has **no** Microsoft Graph permission (`Mail.Read`, `MailboxSettings.*`, etc.). Exchange already decides who can *send* as the mailbox; SignOps only decides whose *signature HTML* a token may fetch. The SignOps server is never granted Exchange permissions.

**IT setup:**

1. Create (or sync) an employee row for the shared or delegated mailbox address and assign it a template like any licensed user.
2. On **People**, open **Delegates** for that row: optionally turn on "Treat this address as a shared mailbox" (badge only), pick the licensed users who may insert it, Save. Clearing the badge does **not** remove delegates — manage them explicitly in the same drawer (or `PUT /api/employees/{id}/shared-mailbox-delegates`). `PATCH /api/employees/{id}` with `is_shared_mailbox` only updates the flag. If the mailbox already exists from CSV, use **Link to Microsoft 365** (`POST /api/employees/{id}/link-m365`) so directory sync can match it by Entra object id.
3. Optionally set `OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES` for a small allowlist without per-delegate rows.
4. Optionally sync Exchange Online `Send As` / `Send on Behalf` into SignOps:
   - **Automatic (opt-in):** after each successful M365 directory sync when `M365_EXCHANGE_DELEGATE_SYNC=1` (read-only app-only Exchange on the SignOps host; see [designs/shared-mailbox-auto-sync.md](designs/shared-mailbox-auto-sync.md)).
   - **Manual:** `scripts/sync-m365-delegates.ps1` (preview with `-WhatIf`; interactive browser sign-in on an admin PC; zero Exchange permissions on the SignOps server unless you also enable automatic sync). Creates missing shared mailboxes via `POST /api/employees/shared-mailbox` unless `-SkipCreateMissing`. See [self-hosted-setup.md](self-hosted-setup.md) section 8.
5. Redeploy manifest **1.0.3.0** (section 8, step 6) so clients register `OnMessageFromChanged`, `OnMessageRecipientsChanged`, and `SupportsSharedFolders`.

### 3.5 CORS and CSP

- The API endpoint is bearer-only (no cookies), so it answers CORS with `Access-Control-Allow-Origin: *`, no credentials, `Authorization` as the only allowed request header. The well-known file is what classic Windows checks.
- The add-in pages get their own CSP: scripts only from `'self'` and `https://appsforoffice.microsoft.com` (Office.js), `connect-src 'self' https://login.microsoftonline.com` (MSAL), `frame-ancestors` limited to Outlook's hosts (`https://outlook.office.com https://outlook.office365.com https://outlook.cloud.microsoft https://*.officeapps.live.com`). Everything else keeps the strict console CSP (`frame-ancestors 'none'`).

### 3.7 Compact signatures on replies and forwards (opt-in)

Templates default to the **full** signature on every compose (new, reply, forward) — same as
before. IT can opt in per template:

| Template setting | Default | Effect |
|---|---|---|
| `compact_reply_enabled` | `false` | When true, Outlook replies/forwards get a compact signature (name, title/department, email/phone; no logo/photo/CTA banner). |
| `compact_include_legal` | `false` | When compact replies are on: include the visible legal notice. The hidden dedup marker is still kept whenever a legal notice is active, so the server-side rule does not double-stamp. |

The add-in detects reply/forward via `conversationId` and/or a `Re:` / `Fw:` / `Fwd:` subject
prefix (with a short timeout). Detection failures fall back to `compose_type=new` (full
signature) and never block insertion. Template Studio has toggles plus a Full / Compact reply
live preview.

Admin preview / export: `GET /api/employees/{id}/signature?variant=full|compact` (default `full`).

### 3.8 Internal vs. external signature rules (Outlook add-in only)

IT can set org-level **internal domains** (exact lowercase punycode match; never suffix) and an
**internal signature mode** (`same` | `compact` | `none`) on the Organization brand kit.

| Mode | When every To/Cc/Bcc recipient is on an internal domain | Otherwise |
|---|---|---|
| `same` (default) or empty domain list | External signature (today's behaviour; response omits optional fields) | External |
| `compact` | Compact signature for this person (`internal_html`; reuses `compact_include_legal` / hidden marker) | External `html` |
| `none` | Empty signature (`setSignatureAsync("")`) | External `html` |

**Client fail-closed:** the add-in applies the internal choice only when `internal_mode` is
`compact`/`none` with a non-empty domain list, To/Cc/Bcc all resolve, there is at least one
recipient, every recipient is `user` or `externalUser` with a valid SMTP address, and every
domain **exact-equals** an entry. Empty recipients on a brand-new compose, distribution lists,
Exchange DNs, API errors/timeouts, unresolved typed recipients, and suffix spoofs
(`evil-acme.com` vs `acme.com`) all keep the **external** signature. A re-read of recipients
runs immediately before `setSignatureAsync` so a slower older handler cannot overwrite an
external signature with an internal one. On `OnMessageRecipientsChanged`, if the token/fetch
fails after the message may have gained an external recipient, the add-in restores the last
cached **external** HTML for that `(From, compose_type)` (never another sender's), or clears
the signature when cold — so a stale compact/empty signature cannot block the Phase 3a
Exchange rule from appending the external legal notice.

**Scope:** Outlook add-in only. Gmail signatures are pushed per mailbox and cannot vary by
recipient. No recipient addresses are sent to the server (no new query params, headers, or
recipient logging). Changing org internal settings changes the signature `ETag` so cached 304s
invalidate. **Admins must re-upload manifest `1.0.3.0`** so `OnMessageRecipientsChanged` is
registered on desktop and mobile.

**Known limit:** Outlook may not resolve a recipient the user is still typing into a stable
SMTP `emailAddress` / `recipientType` until resolve completes. Until then the add-in fails
closed to the external signature (prefer showing the full branded signature over accidentally
suppressing it for an unresolved external party).

## 4. The endpoint

`GET /api/addin/outlook/signature` (also `OPTIONS` for preflight). Bearer token required; no
admin token or console session is accepted. Optional query parameters: `from_email` (section 3.6)
and `compose_type` (`new`|`reply`|`forward`, default `new`; unknown values fall back to `new`).
Response (default / `same` / empty domains — byte-identical to earlier releases):

```json
{"email": "ada@contoso.com", "addresses": ["ada@contoso.com"], "html": "<table>…</table>"}
```

When `internal_signature_mode` is `compact` or `none` **and** `internal_domains` is non-empty,
three optional fields are added (`html` remains the external signature for this `compose_type`
and is never empty):

```json
{
  "email": "ada@contoso.com",
  "addresses": ["ada@contoso.com"],
  "html": "<table>…full or reply-compact…</table>",
  "internal_mode": "compact",
  "internal_domains": ["contoso.com"],
  "internal_html": "<table>…compact…</table>"
}
```

For the caller's own signature, `addresses` is the person's SignOps email plus the token's
`preferred_username` when it differs. For an authorized shared mailbox, `addresses` is only that
mailbox's email. The add-in inserts only when the compose From address is one of them. The `ETag`
header hashes the address, variant, HTML, and (when present) the internal fields, and
`If-None-Match` gets a 304. Errors are `{"error": "<code>"}`: 401 with
`WWW-Authenticate: Bearer error="invalid_token"` for any token problem, 400 `invalid_from_email`,
403 `shared_mailbox_forbidden` (unauthorized `from_email`), 404 `no_signature` (unknown,
inactive or ambiguous caller), 404 `render_failed` (the signature failed the sanitizer; nothing
unsafe is ever sent), 503 `jwks_unavailable`.

Read-only; it doesn't write audit rows (it runs on every compose), but refusals are logged at
info level with the reason code only. Admin changes to shared-mailbox flags and delegates are
audited separately (`shared_mailbox_flag_changed`, `shared_mailbox_delegates_set`). Org internal
rule changes are audited as `org_update` (field names only).

## 5. Why not roaming signatures or a Graph mailbox push

- **Roaming (cloud) signatures** in Outlook on the web and new Outlook have no API: Microsoft: "We have no plans to support roaming signature management in the Microsoft Graph API" and "We recommend that ISVs onboard to the signature API based on event-based hooks" ([Set-OrganizationConfig](https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/set-organizationconfig?view=exchange-ps)).
- **Graph** `mailboxSettings` has no signature property ([mailboxSettings](https://learn.microsoft.com/en-us/graph/api/resources/mailboxsettings?view=graph-rest-1.0)), so there is no Graph "push" like Gmail's `sendAs.patch`.
- So Outlook is **pull at compose time** (this add-in) while Gmail is **push** (2b). Both use the same renderer, templates, rules (2c) and sanitizer, so a person gets the same signature in both. A mixed tenant can run both. Server-side enforcement for all clients (transport rules) stays in Phase 3.

## 6. Settings (off by default)

| Variable | Default | Meaning |
|---|---|---|
| `OUTLOOK_ADDIN_ENABLED` | `false` | Master switch. |
| `OUTLOOK_ADDIN_CLIENT_ID` | empty | Application (client) ID of the **add-in** app registration (GUID). Not the directory-sync app. |
| `OUTLOOK_ADDIN_TENANT_ID` | empty | Your Entra tenant ID (GUID); tokens from any other tenant are refused. |
| `OUTLOOK_ADDIN_CACHE_SECONDS` | `300` | Server cache per signature, clamped 0..3600. |
| `OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES` | empty | Optional comma-separated shared mailbox emails any authenticated licensed user in the org may request via `from_email`. Prefer People › Shared mailbox for per-delegate control. Never list personal mailboxes. |

It is active only when enabled, both GUIDs are valid and `PUBLIC_BASE_URL` is `https://`. Otherwise
every add-in URL is 404 and `/api/health` reports `outlook_addin: "off"` or `"misconfigured"`.

## 7. Hosting needs

- The add-in files must be served over **HTTPS with a publicly trusted certificate** from a hostname Outlook clients can reach (including phones off the corporate network). SignOps serves them itself from `PUBLIC_BASE_URL`; no separate static host or CDN.
- **Reverse-proxy split (recommended for internet-exposed installs).** Put a reverse proxy in front of SignOps and expose only what Outlook needs publicly:
  - Public (internet / Outlook clients): `/addin/outlook/*`, `/.well-known/microsoft-officeaddins-allowed.json`, `/assets/*` (signature images), and `/` (SupportUrl probe). The signature API `/api/addin/outlook/signature` is token-protected (NAA bearer) and may also be public.
  - Private (IT networks, or the same host behind proxy auth + SSO): the admin console (`/directory`, `/static/*`) and management APIs (`/api/*` except the add-in signature route). Do not publish `SIGNOPS_ADMIN_TOKEN` or the IT console to the open internet.
- A real pilot needs that public HTTPS front door (reverse proxy + certificate, e.g. a small VM or container service with a free ACME certificate).

## 8. Customer setup (IT, about 15 minutes)

1. **App registration** (Entra admin center → App registrations → New), single tenant, name e.g. `SignOps Outlook add-in`:
   - Authentication → add platform **Single-page application**, redirect URI `brk-multihub://<your SignOps host>` (origin only, no path) ([NAA](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/enable-nested-app-authentication-in-your-add-in)).
   - Expose an API → Application ID URI `api://<client-id>` → add scope `access_as_user` (admins and users, enabled). Then **Add a client application**: the same client ID, with that scope (pre-authorizes the add-in to call itself).
   - Manifest → `"accessTokenAcceptedVersion": 2`.
   - API permissions → **remove the default Microsoft Graph `User.Read`**; then Grant admin consent (the event can't show a consent prompt).
   - No client secret, no certificate.
2. **SignOps settings:** `OUTLOOK_ADDIN_ENABLED=true`, `OUTLOOK_ADDIN_CLIENT_ID`, `OUTLOOK_ADDIN_TENANT_ID`, and `PUBLIC_BASE_URL=https://<host>`. Restart.
3. **Download** `https://<host>/addin/outlook/manifest.xml` while signed in to the console.
4. **Deploy:** Microsoft 365 admin center → Settings → Integrated apps → Upload custom apps → App type *Office Add-in* → upload the file → assign to a pilot group → accept the permissions (*read/write item*). It can take a while (hours, not minutes) before clients pick it up.
5. **Check:** a pilot user opens a new message; the SignOps signature appears. If not, see section 10.
6. **After a SignOps update that changes the manifest** (its `<Version>` goes up, e.g. 1.0.1.0 → 1.0.2.0 for shared-mailbox From switching): download it again (step 3), then Integrated apps → the add-in → Update with the new file, and accept it again. Until then users are blocked from the add-in.
7. **Shared / delegated mailboxes (optional):** on People, open **Delegates**, assign licensed users (and optionally the shared-mailbox badge), or set `OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES`, or run `scripts/sync-m365-delegates.ps1 -WhatIf` then apply (section 3.6).

Users install nothing.

## 9. Security notes

- The caller is always derived from the verified token. Optional `from_email` may name a shared mailbox only under the fail-closed rules in section 3.6; a personal colleague's address always returns 403.
- **Identity is `oid` first, then `preferred_username`.** Synced Microsoft 365 people match `external_id = oid`. Only CSV (or non-M365) rows without a directory identity may fall back to the token's `preferred_username` (UPN). A recreated Entra account with a new `oid` and the same UPN does not inherit the old row's signature.
- **Entra "Assignment required".** On the add-in app registration (Enterprise applications → the add-in → Properties), turn **Assignment required?** on and assign only the pilot / licensed users who should get signatures. Unassigned users cannot obtain a token for the add-in API, even if they can open Outlook.
- Signature HTML is public-facing content anyway (it goes in every email), but the endpoint still requires a token so the roster can't be enumerated, and unauthorized `from_email` values are indistinguishable (403).
- The add-in app registration has no secret and no Graph permission; a stolen token for it only reads that user's own signature (or shared mailboxes IT authorized for them) for about an hour.
- MSAL is pinned by version and integrity hash and bundled; Office.js comes from Microsoft's CDN, as Office requires. MSAL's MIT licence ships next to the bundle in `addin/outlook/THIRD_PARTY_NOTICES.md`.
- CI (`.github/workflows/addin-bundle.yml`, pull requests touching `addin/**`) rebuilds the bundle from the lockfile and fails if it differs from the committed file, so the committed bundle is always exactly what the source and lockfile produce. It then runs `addin/outlook/test/bundle-naa.test.js` against the bundle: the real bundled MSAL must reach office.js' nested app auth initializer only after `Office.onReady()`. A byte-identical rebuild can't catch a logic bug like the one in section 11.1; this test can.

## 10. Troubleshooting

- Nothing inserted: check `/api/health` (`outlook_addin: "on"`), that the From address is the user's primary address, and the client version (section 2). Enable [runtime logging](https://learn.microsoft.com/en-us/office/dev/add-ins/testing/runtime-logging) on classic Windows; the handler logs reason codes only.
- 401 reason codes: `wrong_tenant`, `wrong_audience`, `wrong_client`, `missing_scope`, `token_expired`, `guest_account`, `wrong_token_version` (set `accessTokenAcceptedVersion` to 2).
- 404 `no_signature`: the person isn't in SignOps (run directory sync) or is inactive.
- Outlook on the web: the browser console shows `Your add-in should call "Office.onReady()" or set "Office.initialize" before using Nested App Auth`, and SignOps logs no request to `/api/addin/outlook/signature`. The served script predates the section 11.1 fix; update SignOps, then hard-reload Outlook.

## 11. What only a real tenant can verify

- NAA `acquireTokenSilent` for a custom API scope inside the event runtime on each client (classic Windows JS runtime, new Outlook, web, Mac, iOS, Android), including the self pre-authorization.
- That the token claims match section 3.2 exactly (`azp`, `scp`, `ver`, no `idp` for members).
- The manifest deploys through Integrated apps with only *read/write item*, and mobile picks up `MobileFormFactor`. (A generated manifest passes `npx office-addin-manifest validate`, Microsoft's manifest checker, which lists web, Windows, Mac, iOS and Android; deployment itself is untested.)
- `frame-ancestors` host list for Outlook on the web and new Outlook.
- `setSignatureAsync` replacing an existing client signature on each client, and rendering of the SignOps HTML (tables, https images) in each compose surface.
- Classic Windows JS runtime runs the esbuild ES2017 bundle.
- Office.js and MSAL work under the add-in page's CSP (section 3) on every client; loosen it only for a specific, observed need.

These need an M365 test tenant with a pilot mailbox and the public HTTPS host from section 7.

### 11.1 Live test result (2026-10-22)

**Passed in Outlook on the web**, Microsoft 365 Business Standard test tenant, one licensed pilot
mailbox, SignOps on a temporary public HTTPS test deployment (torn down afterwards):

- `OnNewMessageCompose` fired on a new message; the runtime loaded under the add-in page's CSP and `frame-ancestors`.
- NAA `acquireTokenSilent` for SignOps' own `access_as_user` scope succeeded silently (no prompt) with the self pre-authorization from section 8.
- SignOps' token validation (section 3.2) accepted the token; `GET /api/addin/outlook/signature` returned 200.
- `setSignatureAsync` inserted the signature within about 15 seconds, including the org logo (absolute https URL served from `/assets`) and a clickable https link (website and call-to-action).

Still unverified: classic Outlook on Windows (JavaScript-only runtime), new Outlook, Mac, iOS and
Android; deployment through Integrated apps (the test sideloaded the manifest); replacing an
existing client signature.

**Bug found and fixed.** The first run inserted nothing: the runtime loaded but never called the
API. Root cause: `launchevent.js` never called `Office.onReady()`. In the web runtime office.js
only initializes nested app auth (`window.__initializeNestedAppAuth`) after the add-in has called
`Office.onReady()` or set `Office.initialize`; otherwise it logs a warning and skips the setup.
MSAL's nested operating context then found no NAA bridge (`window.nestedAppAuthBridge is
undefined`), quietly marked itself unavailable, `acquireTokenSilent` failed and the add-in
completed without inserting anything (fail safe, as designed). The committed bundle was not stale:
a clean rebuild was byte-identical, so the existing rebuild-and-diff CI passed. A diagnostic build
worked only because it happened to call `Office.onReady()`. Fix: one top-level `Office.onReady()`
call, as in Microsoft's event-based samples, with `associate` kept at top level. Guarded by
`test_web_runtime_calls_office_onready_before_associate` and the bundle smoke test (section 9).

### 11.2 Shared and delegated mailboxes

Shipped in manifest **1.0.2.0** (section 3.6), extended in **v0.2.1** for delegated user
mailboxes (`Send As` / `Send on Behalf`) alongside shared mailboxes: IT assigns delegates in the
People **Delegates** drawer (badge optional), via the admin API, via
`OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES`, or via `scripts/sync-m365-delegates.ps1` (`-WhatIf`
preview; no Exchange permissions on the SignOps server). The add-in passes `from_email` on
compose and on `OnMessageFromChanged`; the server fails closed without an explicit authorization.
Live verification in a real tenant (compose From a shared or delegated mailbox, switch From,
unauthorized colleague spoof) is still needed on the clients in section 2.
