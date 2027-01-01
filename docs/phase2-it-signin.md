# Phase 2e: IT sign-in for the admin console (design)

Status: implemented on `feature/it-signin`. **Phase 6 (v0.6.0):** IT sign-in is required for the
console; the shared `SIGNOPS_ADMIN_TOKEN` and `SSO_ALLOW_ADMIN_TOKEN` break-glass path were
removed. See [`PROJECT_PLAN.md`](PROJECT_PLAN.md) Phase 6 and
[`security/phase6-signin-only-prebuild-review.md`](security/phase6-signin-only-prebuild-review.md).
The sections below that describe token-only or break-glass behavior are historical for pre–v0.6.0.

## Why

The console is protected by one shared bearer token. Everyone who uses it is the same person
("it-admin" in the audit log), the token can't be revoked per person, and leaving the company
doesn't remove access. Customers already run Microsoft Entra ID or Google Workspace, so IT
staff should sign in with those accounts, get a named audit trail, and lose access when IT
removes them.

## Decisions

### 1. OpenID Connect, authorization-code flow with PKCE

- **Microsoft Entra ID** and **Google Workspace**, either or both
  (`SSO_PROVIDERS=entra,google`).
- `response_type=code` with PKCE (`S256`), `state`, and `nonce`. No implicit flow, no tokens
  in the URL fragment.
- **Scopes: the minimum per IdP.** Entra: `openid profile` (`profile` carries
  `preferred_username`; the Entra `email` claim is ignored, so it isn't requested). Google:
  `openid email profile` (`email` carries `email` and `email_verified`). No Graph or Google API
  scopes, and the Entra registration keeps no `User.Read`. The access token
  the IdP returns alongside the ID token is discarded unread; it is never stored or logged.
- **Endpoints are fixed in code, not discovered.** Entra:
  `https://login.microsoftonline.com/{tenant}/oauth2/v2.0/{authorize,token}`, keys at
  `.../{tenant}/discovery/v2.0/keys`. Google: `accounts.google.com/o/oauth2/v2/auth`,
  `oauth2.googleapis.com/token`, keys at `www.googleapis.com/oauth2/v3/certs`. Pinning them
  removes a discovery fetch, and with it any way for configuration to steer SignOps at another
  issuer.

### 2. Client credentials: as few secrets as the IdP allows

A server-side (confidential) web app has to authenticate to the token endpoint at both IdPs;
PKCE protects the code but doesn't replace client authentication.

- **Entra: a certificate is recommended** (`SSO_ENTRA_CLIENT_CERT_PATH`, PEM with key and
  certificate, `private_key_jwt` / PS256, the same mechanism as directory sync). Nothing
  shared ever leaves the host. A client secret (`SSO_ENTRA_CLIENT_SECRET`) is the fallback.
- **Google: a client secret is required** (`SSO_GOOGLE_CLIENT_SECRET`). Google web clients
  don't offer a certificate option.
- Secrets come from environment variables only, are held as `SecretStr`, and are never logged,
  returned by the API, or written to the audit log.

### 3. Token validation (no JWT library; `cryptography`, already locked)

Every ID token must pass all of these, or sign-in fails closed:

- Exactly three parts; header `alg` is `RS256` (anything else, including `none` and `HS256`,
  is rejected); `kid` present; no `crit`.
- Signature verified against the IdP's JWKS: RSA key with that `kid`, at least 2048 bits.
  Keys are cached for an hour; an unknown `kid` triggers at most one refetch a minute (key
  rotation without letting junk tokens hammer the IdP).
- `iss` matches exactly (Entra: `https://login.microsoftonline.com/{tenant}/v2.0`; Google:
  `https://accounts.google.com` or `accounts.google.com`).
- `aud` is our client ID (a list must contain it and name us in `azp`).
- `exp`, `nbf`, `iat` checked with two minutes of clock skew.
- `nonce` equals the one stored for this login attempt (constant-time compare).
- **Entra:** `tid` equals `SSO_ENTRA_TENANT_ID` (the tenant allowlist; one tenant per install,
  and the authorize URL is tenant-specific, not `common`). `ver` is `2.0`. Guest (B2B)
  accounts are refused (`idp` claim from another issuer, or the optional `acct` claim = 1). The identity used is
  `preferred_username` (the UPN, which only that tenant's admins can set). The `email` claim
  is **ignored**: in Entra it's user-editable and unverified (the "nOAuth" attack).
- **Google:** `hd` is in `SSO_GOOGLE_HOSTED_DOMAINS` (consumer Gmail accounts have no `hd`
  and are refused) and `email_verified` is JSON `true` (or the string `"true"`; `1` is not).

`state` is single-use, expires after 10 minutes, and is bound to the browser that started the
login by a `__Host-` cookie. That blocks login CSRF and replay of a stolen callback URL.

### 4. Who may sign in: admin allowlist and roles

Two roles: **admin** (everything) and **viewer** (read-only: `GET`/`HEAD` only). A signed-in
identity gets the highest role from any of these sources, and no role means no session:

1. `SSO_ADMIN_EMAILS` in the environment. These are bootstrap admins: always admin, and they
   can't be removed or changed from the console (their source of truth is the environment).
2. The `console_users` table, managed in the console (`/api/admins`) by an admin.
3. **Entra app roles** (the group-based path): define `SignOps.Admin` (and optionally
   `SignOps.Viewer`) on the app registration and assign users **or groups** to them in
   Entra. The role arrives in the ID token's `roles` claim, so no Graph permission is needed.
   With "Assignment required" turned on, unassigned users can't even get a token.
   Assigning a *group* to an app role needs Entra ID P1; assigning users works on every tier.

Only an admin can change roles. Every change is audited (`console_user_set`,
`console_user_removed`, `console_user_pin_reset`) with the actor's email. Removing someone
revokes their sessions immediately. The last console-managed admin can't be removed while there
is no environment admin, so IT can't lock itself out from the console.

The role is **re-evaluated on every request**, so changes in the console and in
`SSO_ADMIN_EMAILS` take effect at once. The Entra app role, though, is a **snapshot taken at
sign-in** and kept in the session, and activity keeps extending the idle timer. Removing the
role in Entra, or disabling the account, therefore only stops *new* sign-ins: an active session
keeps working until it reaches `SSO_SESSION_MAX_HOURS`. To cut access at once, also call
`DELETE /api/admins/{email}`: it deletes every session (and the pin) for that email whether or
not there is a console row, answering `{"removed": false, "sessions_revoked": N}` for an
app-role-only user.

**Google group-based admin is deferred.** Group membership isn't in Google ID tokens, and
reading it would need a directory scope at sign-in. Using the synced directory mirror would
lag behind removals by up to a sync interval, which is the wrong failure mode for access
control. Google admins are named by email (env or console) for now.

**Identity pinning.** On first sign-in an email is pinned to the IdP's immutable subject
(Entra `oid`, Google `sub`). A later sign-in with the same email but another subject (account
deleted and re-created, or a renamed account reusing an address) is refused and audited as
`identity_changed`. An admin clears the pin with `DELETE /api/admins/{email}/pin`.

### 5. Sessions

- Server-side sessions in the database. The cookie holds a random 256-bit token; the database
  stores only its SHA-256.
- Cookie `__Host-signops_session`: `HttpOnly`, `Secure`, `SameSite=Strict`, `Path=/`, no
  `Domain`. Strict means no request started by another site (link, image, form) carries the
  session, so even a `GET` with a side effect (`/api/export/all` writes a `bulk_export` audit
  row) can't be triggered cross-site. The login-binding cookie `__Host-signops_login` stays
  `SameSite=Lax`: the IdP's redirect back to the callback is a cross-site top-level `GET` and
  must carry it. The callback sets the Strict session cookie on its own response, and the
  console's next request (`/auth/me`) is same-origin, so sign-in still works.
- **Sec-Fetch-Site:** every cookie-authenticated request (any method, including `/auth/me`) a
  browser marks `cross-site` or `same-site` is refused with 403 `cross_site` before anything
  runs. `same-site` covers sibling subdomains, which `SameSite` doesn't. The console only makes
  same-origin requests.
- **Idle timeout** `SSO_SESSION_IDLE_MINUTES` (default 30) and **absolute lifetime**
  `SSO_SESSION_MAX_HOURS` (default 8). Expired sessions are deleted.
- **CSRF:** cookie-authenticated requests with an unsafe method need `X-CSRF-Token` equal to
  the session's token (given to the page by `GET /auth/me`, never in a cookie). An `Origin`
  from anywhere but `PUBLIC_BASE_URL`, or `Sec-Fetch-Site` other than `same-origin`/`none`, is
  refused too. `SameSite=Strict` is the third layer. Bearer requests are exempt: browsers never send them on
  their own.
- **Logout:** `POST /auth/logout` (CSRF-checked) deletes the session server-side and clears the
  cookie. Starting a sign-in (`/auth/login`, a same-origin click that carries the Strict
  cookie) ends that browser's previous session, and the callback also deletes any session cookie
  it does receive (no session fixation). A callback with an unknown `state` never clears the login cookie, so a forged link
  can't cancel a sign-in that is in progress.
- **Audit:** `signin_success`, `signin_failure` (reason code; the email is recorded only once
  the token's signature has been verified, so an attacker can't write arbitrary names into the
  log), and `signout`.
- **Login rate limit:** `/auth/login` allows 30 starts per client IP (per /64 for IPv6, so one
  client can't multiply its quota by rotating addresses; IPv4-mapped IPv6 counts as the IPv4
  address) per 10 minutes (the login
  lifetime, so it's also the most pending logins one IP can hold). IPv6 clients also share 60
  per /56 and 240 per /48, so rotating through the /64s of a /56, or the /56s of a /48, doesn't
  multiply the quota either. It runs in process and tracks at most 10,000 buckets; when it's
  full, expired buckets go first, then the least recently used (never the requesting client's
  own), so a wide flood can't lock new addresses out. That costs O(1) per start: the table is
  kept in last-start order and trimmed from the front, never scanned. A refused start changes
  nothing in the table. Over the limit: 429 with `Retry-After`.
- **Pending-login cap (500):** when it's full, a new login evicts the oldest pending login of
  the client partition (IPv4 address or IPv6 /48) holding the most pending logins, counting the
  new one, so a flooding client evicts its own logins first. Why this and not the
  alternatives: evicting the globally oldest let 17 IPv4 addresses (17 x 30 > 500) push out
  everyone's in-flight sign-ins, and refusing new logins while full would let the same 17
  addresses block all sign-ins for 10 minutes. With partitioned eviction, a real user's login
  (one or two in its partition) is only evicted once no partition holds more, which takes
  roughly 500 distinct IPv4 addresses or IPv6 /48s.
  - **What it doesn't stop:** someone who shares the user's partition can still evict the
    user's pending sign-in. That means someone behind the same NAT (same public IPv4 address)
    who also controls about 16 other addresses (16 x 30 + 30 > 500), or someone in the same IPv6
    /48 with about 9 other addresses (240 + 9 x 30 > 500). The user's sign-in then fails at the
    callback and they just start it again; nothing else is lost. Partitioning by anything finer
    would let one client multiply its quota (see the rate-limit bullet).
  - **Keyed pseudonym, not the address:** the table stores HMAC-SHA256 of the partition under
    a key derived from the per-install secret (`app/install_key.py`, purpose
    `sso/pending-partition`), not the address and not a plain hash. A plain SHA-256 of an IPv4
    address can be reversed by trying all 2^32 addresses; without the key file, a copied
    database can't be tested against candidate addresses (copying all of `data/` copies the key
    with it). Rows written by older versions held the plain hash; they expire within 10 minutes,
    so there is no migration. Derivation is pinned to the `signops/v1/` domain prefix. The key
    file fails closed: not exactly 32 bytes, a path that can't be read or created (a
    directory, a dangling symlink, a permission error), or a relative
    `SIGNOPS_INSTALL_KEY_FILE`, is refused (a relative path at startup); a start refused for a
    bad key returns 503 (the page never names the path) and isn't counted against the rate
    limit. A broken key is re-read on every attempt, so a fix needs no restart, and its log
    lines are throttled to one per 5 minutes per message. The key is created on the first
    sign-in. A POSIX file with any group or other permission bit set (0640, 0604, ...) is used
    but logged (path only); on Windows it relies on the folder's inherited ACL. Deleting it is harmless only
    while SignOps is stopped: deleted under running workers, they use different keys until
    restart, which only weakens fair eviction.
  - **Concurrent workers:** `start_login` takes the SQLite write lock (`BEGIN IMMEDIATE`) before
    it counts, so count, evict and insert are one transaction and two workers can't both see 499
    and overshoot the cap.
  Behind a proxy, uvicorn needs `--proxy-headers --forwarded-allow-ips=<proxy IP>` to see client
  IPs, never `*` (it would trust the client's own leftmost `X-Forwarded-For`). Failures before a valid `state` (random probes of the callback) are
  logged, but only the first 20 a minute are audited, so nobody can flood the audit table.
- **Named actors everywhere.** Every audit event written during a signed-in request (template
  edits, sync, rules apply, Gmail push, ...) records the person's email instead of `it-admin`.
  Bearer requests on an SSO install are recorded as `admin-token`.

### 6. The admin token: break-glass and automation

- **SSO off (default):** the token behaves exactly as before. No existing deployment or test
  changes.
- **SSO on:** the console uses sign-in. The bearer token is **refused** unless
  `SSO_ALLOW_ADMIN_TOKEN=true`. Turn it on deliberately for break-glass access (IdP outage,
  lost admin) or automation (for example a cron calling sync), and keep the token in a vault.
  Token use is audited as `admin-token`.
- With SSO on, the console shows the token form only when the token is accepted.
- The in-process directory schedule (`docs/phase2-scheduled-sync.md`) accepts sign-in as its
  guard, so an SSO deployment doesn't need the token just to sync on a schedule. A cron calling
  the sync endpoint still does (with `SSO_ALLOW_ADMIN_TOKEN=true`).
- `GET /api/directory/status` reports the mode as `admin_guard`: `token`, `sso` or `sso+token`.

### 7. Fail closed

If `SSO_PROVIDERS` is set but the configuration is incomplete or invalid (unknown provider,
non-GUID tenant, missing credential, missing hosted domain, `PUBLIC_BASE_URL` not `https`),
every protected route returns 503 naming the variable (never its value), and startup logs a
warning. The break-glass token still works if it's allowed, so you can always get in to fix it.
`PUBLIC_BASE_URL` must be `https://` (or `http://localhost` / `http://127.0.0.1` for a
local trial) because the session cookie is `Secure`.

### 8. Why not SAML (yet)

- Both target IdPs speak OIDC natively, so OIDC covers every customer we have.
- SAML means XML Signature validation, a long-running source of critical bugs (signature
  wrapping, comment truncation, XXE). It would add a heavy XML dependency, plus native
  `xmlsec` packages for hashed, multi-platform locks.
- No customer has asked for SAML. If one with Okta, Ping or ADFS does, OIDC is usually
  available there too; SAML can follow as its own slice behind the same session and role model.

## Customer setup (one app registration per IdP)

Redirect URIs (exact, case-sensitive, register only the ones you use):

| IdP | Redirect URI |
|---|---|
| Entra ID (platform: **Web**) | `{PUBLIC_BASE_URL}/auth/callback/entra` |
| Google (OAuth client type: **Web application**) | `{PUBLIC_BASE_URL}/auth/callback/google` |

Step-by-step instructions are in [`self-hosted-setup.md`](self-hosted-setup.md), section 6.
Sign-in needs **no** Graph application permission and no Google API scope: only the delegated
OpenID Connect scopes (`openid`, `profile`, `email`) with tenant-wide consent on Entra. It's a **separate** app registration
from directory sync, so sign-in can never use the sync app's permissions.

## Routes

| Route | Auth | Purpose |
|---|---|---|
| `GET /auth/config` | public | enabled providers and whether the token is accepted (no IDs, no secrets) |
| `GET /auth/login/{provider}` | public (rate-limited per IP) | start the flow; end this browser's old session; 303 to the IdP |
| `GET /auth/callback/{provider}` | public (state-bound) | finish the flow; set the session; 303 to `/` |
| `GET /auth/me` | session | email, name, role, CSRF token |
| `POST /auth/logout` | session + CSRF | end the session |
| `GET /api/admins` | admin | environment admins, console users, roles |
| `PUT /api/admins/{email}` | admin | add or change a console user (`admin` / `viewer`) |
| `DELETE /api/admins/{email}` | admin | remove access: role row, sessions and pin (sessions end even with no role row) |
| `DELETE /api/admins/{email}/pin` | admin | clear an identity pin |

## Data

- `sso_login_states`: hashed `state`, `nonce`, PKCE verifier, provider, hash of the browser
  binding cookie, expiry, and the keyed pseudonym of the client partition (`client_bucket`).
  Single use. At most 500 pending rows; expired rows are purged.
- `console_sessions`: hashed session token, CSRF token, email, name, provider, subject, IdP
  role snapshot, created/last-seen/expiry times.
- `console_users`: email, role, who added them and when.
- `sso_identities`: provider + email pinned to subject.

## Tests (no network)

`tests/test_it_signin.py` generates RSA keys in-process and serves JWKS and token responses
through an `httpx.MockTransport` IdP stub. It covers the happy path for both IdPs, and refusal
for: bad signature, `alg` none/HS256, unknown `kid`, wrong `iss`, wrong `aud`, expired token,
nonce mismatch, state mismatch/replay/expiry, missing browser binding, wrong tenant, guest
account (`idp` and `acct`), wrong `hd`, unverified email (including `1`), the `email` claim
being ignored on Entra, a non-admin,
identity change; session idle and absolute expiry, CSRF and `Origin` checks, logout, viewer
read-only, role management and its audit, named audit actors, fail-closed misconfiguration;
and the token path (unchanged with SSO off, refused or allowed as break-glass with SSO on). It
also checks the Entra certificate assertion (PS256, verified against the certificate's key),
JWKS caching and key rotation, refusal of RSA keys under 2048 bits, the pending-login cap, the per-IP
login rate limit (one IP, or one IPv6 /64, /56 or /48 rotating addresses, can't evict another's pending login; 17 IPv4 addresses can't either), the tracked-bucket cap (expired then least recently used evicted, never refused, with O(1) work per start counted rather than timed), the keyed partition (stable per address, different under another install key, never the plain SHA-256) and the pending cap holding under two concurrent workers, `SameSite=Strict` on the session
with sign-in still working when the callback doesn't carry it, cross-site and same-site cookie
`GET`s refused before `/api/export/all` writes its audit row, revoking an app-role-only user's
sessions with no console row, `require_admin` refusing the token, and that no secret, code or access token reaches SignOps' logs or the audit table.
`tests/test_install_key.py` covers the per-install key: 0600 on creation, stable across restarts,
independent per purpose, the pinned `signops/v1/` prefix, one key when workers race to create
it, a corrupt, short or long file refused without echoing its content, a directory, dangling
symlink or unreadable file refused the same way and picked up once fixed, repeated log lines
throttled (and reset by a good read), a permissive file (0640 or others-only 0604) logged by
path only, no warning when `os.name` is `nt`, and a relative path refused at startup. `tests/test_it_signin.py` also checks that
stale tracked buckets are swept beyond the one slot a start needs, and that a start refused for a
bad key (corrupt, a directory or a dangling symlink) answers 503 without the key path and
isn't rate-counted.
