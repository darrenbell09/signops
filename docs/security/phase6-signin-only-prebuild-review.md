# Phase 6 — IT sign-in only: pre-build security & architecture review

**Status:** required pre-build review for v0.6.0. Planning gate before coding slices 6b–6d.  
**Date:** 2027-01-01.  
**Decision owner:** Darren Bell (2027-01-01).  
**Inputs:** owner decision and UX/Studio override in the Phase 6 kickoff; draft plan in [`docs/PROJECT_PLAN.md`](../PROJECT_PLAN.md) Phase 6; current fail-closed gate in `app/auth.py`, OIDC in `app/sso.py`, wizard in `app/setup_wizard.py`, proxy IP in `app/proxy.py`, scheduler in `app/scheduler.py`.

**Result: Pass with required design locks.** Direction is sound (Microsoft/Google only; no shared admin token; no first-admin password; setup code + loopback unlock; server-side recovery CLI). The implementation PR must treat every REQUIRED item below as an invariant. A later change that weakens one needs a new review.

Customer-facing copy must say **licensed users**. Placeholders are `example.org` / zero GUIDs only. No competitor brand names in repo copy.

---

## 1. Scope

In scope:

- Remove `SIGNOPS_ADMIN_TOKEN`, `SSO_ALLOW_ADMIN_TOKEN`, `SIGNOPS_SETUP_TOKEN`, `admin.token`, and first-admin email+password local login.
- Single server-rendered `/login` (Linear-style column; Studio override for shared provider button shell).
- First-run setup: direct loopback unlock **or** single-use expiring setup code from the server log; recovery via `python -m app.recover_signin`.
- Console and management APIs: IT sign-in sessions only. Scheduler guard: valid IT sign-in only. Built-in scheduler replaces external cron + token.
- Retire token upload from `scripts/sync-m365-delegates.ps1`; keep server-side Exchange delegate sync as primary.
- Outlook manifest download: signed-in admin only. Add-in employee token path unchanged.
- Migration, docs, and regression tests for each threat below.

Out of scope: email/magic-link, passwords, passkeys, API keys, device-code, hosted multi-tenant auth, new Graph/Gmail scopes, SAML.

---

## 2. Trust boundaries (after Phase 6)

| Surface | Trust | Control |
|---|---|---|
| `/login`, login static assets | Public | Server-rendered states from a fixed copy list. No secrets. No auto-redirect into a provider. |
| `/setup`, `/api/setup/*` | Setup only | Loopback raw-peer unlock **or** single-use code → short-lived setup session. Cannot call console APIs. CSRF + Origin on mutations. |
| `/`, `/directory`, console HTML under `/static/` that is console chrome | Unauthenticated → redirect | `GET`/`redirect` to `/login`. `HEAD /` stays empty 200 for the Outlook support-URL probe. Direct `/static/index.html` must not bypass the gate with console data (APIs still fail closed). |
| Management `/api/*` | Signed-in admin/viewer session | Cookie session + CSRF on writes. Any `Authorization` header on management routes is refused (except the separate Outlook add-in signature endpoint). No bearer admin token. |
| `/auth/login/{provider}`, `/auth/callback/{provider}` | Public start; verified callback | Existing PKCE, state, nonce, browser binding. Rate limits. Fixed error codes only on the shared login page. |
| `/auth/me`, `/auth/logout`, `/api/admins*` | Session | Admin role for admin management; viewers read-only. |
| Outlook `GET /api/addin/outlook/signature` | Add-in Entra access token | Unchanged NAA verification. Not the console gate. |
| Manifest `GET /addin/outlook/manifest.xml` | Console admin session | Explicit admin role; no token path. |
| Scheduler | Process-local | Runs only when IT sign-in is validly configured. Actor `scheduler`. No HTTP token. |
| Recovery CLI | Local process as service user | No web route. Confirms, audits as `server-recovery`, revokes sessions, prints one new setup code. |
| Server logs | Operator-privileged | Only place a fresh setup code appears (or recovery stdout). Restrict log access in docs. |

---

## 3. Threat model and required invariants

| ID | Threat | Sev | Required control / invariant |
|---|---|---|---|
| T1 | **Setup-code leakage** (logs, health, audit, URLs, HTML, tracebacks, screenshots of query strings) | High | Cryptographically random code ≥ 128 bits (`secrets.token_urlsafe` ≥ 22 raw bytes). Persist **only** a salted hash (or HMAC with install key) in the database. Constant-time compare. Atomic single-use consumption across workers (DB transaction / row claim). Accept only in a POST JSON body — never query, path, or header that middleboxes log by default. Never include in `/api/health`, audit payloads, OpenAPI examples, error bodies, or exception messages. Only the initial log line (or recovery CLI stdout) prints the cleartext. Expire after 30 minutes. Rate-limit attempts per client bucket and globally. **Restart:** if an unused code exists and is still valid, do not mint a second valid code; log that one is already outstanding (without reprinting it) or rotate by invalidating the old hash and printing a new code once — implementation must pick **one** policy and test it; recommended: rotate on restart so operators who lost the log line can recover without the CLI, and document that rotation. If a setup session expires after the code was consumed, require a **new** code from the server (or a new recovery run); never revive the consumed code. Setup sessions must be revocable across all workers (DB-backed only; no memory-only fallback that another worker cannot see). |
| T2 | **Localhost bypass behind reverse proxies / X-Forwarded-For** | High | Locality for code-free setup is decided **only** from the original TCP peer before uvicorn proxy-header rewriting can lie. Capture `transport` peer at ASGI scope (`scope["client"]` as received) **or** disable proxy rewriting for this check; do **not** use `app/proxy.py` `client_ip()` (that function is for rate limiting and may honour `X-Forwarded-For` from trusted proxies). Require: peer is IPv4/IPv6 loopback; **no** `Forwarded` / `X-Forwarded-*` / `X-Real-IP` / `Via` headers present; `Host` is a loopback name (`127.0.0.1`, `localhost`, or `[::1]` with port rules matching `ALLOWED_HOSTS`); request is same-origin / not cross-site (`Sec-Fetch-Site` not `cross-site`). If `SIGNOPS_TRUSTED_PROXIES` is non-empty **or** any reverse-proxy deployment is detected (Caddy/installer paths that publish only via proxy), **disable** code-free localhost unlock entirely — require the setup code. Docker bridge publishes often make the peer non-loopback; requiring the code is acceptable. On any uncertainty → require the code. Protect against DNS rebinding (existing Host allowlist) and cross-site POSTs (CSRF + Origin). |
| T3 | **Setup session fixation / privilege** | High | Setup cookie is distinct from console cookies (`signops_setup` or `__Host-` variant when Secure allows). HttpOnly, SameSite=Strict, Secure on HTTPS (`cookie_secure()`). Random ID; store hash only. Lifetime 30 minutes. Setup session **cannot** call console/management APIs or read directory/employee/signature management data beyond what setup steps need. Every setup mutation checks expiry, Origin, CSRF, and Sec-Fetch-Site. Provider secrets are write-only; never echoed in status JSON. Finishing setup discards all setup codes and sessions atomically. |
| T4 | **Test sign-in across origins / login CSRF** | High | OAuth redirect URI is always built from configured `PUBLIC_BASE_URL`, never from `Host` or forwarded headers (keep today’s SSO rule). Bind the “admin test sign-in” to the setup session with a server-side pending record (provider + setup session hash + nonce/state) created **before** redirect; callback succeeds only if that pending record matches and the resulting role is admin. Do not promote the setup cookie into a console session. After a successful test, mark setup “signin verified” server-side; browser may land on `PUBLIC_BASE_URL` where the setup cookie is absent — completion must not depend on that cookie alone (use one-time completion token in server state, or require the operator to finish from the origin that holds the setup cookie after verification flag is set). SameSite=Strict console cookies stay Strict; login-binding cookie may stay Lax for the IdP top-level return (existing pattern). |
| T5 | **Break-glass / recovery abuse** | High | Recovery is **CLI only**: `python -m app.recover_signin` (Compose: `docker compose exec …`). No HTTP route, no network listener, no password. Runs as the service user with DB access. Require interactive confirmation (or `--yes` only when stdin is not a TTY **and** documented for managed hosts). Audit actor `server-recovery`. Revoke all console sessions and pending logins. Reopen setup for **sign-in settings only**; print one new single-use code. Recovery window expires (30 minutes proposed); if unfinished, setup closes again; existing valid IT sign-in config (if still present and consistent) can keep the console usable — incomplete recovery must not delete directory/signature data. **Precedence:** environment / `.env` overrides wizard-saved IdP settings (today’s overlay rule). Recovery UI/CLI must show which env vars block wizard values and refuse to “silently” ignore a conflicting env value. Document recovery for hosts without a shell (platform exec / SSM / `kubectl exec`). |
| T6 | **Session fixation** | High | Keep server-generated random session IDs, hashed at rest, in `__Host-signops_session` (Secure, HttpOnly, SameSite=Strict). New ID at every successful sign-in. Never promote a setup session, login-binding cookie, or client-supplied cookie value into a console session. Keep PKCE, single-use state, nonce, and browser binding. CSRF on writes. |
| T7 | **Open redirects / `return_to`** | High | Allow only a fixed set of local console destinations: `/`, `/#sync`, `/#connect`, `/#gmailPush`, `/#serverRule`, `/#serverRuleGoogle` (and any other console hashes already used). Reject absolute URLs, scheme-relative URLs, backslashes, encoded `/`, control characters, and `//`. Store destination in **server-side** login state, not in an unchecked query param echoed to `Location`. Provider redirect URIs only from `PUBLIC_BASE_URL`. Login notices only from fixed server codes — never IdP or query text. |
| T8 | **Role-claim / identity checks** | High | Verify ID token signature, issuer, audience, expiry, and nonce before reading roles. Entra: pinned tenant; reject guests; exact match on `roles`; admin wins over viewer; custom names via `SSO_ENTRA_ADMIN_ROLE` / `SSO_ENTRA_VIEWER_ROLE` appear in denial copy. Google: allowed `hd`, verified email, membership in `SSO_ADMIN_EMAILS` or console roles. Keep identity pinning. **Decision (preserve):** `SSO_ADMIN_EMAILS` may grant admin for either provider; console roles at `/api/admins` combine with Entra roles as today. Users with no role get **no** session and see the not-authorised login state. Entra role removal takes effect by next sign-in; `SSO_SESSION_MAX_HOURS` bounds delay. Denied users never receive a console cookie. |
| T9 | **Fail closed when no provider configured** | High | No provider, unknown provider, incomplete settings, or DB errors: console and management APIs deny (503 or login page); existing sessions do not grant access; scheduler does not start. Removing sign-in from an existing install must **not** reopen fresh-install setup automatically — operator must run recovery. Leftover `SIGNOPS_ADMIN_TOKEN` / `SSO_ALLOW_ADMIN_TOKEN` / `SIGNOPS_SETUP_TOKEN` / `admin.token` grant **nothing**; detect env names and log a one-line warning **without values**. |
| T10 | **CSRF on sign-in start** | Med | `GET /auth/login/{provider}` remains a navigation (no JS required). Mitigations: login rate limits; browser-bound pending state; starting login clears prior SSO session (anti-fixation); callback requires binding cookie. Do not accept provider start via CSRF-able cookie-only POST without the same binding. Cross-site “login start” can at worst burn rate limits / pending slots — keep caps and partitioned eviction. |
| T11 | **Authorization header confusion** | High | Management routes: if `Authorization` is present, return 401 with a clear `token_removed` / refused code — do **not** fall through to a session. Outlook add-in signature route keeps its own bearer verification in `app/outlook_addin.py`. |
| T12 | **Static file / HTML bypass** | Med | Unauthenticated `GET /` and `GET /directory` → 303 `/login`. Review that fetching `/static/index.html` does not expose tenant data by itself (shell only); all data via gated APIs. Prefer routing console HTML through gated handlers where practical. |
| T13 | **Upgrade / migration footguns** | High | Token-only and local-password installs keep data but close the console until IT sign-in is configured or recovery runs. Do not treat missing SSO as a fresh install. Migration deletes local console sessions, stops reading `admin.token`, removes `setup:admin_hash` / legacy setup-token fingerprints / old setup sessions. Historical audit rows may still say `admin-token` — do not rewrite. Idempotent on SQLite and PostgreSQL. Document backup before upgrade; downgrade needs that backup. |
| T14 | **`sync-m365-delegates.ps1` token retention** | High | Remove `-AdminToken` / `SIGNOPS_ADMIN_TOKEN` upload path. Primary path remains server-side `M365_EXCHANGE_DELEGATE_SYNC`. Console People › Delegates (signed-in admin) is the manual alternative. **Do not** add a new API key. Script may remain as an offline EXO helper that no longer calls SignOps with a token, or be reduced to docs pointing at the console — implementation chooses one and updates tests. |
| T15 | **Scheduler / cron token path** | High | `guard_mode()` requires valid IT sign-in only. Remove docs and support for external cron calling sync with a bearer. Keep leases and mass-deactivation guards. Release notes: enable `DIRECTORY_SYNC_SCHEDULE_MINUTES` / providers before upgrading. |
| T16 | **Login page XSS / copy injection** | Med | All error/notice copy from a fixed server-side list. Account email only from verified callback into a short-lived browser-bound notice — never in the URL. CSP stays same-origin scripts/fonts/styles; `form-action 'self'`. No Google Identity Services or other third-party scripts. Self-host Inter; **do not** self-host Google Sans (Studio). |
| T17 | **Single IdP per install** | Med | Product rule: one tenant, one IdP. Setup chooses Microsoft **or** Google (not both). Dual-provider login UI remains only as a tested edge case for misconfigured legacy env. |

---

## 4. Architecture decisions

| # | Decision | Verdict |
|---|---|---|
| D1 | Remove shared admin token and break-glass `SSO_ALLOW_ADMIN_TOKEN` entirely | **Accept** |
| D2 | Remove first-admin email/password and `POST /api/setup/admin` | **Accept** |
| D3 | Generated setup code in server log; hash at rest; 30 min; single use | **Accept** (entropy ≥ 128 bits) |
| D4 | Code-free unlock only for raw loopback peer with strict header/Host checks; disable when trusted proxies configured | **Accept** |
| D5 | Recovery via `python -m app.recover_signin` only | **Accept** |
| D6 | Preserve `SSO_ADMIN_EMAILS` + `/api/admins` role combination and Entra app roles | **Accept** (see T8) |
| D7 | Reject `Authorization` on management APIs | **Accept** (add-in excepted) |
| D8 | Replace `sync-m365-delegates.ps1` SignOps upload with console / server-side Exchange sync | **Accept**; no new API key |
| D9 | Built-in scheduler replaces external cron + token | **Accept** |
| D10 | Env/`.env` overrides wizard-saved SSO settings; surface conflicts in recovery/setup | **Accept** |
| D11 | Two-provider setup in the wizard | **Reject** (Studio / owner: single IdP); keep dual login as edge-case UI only |
| D12 | Memory-only setup session fallback when DB persistence fails | **Reject**; fail closed / require code retry |

---

## 5. UX / Studio locks that affect security

- Server-rendered `/login` and `/setup` (no flash of console or wrong providers).
- Never auto-redirect into a provider (prevents loops after denial/cancel/sign-out).
- Fixed copy list; email not in URLs.
- Management APIs return JSON errors, never HTML login redirects.
- Session expired UX may warn about unsaved edits in-page only — never stash directory drafts in `localStorage` for replay.

---

## 6. Required tests (regression for this review)

Implement in the build PR (slice 6d / accompanying tests):

1. Leftover `SIGNOPS_ADMIN_TOKEN` / `SSO_ALLOW_ADMIN_TOKEN` / `SIGNOPS_SETUP_TOKEN` env vars do not authenticate; warning logged without values.
2. Persisted `admin.token` file is ignored after migration.
3. Local password hash / local session cookies are refused.
4. Setup code: wrong / reused / expired all same error; not in URL; rate limited; single-use under concurrency.
5. Loopback unlock: succeeds only with raw loopback peer and no forwarded headers; fails when `X-Forwarded-For` present or trusted proxies set; fails for non-loopback peer.
6. Setup session cannot call `/api/employees` (or equivalent management routes).
7. Open redirect suite on `return_to` / login state destinations.
8. Role denial creates no session cookie; viewer cannot write; `require_session_admin_role` fails closed.
9. No provider / incomplete SSO → 503 on management APIs; scheduler off; existing install without SSO does not auto-open fresh setup.
10. Recovery CLI revokes sessions, issues new code, does not delete directory data.
11. Manifest download requires admin session; add-in signature bearer path still works.
12. CSRF/Origin on setup and console writes; sign-out only redirects after server confirms.
13. Upgrade paths: fresh install, former token-only, former local-password, existing SSO — SQLite and PostgreSQL where CI allows.

---

## 7. Permissions

No new Microsoft Graph, Gmail, or Google Directory scopes. Sign-in stays `openid profile` (Entra) and `openid email profile` (Google).

---

## 8. Phase gates (from this review)

- [x] UX spec finalized; Studio design check PASS with required fixes (2027-01-01)
- [x] Pre-build security and architecture review (this document)
- [ ] Implementation PR (ordinary PR against `main`, not stacked) with token removal, setup/recovery, login page, docs, tests
- [x] Independent post-build security and architecture review; no open High or security findings (Pass on PR #76)
- [ ] CI green, including upgrade tests; live sign-in with Microsoft and Google test tenants before release cut
- [ ] Screenshots attached to the implementation PR (light + dark desktop states + 320px mobile)
- [ ] High-risk merge approval per security guardrails; Darren cuts the release — **agents never merge or tag**
