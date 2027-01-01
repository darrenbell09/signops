# SignOps — Project Plan

IT-controlled, vendor-agnostic email signatures for organizations of any size.
Employees do not design signatures. IT owns brand, layout, legal notices, assets, and rollout.

- Repo: GitHub [`darrenbell09/signops`](https://github.com/darrenbell09/signops) — last tag **v0.4.0**; **v0.6.0** pending cut (Apache 2.0 + CLA; v0.5.0 skipped)
- CLA Assistant: active on pull requests
- Branch protection and security scanning: enabled
- Local app: http://127.0.0.1:8742
- First-run setup wizard: `scripts/setup.py` (`setup.sh` / `setup.ps1`)

## Phase status (summary)

| Phase | Name | Status |
|---|---|---|
| 0 | Product framing & architecture | Complete |
| 1 | MVP control plane (IT console) | Complete (on main) |
| 1b | Rollout hardening | Complete (on main, #2) |
| 2 | Directory sync + mailbox push | In progress (2a–2g complete on main; Outlook add-in live-verified on the web, classic Windows, and Android — Mac / new Outlook / iOS still unverified; shared/delegated mailboxes + `scripts/sync-m365-delegates.ps1` (v0.2.0 / v0.2.1); compact reply/forward signatures (v0.3.0); **v0.4.0:** internal vs. external Outlook rules (PR #18) and multi-brand kits per tenant (PR #19)) |
| 3 | Server-side enforcement | In progress (design merged as merged, `738ad6f`; slice 3a merged as merged, `8e0b76f`; live Exchange Online enforcement verified 2026-12-24 with hidden dedup marker; slice 3b Google Workspace server-side legal-notice enforcement merged in PR #14, `ab56291` (v0.3.0): sanitized Append footer HTML/plain text, per-org hidden dedup marker, downloadable Content compliance Markdown runbook, zero new Google Workspace permissions; Google Admin console paste not yet live-verified) ([design](phase3-server-side.md)) |
| 4 | Marketing / analytics (optional) | Deferred; scheduled campaign banners/CTAs and click analytics stay on the paid commercial side (decided 2026-12-25) |
| 5 | Visual Signature Designer | Complete (on main, v0.4.0 — IT visual template editor via `@usewaypoint/email-builder` + advisory Deliverability Check; Raw HTML tab kept; fail-closed S1–S12) |
| 6 | IT sign-in only (v0.6.0) | Complete on main (PR #75 plan + pre-build; PR #76 slices 6b–6d) — Microsoft/Google console sign-in only; shared admin token and first-admin password removed; setup code / loopback unlock + `python -m app.recover_signin`; built-in scheduler; post-build security Pass and Studio design check Pass; see [`docs/releases/v0.6.0.md`](releases/v0.6.0.md) |

**Verdict:** Phases 1 and 1b are complete and on main (1b squash-merged as GitHub #2, `5301736`, on 2026-10-20). Phase 2 is in progress: slice 2a (read-only directory sync for Microsoft 365 and Google Workspace) is complete on main (GitHub #4, squash `b80e366`, 2026-10-21), as is its hardening follow-up (GitHub #5, squash `f165141`). Slice 2b (Gmail signature push with preview and confirm) is complete on main (GitHub #6, squash `6747806`, 2026-10-21), as is its crash-count follow-up (GitHub #7, squash `2c1b905`). Slice 2c (Group/OU → template assignment rules) is complete on main: backend (merged, squash `dd2a92d`), follow-ups (merged, squash `9162f67`), console UI (merged, squash `31af224`) and review nits (merged, squash `8913df4`). The live keyless Google test passed on 2026-10-22 through GitHub Actions and Workload Identity Federation, with no billing account (merged, squash `ac3f6a2`). `signops-sync` has no key now. Scheduled sync with the multi-worker lock (merged, squash `c2f7297`), slice 2e IT sign-in (merged, squash `8691c88`), hardening follow-ups (merged, squash `5487a24`) and slice 2d Outlook add-in (merged, squash `0c05ecb`) merged on 2026-10-22. The add-in passed its live test in Outlook on the web in the Microsoft 365 test tenant on 2026-10-22, after a fix for a missing `Office.onReady()` call (merged, squash `03733df`). Outlook on the web, classic Outlook on Windows, and Outlook for Android are live-verified; Mac / new Outlook / iOS are still unverified. Since then, shared/delegated mailbox `From:` switching (v0.2.0, PR #11, `eda754f`), delegated user mailboxes with `scripts/sync-m365-delegates.ps1` (v0.2.1, PR #13, `42f9123`) and opt-in compact reply/forward signatures (v0.3.0, PR #15, `3d06365`, live-verified in Outlook on the web 2026-12-26) were added to 2d, and slice 3b added Google Workspace server-side legal-notice enforcement (v0.3.0, PR #14, `ab56291`). Native Windows (PowerShell 5.1 / 7.5.4 setup scripts and 205 pytest tests) and native macOS (`setup.sh` and 134 pytest tests) checks passed on 2026-12-26. Phases 2–3 are the path to true IT lock for licensed users across the organization.

## Goals & non-goals

### Goals

- Consistent branded signatures across the organization
- Locked templates (IT only)
- Legal notices (versioned, dedup marker)
- Links and images
- Vendor-agnostic ports (directory / assets / deploy)
- SharePoint (and peers) as pluggable asset backends — email-safe public URLs required

### Non-goals (for now)

- End-user signature designer (IT visual designer is Phase 5; employees still do not design signatures)
- Tracking pixels / campaign A/B (unless Legal asks later)
- Competing with full-relay enterprise signature vendors on day one for complex transport rules

## Competitive framing

| Lane | Incumbents | SignOps angle |
|---|---|---|
| Solo design | Consumer signature generators | Not primary |
| SMB marketing | Marketing signature banner tools | Defer campaigns |
| Enterprise IT | Hosted enterprise signature platforms | North star for control; start lighter |

## Architecture (vendor-agnostic)

```
┌─────────────────────────────────────────┐
│ Control plane │
│ Templates · Legal · Brand · Assignment │
│ Audit · HTML render engine │
└───────────────┬─────────────────────────┘
 │ ports
 ┌──────────┼──────────┬──────────────┐
 ▼ ▼ ▼ ▼
 Directory Assets Deploy Auth
 (who) (files) (how applied) (IT login)
```

| Port | Job | MVP adapters | Later |
|---|---|---|---|
| Directory | Employees, groups, fields | CSV; Entra ID + Google Workspace read-only sync (2a, on main) | SCIM, LDAP |
| Assets | Logos, banners, photos | Local filesystem; URL register (1b) | SharePoint, S3/R2, Google Drive |
| Deploy | Apply signature to mail | HTML / JSON export; Gmail API push (2b); Outlook event-based add-in (2d, off by default) | Server-side relay |
| Auth | IT admins | Fail-closed on every install. **Today (v0.6.0 on main):** Microsoft Entra ID or Google Workspace IT sign-in only (`SSO_PROVIDERS`); OIDC with roles and named audit actors (2e + Phase 6). Shared `SIGNOPS_ADMIN_TOKEN` / `SSO_ALLOW_ADMIN_TOKEN` / `SIGNOPS_SETUP_TOKEN` / `admin.token` and first-admin password are gone. First-run setup code or loopback unlock; recovery CLI `python -m app.recover_signin`. No unauthenticated local bypass. | SAML (Okta, Ping, ADFS) when a customer needs it |

**Product-owned (never vendor-locked):** templates, brand kit, legal notice versions, assignment rules, table-based email HTML render, audit log.

**Hard rule for images:** every asset adapter must expose a recipient-reachable HTTPS URL. Auth-only SharePoint deep links break in Outlook desktop and for external recipients. SharePoint remains source of truth; email embeds guest/public/CDN URLs.

**Stack:** Python (FastAPI) · HTML/JS admin UI · SQLite (self-hosted default) with optional PostgreSQL via `DATABASE_URL` · pytest

## Phase 0 — Framing (complete)

Decisions locked in planning:

- Audience: organizations of any size; IT is the customer
- Wedge: portable + privacy-respecting + IT lock (not marketing-first)
- Legal notice: first-class, versioned
- Assets: vendor-agnostic; SharePoint as one adapter
- End state: centralized control — employees cannot strip signature/legal
- Path: CSV/export → directory sync + push → server-side append

## Phase 1 — MVP control plane (complete on main)

Shipped in SignOps MVP (#1):

- Org / brand kit (colors, fonts, website, logo)
- Locked signature templates (layout toggles, CTA, social links)
- Versioned legal notice + dedup marker; wired into templates
- CSV employee import (DirectoryProvider)
- Local image upload with email-safe public URLs (AssetProvider)
- Table-based HTML + plain-text render (conditional empty fields)
- Per-employee preview + copy HTML
- Bulk export JSON for IT-led install
- Audit events for IT actions
- Adapter stubs listed in `/api/providers`
- Python tests (render, CSV, API)
- IT-only admin UI (no end-user designer)

Out of Phase 1 (by design): directory sync, mailbox API push, server-side injection, SSO, campaigns.

**Success criteria (met):** IT can import roster, lock brand/legal, preview, and export HTML for Gmail/Outlook install without vendor lock-in.

## Phase 1b — Rollout hardening (complete on main)

Merged to main as GitHub #2 (squash `5301736`, 2026-10-20) from `feature/rollout-hardening` (recovered from the cloud session's `cursor/signops-rollout-hardening-a5a6`, also kept on GitHub)

- Register email-safe absolute image URLs (`UrlAssetProvider` / `POST /api/assets/url`)
- Assign locked template by department (`POST /api/employees/assign-department`)
- IT Rollout tab with Gmail / Outlook Web / Outlook desktop install guides
- Extra tests for URL assets + department assign

## Phase 2 — Directory sync + mailbox push (in progress)

Goal: reduce copy-paste; keep IT lock.

- Entra ID / Microsoft Graph directory adapter (read users + groups)
- Google Workspace directory adapter
- Optional SCIM
- Group/OU → template assignment rules UI
- Gmail API signature push (DeployProvider)
- M365 mailbox / Outlook add-in deploy path
- Rate-limit handling for organizational directory scale
- Pilot workflow: 10–20 users → full org
- Auth for IT (OIDC/SAML) when multi-admin

Mail stack: both Microsoft 365 and Google Workspace (decided 2026-10-20). Depends on admin consent for Graph and Google APIs, with least-privilege permissions tied to each action.

### Phase 2 approach

Full least-privilege map with sources: [`docs/phase2-permissions.md`](phase2-permissions.md) (docs checked 2026-10-20). Each permission below is tied to the action that needs it.

**Hosting / auth (decided 2026-10-21):** both eventually, starting self-hosted. Each customer's IT runs SignOps with their own Entra app registration and Google service account in their own tenant. Hosted multi-tenant comes later.

| Mail stack | Action | Permission / mechanism |
|---|---|---|
| Microsoft 365 | Directory sync: read users with signature fields | `User.Read.All` (read-only, admin consent) |
| Microsoft 365 | Directory sync: group membership for group → template rules | `GroupMember.Read.All` (read-only, admin consent) |
| Microsoft 365 | Signature delivery | Event-based Outlook add-in (`OnNewMessageCompose` + `setSignatureAsync`), manifest permission `ReadWriteItem`, `setSignatureAsync` is a Mailbox 1.10 API but the manifest requires 1.5 so Outlook mobile activates it, admin-deployed via Integrated apps. No Graph mailbox permission. |
| Google Workspace | Directory sync: users, groups, group members, OUs | `admin.directory.user.readonly`, `admin.directory.group.readonly`, `admin.directory.group.member.readonly`, `admin.directory.orgunit.readonly` |
| Google Workspace | Gmail signature push | `users.settings.sendAs.patch` (signature field only) with `gmail.settings.basic`, via a service account with domain-wide delegation |

- Roaming signatures have no API, and Graph `mailboxSettings` has no signature property, so neither is a delivery path.
- Exchange transport rule (`New-TransportRule -ApplyHtmlDisclaimerText`) is deferred to Phase 3 (server-side enforcement).
- **Avoid:** `Directory.ReadWrite.All`, `Mail.ReadWrite`, app-wide `MailboxSettings.ReadWrite`, full Gmail scopes, and directory write scopes (full list in the map, section 4).

**Gate before code depends on them:** verify the map's 5 UNVERIFIED items (section 6 of the map). Done 2026-10-21: [`docs/phase2-verification.md`](phase2-verification.md). No item needs broader access. Google directory reads use a custom read-only admin role assigned to the service account itself, so DWD is reserved for `gmail.settings.basic` later.

### Phase 2 slices

| Slice | Scope | Status |
|---|---|---|
| 2a | Read-only directory sync: M365 (Graph, app-only, `User.Read.All` + `GroupMember.Read.All`) and Google Workspace (service account + custom read-only role, four `admin.directory.*.readonly` scopes); SQLite mirror of people, groups, OUs; admin-token-guarded `/directory` page | Complete (merged #4, `b80e366`, 2026-10-21) |
| 2a-h | 2a hardening (review follow-ups): token gate for directory sync; API docs off unless explicitly enabled; retry waits bounded by the fetch deadline; M365 member parsing relies on the user cast. Later product hardening (2026-12-24): management APIs fail closed on every install without `SIGNOPS_ADMIN_TOKEN` or SSO; API docs (when enabled) still require the same admin gate | Complete (merged #5, `f165141`, 2026-10-21; fail-closed everywhere on the clean product-fixes branch) |
| 2b | Gmail signature push: `users.settings.sendAs.patch` (body: signature only) on the primary send-as, customer service account with DWD for `gmail.settings.basic` only; preview with per-user diff, explicit targeting (all / group or OU / user) and a confirmation count; sanitized HTML (https images and links, 10,000 chars); atomic single-use claim of each preview; per-mailbox commit of results and audit; idempotent skip of unchanged mailboxes; bounded concurrency, backoff, failure-threshold stop; per-user results + audit | Complete (merged #6, `6747806`, 2026-10-21) |
| 2c | Group/OU → template assignment rules: override > legacy pin > group (priority) > OU (nearest, exact path) > org default; stored assignments changed only by reviewed preview/apply plans (confirm count, single use, fingerprint recheck under `BEGIN IMMEDIATE`, sync lock); one-user override plans; directory drift waits for IT review (joiners assigned at sync); atomic marker-keyed upgrade backfill with a pre-migration backup; audit tab with filters and CSV. Design `docs/phase2c-design.md`, console spec `docs/phase2c-ux.md` | Complete: backend (merged, `dd2a92d`), follow-ups (merged, `9162f67`), console UI (merged, `31af224`), review nits (merged, `8913df4`) |
| 2d | Outlook event-based add-in (`setSignatureAsync`): XML add-in-only manifest (`ReadWriteItem`, `OnNewMessageCompose`, desktop + mobile), NAA token for SignOps' own API (no Graph permission / zero Graph permissions), `GET /api/addin/outlook/signature` returns only the caller's own signature, token verified locally (tenant, aud, azp, scope, v2, no guests or app tokens), From-address check, fail-safe (inserts nothing on any error), off by default. Design `docs/phase2d-outlook-addin.md` | Complete (merged, `0c05ecb`, 2026-10-22). **Live M365 verification (2026-12-24):** Outlook on the web (`New mail` and `Reply`) and classic Outlook on Windows auto-insertion via silent NAA; clickable company logo capped proportionally at 180×60; missing-bundle handler returns 503. **2026-12-25:** Outlook for Android live-verified on Pixel 9a (PR #12, `a997565`) and shared/delegated mailbox `From:` switching (`OnMessageFromChanged` + `SupportsSharedFolders` + fail-closed delegate mapping, manifest `1.0.2.0`) live-verified in OWA (PR #11, `eda754f`). **v0.2.1 (2026-12-25):** delegated user mailboxes alongside shared mailboxes, plus the Exchange delegate sync script `scripts/sync-m365-delegates.ps1` (PR #13, `42f9123`). **v0.3.0 (2026-12-26):** opt-in compact signatures for Outlook replies and forwards (PR #15, `3d06365`; off by default, compact keeps the hidden dedup marker when a legal notice is active), live-verified in Outlook on the web on 2026-12-26 (new mail inserts the full signature and legal disclaimer; reply inserts the compact signature with no visible disclaimer and keeps the hidden `SIGNOPS-LEGAL` marker). **Native OS checks (2026-12-26):** Windows — `scripts/setup.ps1` and `scripts/sync-m365-delegates.ps1` parsed on PowerShell 5.1 and 7.5.4, 205 pytest tests passed; macOS (Apple Silicon) — `scripts/setup.sh` and `scripts/setup.py --defaults` succeeded, 134 pytest tests passed. Mac / new Outlook / iOS still unverified. **Internal vs. external rules (2026-12-27):** org `internal_domains` + `internal_signature_mode`, optional add-in payload fields, fail-closed client evaluation on compose/From/recipients-changed, manifest `1.0.3.0` (`OnMessageRecipientsChanged`; `DefaultMinVersion` 1.5 kept). Outlook add-in only; Gmail unchanged. Live client verification still open |
| 2e | IT sign-in (OIDC/SAML) replacing the static admin token: OIDC (Entra ID + Google, PKCE), server-side sessions, admin/viewer roles, named audit actors; token kept as opt-in break-glass; SAML deferred ([design](phase2-it-signin.md)) | Complete (merged, `8691c88`, 2026-10-22) |
| 2f | Simple secure Google setup: keyless DWD via IAM signJwt + setup script. Darren (2026-10-21): "make sure this process is as simple as possible for customers while also being secure". One Cloud Shell script (`scripts/google-setup.sh`: APIs incl. IAM, `signops-sync` with no roles, Token Creator on that account for the runtime identity only, optional Admin SDK role setup) plus one Admin console paste (DWD, `gmail.settings.basic` only); key file only as a fallback with a project-scoped policy exception; customer guide `docs/google-setup.md` (incl. the domain-wide reach of the signing permission and its mitigations), research `docs/google-keyless-design.md`; stubbed-gcloud/curl script tests | Complete (merged, `f6d509d`, 2026-10-21; customer-ID follow-ups (`1a247e0`)) |
| 2g | Keyless Google credentials in code: runtime identity (attached service account or Workload Identity Federation) + IAM `signJwt` for Gmail DWD and `generateAccessToken` for directory reads; key-file path kept; validated WIF credential file; tests | Complete (merged, `713faf2`, 2026-10-21); live keyless tenant test passed 2026-10-22 (merged, `ac3f6a2`; see follow-ups) |
| 2g-f | 2g follow-ups (review): re-check the opened WIF token file's real path (`/proc/self/fd`, macOS `F_GETPATH`, else re-resolve and compare inodes) against the allowlist (resolve-then-open race), refuse Google's reserved `gcp-` pool/provider prefix, lifespan handler instead of `on_event`, every dependency pinned, test-only packages split into `requirements-dev.txt`, universal hashed locks (`requirements.lock`, `requirements-dev.lock`; Linux, Windows and Apple Silicon macOS, CPython 3.11–3.13; Intel Macs use `requirements.txt`), unused `aiosqlite` dropped, `httpx2` 2.15.1 for the Starlette test client | Complete (merged, `81700dc`, 2026-10-21) |

### Open follow-ups

| Item | Status |
|---|---|
| Legal notice stored XSS and CSP (sandboxed previews, CSP + nosniff, https-only generated links, system fonts) | Done (merged, `fe18096`) |
| Console refresh nits from (keep unsaved template edits after a plan moves the default; report a failed template refresh) | Done (merged, `6bdff34`) |
| Template `legal_notice_id` must belong to the same org (`unknown_legal_notice`) | Done (merged, `79156af`) |
| Hardening: security headers on unhandled 500s, https-only links checked at save (API and CSV) with a startup count of stored bad links, wider console HTML-sink check, test environment isolation | Done (merged, `a099188`) |
| Null fields refused (422) on every Update schema; tighter save-time link rule (control characters, quotes, `<`/`>`, whitespace, `user@`, 500-character cap); keyless test subprocess ignores the repo `.env` | Done (merged, `d9ece02`) |
| One link rule for save and render (stored links that fail it are left out of signatures); Unicode format (`Cf`) characters and port 0 refused | Done (merged, `9c63be9`) |
| Org logo must be the org's own asset (`unknown_asset`, strict integer); render and `/assets` serving org-scoped | Done (merged, `6b32e07`) |
| Assets: PNG/JPEG/GIF/WebP only, typed by their bytes; `/assets` serves the stored type with nosniff, an inline filename and a sandbox CSP, never through a symlink, without leaking the open file, and answers HEAD; 2 MB upload cap (413); registered-URL logos must be https image links | Done (merged, `872f4f2`) |
| Live keyless Google tenant test (2g): manual GitHub Actions workflow (`keyless-live-test.yml`). GitHub OIDC goes through Workload Identity Federation, then IAM Credentials `generateAccessToken` mints a `signops-sync` token with the four read-only directory scopes, and the real directory sync runs. Output is counts and PASS/FAIL only. No billing account is needed: the APIs used require no billing, and the runner is a GitHub-hosted one. Setup and teardown: `docs/keyless-github-actions.md` | Done (merged, `ac3f6a2`). Run 39807055931 on 2026-10-22: PASS; created=4, groups=5 (1 group + 4 OUs), people=4, deactivated=0, conflicts=0 |
| `signops-sync` has no key: its JSON key was deleted on 2026-10-22 (Google rejects it) and the local key copy was shredded; the live test is keyless only | Done |
| Live 2c rules check (read-only): after the live sync, the same workflow seeds a throwaway rule set (one rule per synced group and OU) in the runner's throwaway DB, previews it, applies it locally, re-syncs and checks drift. It fails vacuous runs and needs the resync's own drift audit for that run (`sync_run=<id>`) to match. Counts only; no new scope, no `signJwt`, no Gmail call | Done (merged into `feature/keyless-wif-test`, `4985140`; promoted to main by, `9c6f57d`). Run 39815753150 on 2026-10-22: PASS; created=4, groups=5, people=4, group_rules=1, ou_rules=4, evaluated=4, assigned_by_rule=4 (group rule 3, OU rules 1/0/0/0), default=0, resync unchanged=4, drift 0/0/0, sync_drift_audit=match |
| 2d Outlook event-based add-in: server endpoint, add-in files, generated manifest, MSAL 5.25.1 bundle | Done (merged, `0c05ecb`) |
| 2e IT sign-in (OIDC) | Done (merged, `8691c88`) |
| Multi-worker lock: SQLite lease lock (`app_leases`, TTL + heartbeat + fencing) for directory sync, rules apply and Gmail push; crashed holders expire; abandoned sync runs closed and audited. Design: `docs/phase2-scheduled-sync.md` | Done (merged, `c2f7297`) |
| Scheduled directory sync: in-app scheduler, off by default (`DIRECTORY_SYNC_SCHEDULE_MINUTES` + `_PROVIDERS` + admin token), never overrides the deactivation guard, drift waits for IT review, audit actor `scheduler`; external cron can call the existing sync endpoint instead | Done (merged, `c2f7297`) |
| Hardening follow-ups: Gmail push lease check under a database lock stops as `lease_lost`; IPv6 sign-in rate-limit buckets per /64; `forwarded-allow-ips` guidance | Done (merged, `5487a24`) |
| Microsoft 365 test tenant: created 2026-10-22 on a Business Standard trial. The pilot mailbox is licensed. **Cancel the trial by 2026-11-21** (reminder set for 2026-11-14) | Done; cancel pending |
| Add-in Entra app registration in the test tenant: single-tenant, exposes only its own scope (no Graph permission), no client secret, admin consented | Done |
| Live Outlook add-in test (design section 11): temporary public HTTPS test deployment on Azure Container Apps (consumption plan, within the free grants), sideloaded manifest, licensed pilot mailbox. Outlook on the web passed on 2026-10-22 (design section 11.1); the deployment was torn down afterwards | Done for Outlook on the web (2026-10-22), classic Outlook on Windows (2026-12-24) and Outlook for Android (2026-12-25, PR #12, `a997565`); shared/delegated mailbox and delegated user mailbox `From:` switching added (PR #11, `eda754f`; PR #13, `42f9123` with `scripts/sync-m365-delegates.ps1`); compact reply/forward signatures live-verified in Outlook on the web 2026-12-26 (PR #15, `3d06365`); native Windows and macOS setup/test checks passed 2026-12-26; Mac / new Outlook / iOS still unverified |
| Add-in web fix : the live test found that `launchevent.js` never called `Office.onReady()`, so office.js skipped nested app auth setup in Outlook on the web and nothing was inserted. Top-level `Office.onReady()` (associate stays top level), rebuilt bundle, `test_web_runtime_calls_office_onready_before_associate`, bundle smoke test `addin/outlook/test/bundle-naa.test.js` in `addin-bundle.yml`, manifest version 1.0.1.0 (admins update and accept it again). Mailbox requirement stays 1.5 so Outlook mobile keeps working; a newer API would be a runtime check | Done (merged, `03733df`) |
| Review follow-ups 3 (`fix/review-followups-3`): seven review follow-ups from the / reviews; 1,135 tests on Python 3.13, | Done (merged, `5017361`) |
| Review follow-ups 4 (`fix/review-followups-4`): Review non-blocking follow-ups follow-ups. Sign-in rate limit adds an IPv6 /48 bucket (240); the tracked-bucket cap evicts the least recently used instead of refusing new addresses; the pending-login cap evicts from the client partition holding the most, so 17 IPv4 addresses can't push real users' logins out; lease `acquire` raises `LeaseDbBusy` only for a busy database; tests for 4 untested mutations; the add-in's node tests run in `addin-bundle.yml` | Done (merged, `bcbe09f`) |
| Review follow-ups 5 (`fix/review-followups-5`): Review non-blocking follow-ups follow-ups. `client_bucket` is a keyed pseudonym (HMAC-SHA256 with a key derived from a new per-install random key, `data/install.key`, 0600, never logged); tracked-bucket eviction at the cap pops from the front of an ordered table (O(1) amortized, no full copy under the lock, requester's own buckets kept); `start_login` takes the SQLite write lock up front (BEGIN IMMEDIATE) so concurrent workers can't overshoot the pending cap; docs say plainly that a neighbour in the same /48 or behind the same NAT can still evict a pending sign-in (retry) | Done (merged, `5af3af8`) |
| Review follow-ups 6 (`fix/review-followups-6`): review notes follow-ups. Install key hardening: the `signops/v1/` derivation prefix is pinned in a test; keys longer than 32 bytes fail closed like short ones; a POSIX key file more open than 0600 is logged (path only); a relative `SIGNOPS_INSTALL_KEY_FILE` fails startup; a start refused for a bad key returns 503 and isn't rate-counted; temp key files are gitignored. A test sweeps stale tracked buckets beyond the slot a start needs (catches a doubled stale threshold). Docs: deleting the key is harmless only while stopped, Windows relies on inherited ACLs, copying all of `data/` copies DB and key together | Done (merged, `440f84a`) |
| Review follow-ups 7 (`fix/review-followups-7`): Review follow-up notes. Install key: an `OSError` on the key path (a directory, a dangling symlink, a permission error) is the same `InstallKeyError` as a corrupt file, so sign-in answers 503 (never naming the path) and isn't rate-counted; a broken key is still re-read on every attempt (a fix needs no restart) but its error and permissions warning are logged at most once per 5 minutes per message, with a count, reset by a good read; the redundant `data/.install.key.*.tmp` `.gitignore` line is gone; docs: the key is created on the first sign-in, and any group or other permission bit warns; tests for mode `0o604`, a faked `os.name == "nt"` and the 503 page leaving out the key path. Add-in: a failed `acquireTokenSilent` (or an empty token) drops the cached MSAL client so the next compose builds a fresh one (rebuilt bundle, node tests on the source and the bundle) | Done (merged, `a13505e`) |
| Review follow-ups 8: Review non-blocking follow-ups notes. The throttled install-key log line should say "since the last report", not "in the last 300 s"; held-back counts are never flushed when attempts stop; a silent token call that hangs past the add-in's 20 s guard doesn't drop the cached MSAL client; a key path that raises something other than `OSError` (for example a NUL byte in the path) still gives a 500. All four done in review follow-ups 10 | Done (merged with follow-ups 10) |
| Review follow-ups 9 (`fix/review-followups-9`): review notes notes on slice 3a. Expiry and priority accept ASCII digits only (`[0-9]`, not `\d`) and the expiry must print back as the same 12 digits, so `strptime` can't pass a 10-digit or fullwidth value; every script checks `$RuleId` against a strict GUID pattern (`-cnotmatch`, `\z`) before any Set, Enable, Disable or Remove; tests kill six surviving mutants; the expiry is UTC end to end (server clock, UI label, `ParseExact` with `AssumeUniversal, AdjustToUniversal`; Exchange's handling UNVERIFIED); the rule also excepts the legacy `SIGNOPS-LEGAL` during migration (42 of 128 characters); font-stack check is split-and-fullmatch per family (no backtracking regex; the old one was exponential, review notes blocker) with a timing regression test, and stored values that fail it fall back to the default stack (`font_stack_default_used` on the status); app-wide regex sweep also fixed the plain-text tag strip in `render.py` (quadratic) and the audit summary regex in `static/audit.js`; `rotate` is a StrictBool; deferred `revokeObjectURL`; loud pwsh skip (`-rs`) and a pwsh CI job using the runner's preinstalled PowerShell 7 (wider paths filter, `.deb` fallback dropped); a full-suite CI workflow (`tests.yml`, read-only, SHA-pinned, hashed lock install, Python 3.11 to 3.13); flag-off 401/404 documented; runbook section 7 additions; 1,370 tests on Python 3.11, 3.12 and 3.13; mutation pass 56 of 56 killed (one survivor in the full pass killed by an added test) | Done (merged, `92bca86`) |
| Review follow-ups 10 (`fix/review-followups-10`): review notes approval notes plus the follow-ups 8 backlog. pytest-timeout 2.4.0 (pinned and hashed in `requirements-dev.lock`) fails any test after 60 s (SIGALRM, which interrupts a stuck `re`; the ReDoS tests have 5 s), proved with the nested-quantifier mutant (two 5 s timeouts instead of a hang); more refused font names (`"Arial; x"`, `"a<b>"` and friends, both quote styles); `static/audit.js` `appliedChangeCount` (both counts required, either order) tested in node; the server-rule form body tested field by field and in node (`clear_expiry` wiring); `tests.yml` comment on pwsh fixed. Follow-ups 8: the install-key log says "since the last report"; held-back counts are reported by a timer when the window ends, by a good read before it resets, and at shutdown; a NUL in the key path is refused at startup and any `ValueError` is the same `InstallKeyError` (503, not rate-counted); the add-in's token step (client creation plus silent call) has a 10 s limit that drops a hung MSAL client (10 + 8 s fetch < 20 s guard; bundle rebuilt); CI minute cuts (pull_request plus push to main only, concurrency that cancels older PR runs, path filters, job time limits) and the 0x1F/0x7F group tests | Done (merged) |

**Keyless live-test path (kept for reuse):** the WIF provider `signops-gha` (pool `signops-github`, project `signops-test`) is pinned to:
- repository ID `1427733243` and owner ID `217968908`;
- branch `feature/keyless-wif-test`;
- the workflow file `.github/workflows/keyless-live-test.yml`;
- `workflow_dispatch` (manual runs only).

The repo principalSet holds only `roles/iam.workloadIdentityUser` on `signops-sync`. That role covers `getAccessToken` but not `signJwt`, so this path can read the directory but not use Gmail DWD.

The trust pins the workflow's path, not its contents, and doesn't pin OAuth scopes; signops-sync's read-only Workspace admin role bounds what a token can do.

The GitHub side can't close the gap.
- Anyone with write access can change the workflow on that branch, including apps or tokens with `workflow` scope.
- A deleted branch can be recreated.
- Branch protection isn't available for private repositories on GitHub Free. On Pro it is, but without "restrict who can push", and admins bypass it by default.

So the between-runs control is on Google's side (decided 2026-10-22). The provider stays **disabled** between test batches and Darren toggles it (`gcloud iam workload-identity-pools providers update-oidc signops-gha … --disabled` / `--no-disabled`). The alternative is to remove the `workloadIdentityUser` binding between batches. Commands are in `docs/keyless-github-actions.md`.

### Public launch status (2026-12-28)

SignOps **v0.1.0** is public on [`darrenbell09/signops`](https://github.com/darrenbell09/signops) under Apache 2.0 with a required CLA. CLA Assistant is wired and active on pull requests. Branch protection and security scanning are enabled. Onboarding, architecture, and troubleshooting docs are in place; the admin UI has the Logo A branding pass and centralized Rollout tab; the README includes screenshots; and the interactive setup wizard (`scripts/setup.py`, `setup.sh`, `setup.ps1`) covers first-run configuration. **v0.2.0** adds official Docker/Docker Compose + GHCR publish (PR #10, `d768f26`), Outlook for Android support (PR #12, `a997565`), shared/delegated mailbox `From:` switching (PR #11, `eda754f`), and structured YAML GitHub Issue Forms (`f919519`). **v0.2.1** adds delegated user mailboxes alongside shared mailboxes and the Exchange delegate sync script `scripts/sync-m365-delegates.ps1` (PR #13, `42f9123`). **Shared mailbox auto-sync (merged PR #65; live-tenant follow-up in flight):** Graph heuristic auto-creates shared mailbox employees (`User.Read.All` + `GroupMember.Read.All` unchanged); optional server-side Exchange read (`Exchange.ManageAsApp` + custom `SignOps Exchange Recipient Read` role group) refreshes delegates when `M365_EXCHANGE_DELEGATE_SYNC=1`; R1–R3 and security Lows R4/R5/R6/R8/R10 closed pending independent re-review; design [shared-mailbox-auto-sync.md](designs/shared-mailbox-auto-sync.md), review [shared-mailbox-auto-sync-prebuild-review.md](security/shared-mailbox-auto-sync-prebuild-review.md). **v0.3.0** adds slice 3b Google Workspace server-side legal-notice enforcement (PR #14, `ab56291`) and opt-in compact reply/forward signatures (PR #15, `3d06365`). **v0.3.1** refreshes the IT console (Graphite & Deep Teal portal redesign, PR #16). **v0.4.0** is the current public release (`fff4f85` Phase 5 + multi-brand kits + internal/external rules; `main` also defaults Docker Compose to the GHCR image at `3175d5f`): Visual Signature Designer + advisory Deliverability Check (PR #21), multi-brand kits per tenant (PR #19, `8669855`), and Outlook internal vs. external signature rules (PR #18, `3c7326f`).

**Still open (not launch blockers):** hosting provider for hosted SignOps (see Open decisions); optional Mac / new Outlook / iOS live checks for the Outlook add-in; live check of the slice 3b Google Workspace footer / Content compliance runbook in a Google Admin console (automated tests only so far); live client verification of internal vs. external Outlook rules.

Customer setup for 2a: [`docs/self-hosted-setup.md`](self-hosted-setup.md) (Entra app registration with certificate credential; Google service account, custom admin role, project in the customer's own Cloud org). For 2b: section 3 of the same guide (separate push service account, DWD entry for exactly `gmail.settings.basic`, how to revoke). Recommended Google setup from 2f on: [`docs/google-setup.md`](google-setup.md) (keyless, one script and one paste).

Slice numbering changed on 2026-10-21: Gmail signature push moved up to 2b, and Group/OU → template rules moved to 2c.

## Phase 3 — Server-side enforcement (in progress — north star)

Design: [`docs/phase3-server-side.md`](phase3-server-side.md) (options per mail stack, permission map, dedup, rollback, recommended slice 3a, decisions D1–D8 at defaults; W1–W5 still Darren's).

Goal: signature + legal on every outbound message; employees cannot remove. (Caveat for 3a: anyone who types the org's dedup marker suppresses the server notice; mitigated, not closed, by a per-org random marker. See design section 4.)

- Server-side append (Exchange transport / Google compliance / neutral SMTP relay)
- Dedup so threads don't stack legal notices
- Coverage for mobile + CRM senders
- Monitoring: missing signature, duplicates, mail-flow health
- Rollback switch for transport rules

This is when SignOps matches "IT in control" vs client-side-only gaps.

| Slice | What | Status |
|---|---|---|
| 3a | Microsoft 365 legal-notice mail flow rule: SignOps generates the scripts (backup, create in Audit, enforce, update, disable/enable, remove), IT runs them; per-org marker; no new SignOps permission | Merged (merged, `8e0b76f`); follow-ups 9 merged. **Live verified 2026-12-24:** Exchange Online server-side enforcement with hidden `SIGNOPS-LEGAL` dedup marker (zero-size `mso-hide:all` / `font-size:0` table so Outlook on the web does not show the marker while `ExceptIfSubjectOrBodyContainsWords` still matches) |
| 3b | Google Workspace server-side legal-notice enforcement: SignOps generates sanitized Append footer HTML and plain text with the per-org hidden dedup marker, plus a downloadable Content compliance Markdown runbook (dedup on the same marker); IT pastes them in Google Admin. Zero new Google Workspace permissions; no Google Admin API write | Merged (PR #14, `ab56291`, v0.3.0). Automated tests only; live Google Admin console check still open |

## Phase 4 — Optional growth (deferred)

- Campaign banners / scheduled CTAs — paid commercial side (decided 2026-12-25)
- Click analytics (explicit Legal/Marketing buy-in) — paid commercial side
- MSP / agency multi-organization workspaces (single-tenant multi-brand **kits** shipped in v0.4.0; cross-org MSP management stays commercial)
- SOC 2 / audit packages for enterprise procurement

## Phase 5 — Visual Signature Designer (complete on main, v0.4.0)

Goal: IT designs locked signatures visually without hand-writing HTML, while keeping Outlook-safe table output and the Raw HTML escape hatch for power users. Employees still do not design signatures.

**Architecture:** Use `@usewaypoint/email-builder` (EmailBuilder.js, MIT license, commercial-friendly for both Apache 2.0 open core and proprietary `signops-pro`) compiled into a self-hosted static bundle at `static/builder/dist/` served by FastAPI. Runtime stays pure Python (`python:3.12-slim` Docker image; Node is build-time / CI only). Keep Classic parameter-driven templates byte-identical. Additive SQLite columns on `signature_templates`: `editor_mode`, `visual_json`, `visual_snapshot_json`, `html_body`, `compact_html`. Unified render entrypoint (`services.render_employee`) for classic / visual / raw_html across employee signature API, Outlook add-in, Gmail push, and export. CI workflow `builder-bundle.yml` fails if committed dist drifts.

**Designer swap (PR #45, in review):** a pinned `signops-designer` build in `static/designer/` replaces EmailBuilder.js and its `insane` dependency. Python validates and compiles schema-2 documents, migrates v1 documents on read, and uses self-hosted social PNGs. See `docs/plans/ui-redesign.md` sections 7 and 12.

**Features (implemented):**

- 7 curated starter signature layouts + Start Blank (Raw HTML), with constrained 7-block palette (`identity`, `columns`, `logo`, `contact`, `social`, `cta`, `divider_legal`); `block-html` forbidden client- and server-side
- Clickable `{{token}}` merge chips (exact DB / brand field names); empty fields auto-collapse
- Structured `visual_json` + compiled Outlook-safe table HTML; Visual → Raw HTML detach retains `visual_snapshot_json`; restore / fresh starter for Raw → Visual
- Live preview with same-org licensed user or sample employee (external/internal, new/reply, desktop/narrow); sandboxed `srcdoc` iframes only
- Fail-closed security invariants S1–S12 (sanitize on save/preview/render, CSP `'self'`, same-org isolation, external_only stripping, compact_html for replies, Gmail hash stability, bundle CI)
- Advisory **Deliverability Check** on template preview (`deliverability_warnings`): HTML size, link count, URL shorteners, visible URL mismatch, off-domain images, images without compact reply — local/deterministic, never blocks save

**Phase gates:**

- ~~UX design spec finalized before coding~~
- ~~Pre-build security & architecture review~~ (invariants in implementation)
- ~~Post-build security & architecture coverage~~ (mandatory S1–S12 tests in `tests/test_phase5_visual.py` + deliverability tests; merged as PR #21)
- ~~Repo docs updated for v0.4.0~~ (PROJECT_PLAN Phase 5 status; user-facing docs aligned with release capabilities)

## Phase 6 — IT sign-in only (complete on main, v0.6.0)

Goal: Microsoft Entra ID and Google Workspace sign-in are the only ways into the admin console and management APIs. Remove the shared admin token and the first-admin password login. Decision by Darren, 2027-01-01. UX: login page based on a centered logo, heading and stacked provider buttons; show only configured providers. Pre-build security & architecture review: [`docs/security/phase6-signin-only-prebuild-review.md`](security/phase6-signin-only-prebuild-review.md). Shipped on main in PR #76 (`77649b3`); release notes: [`docs/releases/v0.6.0.md`](releases/v0.6.0.md).

- Single `/login` page: **Sign in with Microsoft** and/or **Sign in with Google**
- First-run setup from the server itself (direct localhost) or with a single-use, expiring setup code written to the server log
- Recovery through a command run on the server
- Built-in scheduler for automatic directory sync; signed-in admins keep **Sync now**
- No new Microsoft Graph or Google permissions: sign-in keeps `openid profile` for Entra and `openid email profile` for Google
- Non-goals: email or magic-link sign-in, passwords, passkeys, API keys, device-code sign-in, hosted multi-tenant auth

**Access:** Entra app roles `SSO_ENTRA_ADMIN_ROLE` (`SignOps.Admin`) and `SSO_ENTRA_VIEWER_ROLE` (`SignOps.Viewer`); Google users through `SSO_ADMIN_EMAILS`. Preserve existing console user roles managed at `/api/admins`. Sessions keep `SSO_SESSION_IDLE_MINUTES` (default 30) and `SSO_SESSION_MAX_HOURS` (default 8). Every console and management API audit event names the signed-in person; automatic runs remain `scheduler`.

**Separate employee access stays:** the Outlook add-in's signature endpoint continues to verify its own Entra access token. Licensed users using the add-in do not need a console admin role. Public signature images and health checks stay public.

### Proposed setup and recovery design

Times and command names below are locked by the pre-build review unless a follow-up review changes them.

1. **Fresh install.** On first start with no sign-in configured, generate a setup code and write it once to the server log. Lifetime: 30 minutes. Persist only its hash. Multiple workers issue a single code. Restart rotates an unused outstanding code (invalidate old hash, print one new code) so operators who lost the log line can continue without the recovery CLI.
2. **Unlock.** A direct localhost request can start setup without the code when the raw socket peer is loopback, no forwarding headers are present, Host is loopback, and no trusted-proxy deployment is configured. Any other request must submit the code in a POST body. Both receive a separate, short-lived setup session (30 minutes) that cannot call console APIs. When `SIGNOPS_TRUSTED_PROXIES` is set, code-free unlock is disabled.
3. **Connect sign-in.** Confirm the public address, configure **one** IdP (Microsoft **or** Google — single tenant / single IdP), and verify a test sign-in as an administrator before finishing. Store provider secrets in owner-only files or the existing secret storage pattern. Environments already configured with valid `SSO_PROVIDERS` and provider settings start directly with sign-in. Dual-provider env remains a tested edge case only.
4. **Finish.** Atomically mark setup complete, discard setup codes and setup sessions, and close `/setup`.
5. **Recovery.** Command: `python -m app.recover_signin` (Docker: `docker compose exec signops python -m app.recover_signin`). It reopens setup for sign-in settings only, prints a new single-use code, and revokes existing console sessions and pending logins. Recovery always requires that code, including on localhost. If the recovery window expires unfinished, setup closes again and the console stays closed until another recovery command or a still-valid existing configuration allows access. Data is never deleted. Env/`.env` overrides wizard-saved settings; recovery surfaces conflicts instead of silently ignoring them.
6. **Scheduling.** Keep the current scheduler lease and deactivation guards. The scheduler is off by default today; the setup flow should offer to turn it on when a directory is connected, and release notes must tell operators using external cron to set `DIRECTORY_SYNC_SCHEDULE_MINUTES` and `DIRECTORY_SYNC_SCHEDULE_PROVIDERS` before upgrading.

### Upgrade

- Existing installs with valid IT sign-in continue working.
- Existing token-only or local-password installs keep their data but close the console until the operator configures sign-in or runs the recovery command. Don't treat an existing install as a fresh install just because its sign-in settings are missing.
- Remove both legacy settings from the configuration model. Because `Settings` ignores extra variables, detect leftover `SIGNOPS_ADMIN_TOKEN`, `SSO_ALLOW_ADMIN_TOKEN` and `SIGNOPS_SETUP_TOKEN` by name only and log a warning that they have no effect. Never log values or grant access.
- Migration deletes local console sessions and stops reading `data/signops-secrets/admin.token` (the actual location depends on the database path; see `secrets_dir()`). Remove `setup:admin_hash`, legacy setup-token fingerprint and old setup sessions. Tell operators how to remove the old token file and environment entries; document backup before upgrade. Downgrading requires restoring that backup.
- Keep historical audit events attributed to `admin-token`; don't rewrite history.
- CSV-only installs also need Microsoft or Google sign-in. Sign-in still uses its own app registration.

### Token removal change list

**Configuration and core gate**
- `app/config.py`: remove `signops_admin_token` and `sso_allow_admin_token`; update comments on API docs and scheduled sync. Add persistence/loading for wizard-saved sign-in settings.
- `.env.example`: remove `SIGNOPS_ADMIN_TOKEN`, `SSO_ALLOW_ADMIN_TOKEN` and operator-supplied `SIGNOPS_SETUP_TOKEN`; document generated setup codes and schedule-only automatic sync.
- `app/auth.py`: remove token branches. `require_admin`, `_authenticate` and `admin_gate` accept only IT sign-in sessions. Reject any management request carrying an Authorization header unless it is an explicitly separate endpoint such as the Outlook add-in. With no valid provider, return 503 and keep the console closed.
- `app/auth.py` `require_session_admin_role`: fail closed unless the caller is an authenticated admin session.
- `app/auth.py` public paths: remove `/api/local-login`, `/api/local-session`, `/api/local-logout`. Unauthenticated `/` and `/directory` redirect to `/login`. Keep `/login`, health, necessary login static files, signature images and add-in runtime files public.
- `app/sso.py`: remove `token_accepted()`, token fields from `/auth/config`, and `token` from `ConsoleAuth`. Replace `_page()` and denial/error responses with the shared login page.

**Routes, setup, scheduler, Outlook, frontend, deploy templates, docs, tests**
- Full file-level list is in the kickoff / pre-build review. Highlights: setup wizard drives activation from persistent setup state (no pre-set `SIGNOPS_SETUP_TOKEN`); finish requires administrator test sign-in and never returns `admin_token`; `scripts/sync-m365-delegates.ps1` no longer uploads with a token; VM/cloud templates stop emitting setup-token secrets as the long-term unlock and document log/recovery instead; test fixtures replace shared bearer `AUTH` with signed-in admin/viewer session helpers.

### Slices

| Slice | Scope | Status |
|---|---|---|
| 6a | Pre-build security and architecture review; finalize this design and the UX spec | Done (PR #75; this plan section + [`docs/security/phase6-signin-only-prebuild-review.md`](security/phase6-signin-only-prebuild-review.md); Studio PASS 2027-01-01) |
| 6b | First-run setup with generated code, sign-in configuration, admin test sign-in, recovery CLI | Done (PR #76) |
| 6c | New login page and all error states, light and dark | Done (PR #76) |
| 6d | Remove admin token, local password login and token automation; migration; scheduler and Outlook changes; docs and tests | Done (PR #76) |

All slices landed behind ordinary PRs against main (#75 docs/plan, #76 product). Darren cuts the v0.6.0 release (v0.5.0 skipped).

### Phase gates

- [x] UX spec finalized and checked by Studio before coding
- [x] Pre-build security and architecture review (high-risk: auth and secrets)
- [x] Independent post-build security and architecture review; no open High or security findings (Pass on PR #76 tip)
- [x] CI green on the Phase 6 merge (live Microsoft/Google tenant sign-in remains an operator verification item at cut time)
- [x] Studio design check for the login and setup pages
- [x] README, `.env.example`, setup guides and this plan updated in the feature PRs (release-prep follow-up for plan status + release notes)
- [ ] High-risk merge approval per security guardrails; Darren cuts the release

## Rollout playbook (product + ops)

1. IT sets brand kit + locked template + legal notice
2. Import employees (CSV → later directory sync)
3. Pilot 10–20 across Outlook Win/Mac/Web + Gmail
4. Fix image sizes / missing fields / legal text
5. Assign remaining users; communicate install or auto-push
6. Phase 3: enable server-side for compliance coverage

## Legal notice rules

- Separate admin module from visual signature
- Version + effective date; prior versions deactivated
- Dedup marker (e.g. `SIGNOPS-LEGAL`) for thread exceptions: rendered as a hidden sibling zero-size table (`display:none;font-size:0;line-height:0;max-height:0;overflow:hidden;mso-hide:all;color:transparent;`) so Outlook on the web does not display it while Exchange Online still matches extracted body text
- Company logo: when `website_url` is https, the logo `<img>` is wrapped in a link; display size fits proportionally into 180×60 (explicit `width`/`height` for classic Outlook, `max-width`/`max-height` CSS for modern clients)
- Controls: apply external / apply internal
- Preview shows signature body + legal as recipients see them

## SharePoint & assets

| Mode | Status |
|---|---|
| Local upload | Phase 1 — done |
| Register public/guest HTTPS URL | Phase 1b — done |
| SharePoint Graph picker + "publish for email" | After Phase 2 (deferred 2026-10-20; URL registration covers it) |
| S3 / R2 / Drive adapters | Phase 2+ |

## Repo layout (MVP)

```
app/                    FastAPI app, models, render, services, visual, deliverability
app/providers/          Directory / Asset / Deploy adapters
static/                 IT admin console (HTML/JS/CSS)
static/designer/        Visual Signature Designer (pinned signops-designer build)
addin/outlook/          Outlook add-in source, committed bundle, tests
tests/                  pytest
docs/PROJECT_PLAN.md    This document
docs/setup.md           Setup hub (getting started, directory connect, Advanced)
docs/getting-started.md Choose where to run SignOps
docs/advanced.md        Docker, Python, .env, production
docs/plans/easy-setup.md  Easy deploy and first-run plan (planning only)
docs/plans/easy-setup-security-review.md  Phase 0 pre-build security review
docs/architecture.md    How SignOps works
docs/self-hosted-setup.md  Directory sync, Gmail push, IT sign-in, server-side notice
docs/phase2d-outlook-addin.md  Outlook add-in
docs/open-core-boundary.md  Open core vs paid commercial boundary
README.md               How to run; feature overview
```

## Open decisions

- ~~Production shared-mailbox handling: automatic vs manual script only?~~ **Decided (owner):** automatic. **(A)** Scheduled/manual M365 directory sync auto-adds shared mailboxes from Graph under existing `User.Read.All` + `GroupMember.Read.All` (no new Graph permissions). **(B)** Opt-in read-only Exchange Online access (`Exchange.ManageAsApp` + custom role group `SignOps Exchange Recipient Read` = View-Only Recipients + Mail Recipients child stripped to `Get-RecipientPermission`) keeps Send As / Send on Behalf delegates current when `M365_EXCHANGE_DELEGATE_SYNC=1`. Off by default; when off, behaviour equals (A) and `scripts/sync-m365-delegates.ps1` remains the manual path. Design [`docs/designs/shared-mailbox-auto-sync.md`](designs/shared-mailbox-auto-sync.md); pre-build review [`docs/security/shared-mailbox-auto-sync-prebuild-review.md`](security/shared-mailbox-auto-sync-prebuild-review.md). **Status:** implementation complete on PR #65 (O1–O3, M3–M13, N13, R1–R3, security Lows R4/R5/R6/R8/R10, and L1). Independent re-review of `8fd7fd5` was Pass with non-blocking Lows. Issue #66 Lows R7, R9, and R11–R13 are closed on the follow-up branch, together with PR #71 remaining Lows L1–L4 and L6. **Live-tenant follow-up:** per-mailbox Send As for all in-scope `UserMailbox` + `SharedMailbox` (ignore system recipient rows), surface `ok=false` script errors into `run.error`, grant-script dehydrated-org / role-entry / Linux-macOS browser / credential-type / New-RoleGroup Id fixes, and propagation docs.

- ~~Primary mail stack for Phase 2~~ Decided 2026-10-20: both Microsoft 365 and Google Workspace.
- ~~Merge Phase 1b to main before starting Phase 2?~~ Decided 2026-10-20: yes; merged as GitHub #2.
- ~~SharePoint Graph integration in Phase 2?~~ Decided 2026-10-20: not needed; URL registration is enough for now.
- ~~Hosting / auth model for customers (self-hosted vs hosted multi-tenant)?~~ Decided 2026-10-21: both eventually, starting self-hosted by each customer's IT (their own Entra app registration / Google service account in their tenant); hosted multi-tenant later.
- ~~Scheduled campaign banners / CTAs: open core or paid?~~ Decided 2026-12-25: scheduled campaign banners/CTAs stay on the paid commercial side, alongside click analytics, hosted SaaS, MSP multi-tenant, SAML/advanced RBAC and commercial support. Google Workspace server-side legal enforcement (3b) and compact reply/forward signatures stay in the open core (both shipped in v0.3.0).
- Hosting provider for hosted SignOps: not decided. Research (2026-10-22) recommends DigitalOcean App Platform with Managed PostgreSQL early on (about $20/month for 1 customer, about $61/month for 5), then Fly.io with Managed Postgres at 20+ customers (about $372/month at 20).
- Easy setup path (2026-12-29, partially resolved): Azure, AWS, Google Cloud, and a VPS are planned as equal self-host options, each with Easy setup and Advanced setup. Remaining open defaults: Microsoft 365 connect ships first as a generated script; first run may use the provider-generated HTTPS hostname; local admin for first run, then prompt for IT SSO; no SignOps-owned multi-tenant app for now. Details: [`docs/plans/easy-setup.md`](plans/easy-setup.md) section 9.
- ~~Shared and delegated mailboxes in the Outlook add-in?~~ Decided 2026-10-22 (Darren): deferred. Not planned now; it stays a later Phase 2 item, to be taken up when a customer needs it (`docs/phase2d-outlook-addin.md` section 11.2). Until then the add-in fails closed (no signature) when the compose From isn't the signed-in user. On 2026-12-25 this was implemented and live-verified for `v0.2.0` (PR #11, `eda754f`) with fail-closed `is_shared_mailbox` + `shared_mailbox_delegates` authorization.
- ~~Public HTTPS host for the live add-in test?~~ Resolved 2026-10-22: a temporary Azure Container Apps test deployment (consumption plan, within the free grants), torn down after each run; Vercel wasn't used. This is separate from the hosting provider for hosted SignOps above, which is still open.
- ~~Launch decision, not decided yet (Darren): Open source at public launch (after a separate side project ships): leaning open core under FSL (source-available, not OSI open source; converts to Apache 2.0 after 2 years), with a CLA and a SignOps trademark. Open: everything one org needs to self-host. Paid: hosted, MSP multi-tenant, advanced roles and audit log, support. Keep admin SSO free. Before going public: secret and tenant-name history scan plus a history squash, SECURITY.md with private vulnerability reporting.~~ Superseded 2026-10-24 by the open-core decision below, and its earlier timing superseded 2026-10-27 (kept as history).
- ~~Open source model?~~ Decided 2026-10-24 (Darren): SignOps will be open core with closed commercial features. The public repo holds everything one organization needs to self-host. Commercial features (hosted service, MSP multi-tenant, advanced roles and audit log, support tooling) live in a separate private repo or package and are not in the public repo. See Open-source release checklist.
- Open-source release questions (Darren):
 - ~~License for the open core?~~ Decided 2026-10-27 (Darren): Apache 2.0 for the open core. FSL (source-available) is not used.
 - ~~Whether admin SSO stays free?~~ Decided 2026-10-27 (Darren): yes, admin SSO stays free in the open core.
 - ~~When to go public?~~ Decided 2026-10-27 (Darren): when the open-source release checklist is done. Not gated on any other project shipping; the earlier timing leaning is superseded.
 - ~~Whether to require a CLA?~~ Decided 2026-10-27 (Darren): yes, require a Contributor License Agreement. Assignee is Darren Bell for now, with successors and assigns provision for a future LLC. Full legal text to be finalized before public launch.
 - ~~Public home?~~ Decided 2026-10-27 (Darren): keep SignOps in the original personal GitHub repo for now (superseded 2026-12-24: public home is `darrenbell09/signops`). Do not create a GitHub org or transfer yet.
 - ~~When to flip the repo from private to public?~~ Decided 2026-10-27 (Darren): flip only after full testing is complete (align with open-source release checklist completion / live proof done).
 - ~~Support channel?~~ Decided 2026-10-27 (Darren): GitHub only (Issues / Discussions as appropriate). No Discord at launch. When SECURITY.md and support docs are added later, they should point to GitHub private vulnerability reporting and GitHub as the contact surface.
 - ~~Trademark?~~ Decided 2026-12-24 (Darren): trademark registration declined.
- ~~Merge gate while GitHub Actions can't run?~~ **Done** (superseded 2026-11-01; confirmed 2026-11-02). Decided 2026-10-24 (Darren): while a billing limit blocked GitHub Actions jobs until the minutes reset on **2026-11-01**, a PR could merge only with reviewer approval, latest main, the full suite passing **locally** on Python 3.11–3.13 at the head SHA (`SIGNOPS_REQUIRE_PWSH=1`, `docs/` and `README.md` removed as in CI, add-in bundle rebuild and node tests when `addin/` changed, one PR at a time, merge pinned to the tested SHA). **From 2026-11-01 the merge gate is again reviewer approval plus green GitHub CI** — `tests.yml`, and `addin-bundle.yml` when `addin/` changes; keep workflows lean. Proof after reset: workflow re-run 40876409778 on main @ `0ffb7b79` passed Python 3.11–3.13 on 2026-11-02. **Running the same suite locally is optional**, not required for merge.

## Open-source release checklist

Follows the 2026-10-24 open-core decision and the 2026-10-27 decisions (Apache 2.0, free admin SSO, CLA requirement, GitHub-only support, personal repo home, flip repo public after full testing; release when this checklist is done; see Open decisions). Not started unless marked.

- Done (2026-10-27): Gmail push live test - proven with one user in a test Google Workspace (key_file mode, then key deleted). Workspace cancellation scheduled 2026-10-30.
- Live tests left:
 - Outlook desktop: classic Outlook on Windows done (live-verified 2026-12-24). Outlook for Mac and new Outlook still unverified; Outlook for iOS still unverified.
 - Phase 3a Enforce-mode external test mail: done (live Exchange Online enforcement verified 2026-12-24).
- Done: Phase 3a part 2 live results (2026-10-24, Audit mode, rule restored afterwards):
 - Clearing the expiry with `$null` works.
 - The word list is replaced on update, not merged.
 - Exchange accepted notices of up to 12,177 UTF-8 bytes (8,718 UTF-16) with no error (acceptance only; rendering not checked), so the generator's 7 KB UTF-8 budget is conservative and stays.
 - The expiry is stored as a UTC instant, the same 17:00Z whether written from a UTC or a Chicago session, so the time-zone question is closed.
- Done (2026-10-28): Code separation - `docs/open-core-boundary.md` defines the commercial/plugin boundary (open core = everything for single-org self-hosting; commercial = hosted service, MSP multi-tenant, advanced roles and audit log, support tooling). Current codebase confirmed clean: no commercial-only code exists. Extension points documented but deferred until commercial features are developed (docs + light scaffolding, not a refactor).
- Done (2026-10-28): Git history scan - `docs/history-scan.md` documents gitleaks v8.21.2 scan of 266 commits. Result: no real secrets or private data found (only benign test fixtures and docs). Recommendation: publish as-is without history rewriting.
- Done: Add SECURITY.md (pointing to GitHub private vulnerability reporting), CONTRIBUTING.md (with CLA requirement section), the Apache 2.0 LICENSE file, CLA document (stub at root, full text in docs/), GitHub issue templates (bug + feature), and PR template. Self-hosted install docs already present in docs/self-hosted-setup.md.
- Done (2026-10-28, merged, merge commit 0ffb7b79): CLA document text - full Individual and Entity Contributor License Agreement legal text added to docs/CLA.md, naming Darren Bell as the assignee with successors and assigns provision for a future LLC. Includes inbound license grant (not copyright assignment), right to relicense for open-core dual licensing, patent grant, representations, and Louisiana governing law.
- Done (2026-12-24): CLA Assistant wired and active on pull requests (webhook checks and prompts contributors on first PR). CONTRIBUTING.md and docs/CLA.md document the live signing flow.
- Done: Support documentation pointers reference GitHub (Issues / private vulnerability reporting as appropriate). No Discord.
- Done (2026-10-22, slice 2e merged, squash 8691c88): Admin sign-in with an IT account (SSO) instead of the token for self-hosters. OIDC implemented for both Microsoft Entra ID and Google Workspace (authorization-code flow with PKCE, server-side sessions, admin/viewer roles, named audit actors). Free in open core. Self-hosters can turn on IT SSO per docs/self-hosted-setup.md section 6 (separate app registration, openid/email/profile scopes only, no Graph/API permissions). Admin token remains available as opt-in break-glass (SSO_ALLOW_ADMIN_TOKEN=true) or for automation. Design: docs/phase2-it-signin.md.
- Done (2026-10-28, ): Logo preview bug fixed. Root cause: when PUBLIC_BASE_URL doesn't match the actual server host (tests set `http://testserver`, server on 127.0.0.1), CSP `img-src 'self'` policy in sandboxed iframes blocks cross-host image loads. Fix: signature API returns both `html` (absolute URLs for Copy HTML button) and `preview_html` (rewritten, scoped to PUBLIC_BASE_URL only). Template preview rewrites `html` on the server. Gmail push, Outlook render, and export keep absolute https URLs. Regression tests: `tests/test_logo_preview_sandbox.py` (8 tests verify Gmail/Outlook/export/signature API use absolute https URLs, preview_html uses relative, CDN URLs with `/assets/<n>/` path shape preserved) plus static guard that `state.lastHtml` and `#htmlSource` stay on absolute `data.html`.
- Done (2026-10-28): Sweep customer copy verified: the codebase already uses "licensed users" consistently throughout customer-facing UI, README, and docs. Never use "seats" in customer-facing copy.
- Done (2026-12-24): Live M365 testing completed — Entra ID SSO; optional PostgreSQL via `DATABASE_URL` (SQLite remains the self-hosted default); fail-closed admin auth everywhere; Outlook on the web (`New mail` and `Reply`) + classic Outlook on Windows auto-insertion via silent NAA (zero Graph permissions); hidden `SIGNOPS-LEGAL` dedup marker; clickable company logo capped proportionally at 180×60; Exchange Online server-side enforcement verified.
- Done (2026-12-24): Trademark registration declined.
- Done (2026-12-25): v0.2.0 (Docker/Docker Compose + GHCR publish, Outlook for Android, shared/delegated mailbox `From:` switching) and v0.2.1 (delegated user mailboxes + `scripts/sync-m365-delegates.ps1`).
- Done (2026-12-26): v0.3.0 released on `main` (`3d06365`): slice 3b Google Workspace server-side legal-notice enforcement (PR #14) and opt-in compact reply/forward signatures (PR #15, live-verified in Outlook on the web).
- Done (2026-12-26): v0.3.1 Graphite & Deep Teal portal redesign (PR #16).
- Done (2026-12-27): **v0.4.0** released (`fff4f85`): Phase 5 Visual Signature Designer + advisory Deliverability Check (PR #21); multi-brand kits per tenant (PR #19, `8669855`); Outlook internal vs. external signature rules (PR #18, `3c7326f`).
- Done (2026-12-28): Docker Compose defaults to the published GHCR image (`ghcr.io/darrenbell09/signops:latest`); upgrade path `docker compose pull && docker compose up -d` (PR #22, `3175d5f`).
- Done (2026-12-24): public launch of v0.1.0 on `darrenbell09/signops` (Apache 2.0 + CLA, CLA Assistant active, branch protection and security scanning, full docs, Logo A + UI overhaul, centralized Rollout tab, README screenshots, setup wizard).

## Prioritized post-v0.4.0 backlog

Aligned with [`docs/open-core-boundary.md`](open-core-boundary.md). The items below are single-organization open-core work: everything one organization needs to self-host stays in this public repository. Tier 2 (paid Pro and hosted SaaS launch work) is commercial and is tracked outside this repository. Campaign banners, click analytics, hosted SaaS, and MSP multi-tenant management stay on the paid commercial side.

### Tier 1 — Shipped in v0.4.0 (kept for history)

1. ~~**Internal vs. external signature rules**~~ — **Done (PR #18, `3c7326f`, v0.4.0):** Outlook add-in fail-closed exact-domain rules (`same` / `compact` / `none`), org settings + manifest `1.0.3.0` with `OnMessageRecipientsChanged`. Exchange transport-rule pairing and live client verification still open.
2. ~~**Multi-brand kits per tenant**~~ — **Done (PR #19, `8669855`, v0.4.0):** First-class brand kits per subsidiary/domain inside a single M365 or Google Workspace tenant without manual HTML workarounds. Precedence: employee assignment → exact sender email domain → template → organization fields (implicit fallback; no auto-created default kit). Gmail push requires a re-push after brand changes; Outlook add-in cache TTL applies. This is single-organization brand control, not MSP multi-tenant management.
3. ~~**Visual Signature Designer (Phase 5)**~~ — **Done (PR #21, `fff4f85`, v0.4.0):** IT visual template editor via `@usewaypoint/email-builder` (MIT) + advisory Deliverability Check; self-hosted `static/builder/` bundle, Node build-time only, constrained palette, merge chips, JSON + compiled HTML, live employee preview; Raw HTML tab kept. Security tests S1–S12. See Phase 5.

### Remaining open-core work

4. **Live client verification pass** — End-to-end live verification on Outlook for Mac, Outlook for iOS, New Outlook for Windows desktop, and Google Workspace Admin console Phase 3b Append footer paste; live verification of Outlook internal vs. external rules.
5. **Easy setup** — Plan: [`docs/plans/easy-setup.md`](plans/easy-setup.md). Phase 0 pre-build security review: [`docs/plans/easy-setup-security-review.md`](plans/easy-setup-security-review.md). Phase 1 docs: [`docs/getting-started.md`](getting-started.md). Easy setup ships Azure, AWS, Google Cloud, and VPS paths plus the in-app wizard. Docker Compose stays an Advanced option.

### Post-launch v0.4.1 backlog (planned — not shipped)

- ~~**Dark-mode logo warning (Deliverability Check):**~~ **Done:** advisory `dark_logo_dark_mode` on template preview for local dark-on-transparent PNG logos.
- ~~**Email dark-mode colors (visual compile):**~~ **Done:** `color-scheme` meta + allowlisted `@media (prefers-color-scheme: dark)` / `[data-ogsc]` CSS, mid-contrast light inline baseline, designer dark text/link/icon overrides; brand social icons use tiled PNGs (Outlook-safe); mono sets still dual-swap when `PUBLIC_BASE_URL` is https.
- **Admin "Update available" notice (opt-in / disableable):** when a newer GHCR release exists, show a non-blocking notice in the admin console with links to release notes and a copyable `docker compose pull && docker compose up -d` command. Disable with `SIGNOPS_UPDATE_CHECK=false`. Explicitly **no** `docker.sock` self-update button and **no** silent auto-updates — IT always runs the upgrade command themselves. **Not in the code yet;** do not set or document this env var as available.

### Tier 3 — Demand-driven (build when users ask)

5. **IT-approved signature picker in Outlook** — Switch between 2–3 IT-approved signatures in compose (e.g., multilingual or dual-role teams).
6. **Restricted employee self-service** — Opt-in editing of strictly IT-allowed fields (pronouns, mobile phone, LinkedIn) when directory data is incomplete, while brand/title/legal stay locked.
7. **Additional directory connectors** — Okta Universal Directory, JumpCloud, SCIM, and LDAP adapters beyond M365 and Google Workspace.

**Deliberate non-goal:** Cloud SMTP mail-flow relay — SignOps intentionally avoids intercepting outbound mail traffic, keeping zero mail-flow interception as a core privacy and security differentiator.

## Changelog (plan tracking)

| Date | Event |
|---|---|
| 2027-01-01 | **Release decision:** skip **v0.5.0**. Next tag is **v0.6.0**, covering everything on `main` since **v0.4.0** (UI v6, Easy setup, shared-mailbox auto-sync, Phase 6 IT sign-in only, and related fixes). Owner cuts the tag; agents must not merge the cut or publish the GitHub release unless asked. Notes: [`docs/releases/v0.6.0.md`](releases/v0.6.0.md). |
| 2027-01-01 | **Phase 6 complete on main (v0.6.0):** IT sign-in only — Microsoft Entra ID / Google Workspace for console and management APIs; removed `SIGNOPS_ADMIN_TOKEN`, `SSO_ALLOW_ADMIN_TOKEN`, `SIGNOPS_SETUP_TOKEN`, `admin.token`, and first-admin password. First-run setup code + loopback unlock; recovery CLI `python -m app.recover_signin`; built-in scheduler replaces external cron + token. Pre-build: PR #75 / [`docs/security/phase6-signin-only-prebuild-review.md`](security/phase6-signin-only-prebuild-review.md). Build: PR #76 (`77649b3`); slices 6a–6d Done; post-build security Pass; Studio design check Pass. |
| 2026-12-31 | Paste-safe typography for rendered signatures: text/contact/legal (and classic name/lines) carry font/size/color/weight/line-height on inline `<span>`/`<a>` as well as `<td>`, so Outlook on the web paste keeps styles. Custom `#RRGGBB` text colours accepted. Console fixes: Employees Why? drawer content/actions, Signatures tab contrast, Assets logo checkboxes, New Signature classic flash, More › Classic, visual classic preview, sample person Product Lead. Pin `signops-designer` @ 13c4af1 (designer #13: zoom hit-testing, editable name, Published state, custom colour, social Added markers, row backgrounds). |
| 2026-12-31 | Brand social icons bake a white rounded tile into the PNG so X/website/GitHub stay visible in Outlook on the web dark mode (which ignores CSS icon swaps). Mono sets keep the light/dark swap. Pin `signops-designer` @ a4df57a (designer #11). |
| 2026-12-31 | Overview Activity timestamps show viewer-local time with short time-zone label (aligned with audit `fmtAudit`). |
| 2027-01-01 | Console UI polish before v0.5.0: Overview dark live preview remap and clip, tenant name contrast, exclusive sidebar highlight, sentence-case signature actions, Employees row menu, Directory sync in the console shell (`/#sync`; `/directory` redirects; `/#serverRuleGoogle` opens the Google notice tab), Connect card alignment, Basecoat `--muted` remapped to the faint text token. |
| 2027-01-01 | Directory Connect wiring: Overview / Setup **Connect directory** opens `/#connect` in the v6 console shell (chooser → one flow; fail-closed banner). Real `/api/connect/*` Prepare → save → validate (M365 certificate script, Google keyless). Ephemeral/serverless hosts fail closed; setup wizard sessions persist; wizard connect mutators require same-origin. |
| 2026-12-31 | Collapse empty image columns when rendering signatures (#56): designer omits empty photo/logo columns and gaps; Python merge expands the surviving column to full width; pin `signops-designer` @ 621fcb6. |
| 2026-12-30 | **v0.4.1 item:** email dark-mode colors for visual signatures — mid-contrast light inline baseline, `color-scheme` meta + `@media (prefers-color-scheme: dark)` / Outlook.com `[data-ogsc]` allowlisted CSS through the sanitizer, designer dark text/link/icon overrides with brand-derived defaults, dual social icon variants when `PUBLIC_BASE_URL` is https. Per-client support table in the README (Apple Mail / Outlook Mac+iOS adapt; Gmail often strips style and may invert; classic Outlook Windows stays light). |
| 2026-12-31 | UI v6 post-build security review: Pass (no High). Stack tip through gallery/history pin. Not merged. |
| 2026-12-31 | UI v6 designer gallery/history pin: `signops-designer` @ 2e7b6b6 (gallery modal + version history drawer). Stack in progress — not merged. |
| 2026-12-31 | UI v6 designer deliverability pin: `signops-designer` @ 49282c1 (collapsible deliverability rail + dark-logo badge). Stack in progress — not merged. |
| 2026-12-31 | UI v6 designer blocks pin: `signops-designer` @ 01796c7 (Blocks/Fields, floating toolbar, thin drop line). Stack in progress — not merged. |
| 2026-12-31 | UI v6 designer shell pin: `signops-designer` @ 4f6f54d (proto-01 shell, 125% zoom, preview bar, logo presets). Stack in progress — not merged. |
| 2026-12-30 | Auth fixes after the setup wizard and UI redesign (PR #46): Sign out is the single control for server sessions and redirects to sign-in only after the server confirms logout; the lock toggle remains for the in-memory admin token. `/directory` accepts the first-admin email/password session as well as IT sign-in and the admin token. One session per browser: a new sign-in or sign-out ends the other kind. Local sessions gain the cross-site check and `no-store`. Missing, expired and signed-out sessions are rejected. |
| 2026-12-31 | UI v6 Overview dashboard matches approved Screen 1 layout (live signature, coverage gaps with `aria-expanded`, single-provider copy). Stack in progress — not merged. |
| 2026-12-31 | UI v6 phase started: shared Logo A green tokens + Inter/JetBrains Mono in `signops-designer` (source of truth); SignOps Basecoat shell + `console-nav`; pre-build review in `docs/security/ui-v6-prebuild-review.md`. Stack in progress — not merged. |
| 2026-12-29 | Admin UI redesign stack (PRs #33–#45, in review): `signops-designer` tokens and a pinned designer build replace EmailBuilder.js, removing `insane`. See `docs/plans/ui-redesign.md`. |
| 2026-12-29 | Dependency security bumps for v0.5: `pyasn1` 0.6.5, `dnspython` 2.9.2, `opentelemetry-api` 1.45.2, builder `zod` 4.6.6. Visual designer client-side validation keeps Zod 3-style omitted-`props` defaults and short alert strings. `insane` 2.6.2 (via unused `@usewaypoint/block-text`) has no patched release. |
| 2026-12-29 | Easy-setup Phase 0 security review (`docs/plans/easy-setup-security-review.md`) and Phase 1 plain-English docs: Getting started, per-target guides, Docker Compose kept as an Advanced option, Advanced setup, troubleshooting rewrite. No product change. |
| 2026-12-29 | **v0.4.1 item:** advisory Deliverability Check warning when an uploaded PNG logo is dark on a transparent background (may disappear in client dark mode). Local files only; remote URLs are not fetched; never blocks save. |
| 2026-12-29 | Easy-setup plan added (`docs/plans/easy-setup.md`): recommended Deploy to Azure path, in-app first-run wizard, plain-English quick start, threat model, and phased delivery. Planning only; no product change. |
| 2026-12-29 | Easy-setup plan revised: Azure stays first for Microsoft 365 shops, with equal AWS, Google Cloud, and VPS options; Easy setup and Advanced setup on each deploy path and in the shared in-app wizard; honest Easy step counts; decisions 1, 2, and 7 resolved. Planning only; no product change. |
| 2026-12-28 | Docs aligned with **v0.4.0** capabilities; Docker Compose defaults to GHCR `ghcr.io/darrenbell09/signops:latest` (PR #22, `3175d5f`). |
| 2026-12-27 | **v0.4.0** released (`fff4f85`): Phase 5 Visual Signature Designer + advisory Deliverability Check (PR #21) — additive `editor_mode` / `visual_json` / `html_body` / `compact_html` / `visual_snapshot_json`, fail-closed validation (no `block-html`), merge-token escape, unified render, `static/builder/` MIT bundle + `builder-bundle.yml`, security tests S1–S12. Classic path unchanged. |
| 2026-12-27 | Phase 5 scoped: Visual Signature Designer (EmailBuilder.js / `@usewaypoint/email-builder`, MIT) — self-hosted static bundle via FastAPI, Node build-time only, constrained block palette, merge chips, JSON + Outlook-safe HTML storage, live employee preview; Raw HTML tab kept. |
| 2026-12-27 | Multi-brand kits per tenant (Tier 1 #2) **Done (PR #19, `8669855`)**: `brand_kits` table, employee/template assignment, exact sender-domain matching, fail-closed same-org checks, admin CRUD + console UI. Zero-kit orgs stay byte-identical to organization brand. Gmail push needs re-push after brand changes; Outlook add-in cache TTL applies. |
| 2026-12-27 | Internal vs. external signature rules (Outlook add-in) **Done (PR #18, `3c7326f`)**: org `internal_domains` + `internal_signature_mode`, optional signature payload fields, fail-closed client evaluation on compose / From / recipients-changed, manifest `1.0.3.0` (`OnMessageRecipientsChanged`, `DefaultMinVersion` 1.5 kept). Gmail unchanged (per-mailbox). Exchange pairing still open. |
| 2026-12-26 | **v0.3.0** released on `main` (`3d06365`): slice 3b Google Workspace server-side legal-notice enforcement (PR #14, `ab56291`) and opt-in compact reply/forward signatures (PR #15, `3d06365`; live-verified in Outlook on the web). Native Windows (PowerShell 5.1 / 7.5.4, 205 pytest) and native macOS (`setup.sh`, 134 pytest) checks passed; Mac / new Outlook / iOS still unverified. Decision (2026-12-25): scheduled campaign banners/CTAs stay on the paid commercial side. |
| 2026-12-25 | **v0.2.0** (Docker/Docker Compose + GHCR publish, PR #10, `d768f26`; Outlook for Android, PR #12, `a997565`; shared/delegated mailbox `From:` switching, PR #11, `eda754f`) and **v0.2.1** (delegated user mailboxes + `scripts/sync-m365-delegates.ps1`, PR #13, `42f9123`) released. |
| 2026-12-24 | **Public launch v0.1.0** on `darrenbell09/signops` (Apache 2.0 + CLA). CLA Assistant active; branch protection and security scanning enabled; onboarding/architecture/troubleshooting docs; Logo A + UI overhaul; centralized Rollout tab; README screenshots; setup wizard (`scripts/setup.py`, `setup.sh`, `setup.ps1`). Live M365 product validation completed earlier the same day (Entra SSO, optional Postgres via `DATABASE_URL`, fail-closed admin auth, Outlook on the web + classic Outlook silent NAA, hidden `SIGNOPS-LEGAL` marker, clickable 180×60 logo, Exchange Online enforcement). Trademark registration declined. Customer-facing copy keeps **licensed users** (never seats); product framing is organizations of any size (not a ~300-user minimum). |
| 2026-11-02 | Merge gate: temporary local-only gate (Actions billing thrift until 2026-11-01) superseded; **reviewer approval plus green GitHub CI** (`tests.yml`; `addin-bundle.yml` when `addin/` changes) is the required gate again. Workflow re-run 40876409778 on main @ `0ffb7b79` passed Python 3.11–3.13 after minutes reset. Local full suite remains optional. |
| 2026-10-29 | Open-source checklist sync: CLA text marked Done (merged, merge commit 0ffb7b79, 2026-10-28); Gmail push live test marked Done (proven 2026-10-27 with one user in a test Google Workspace, key_file mode); admin SSO confirmed complete (slice 2e merged 2026-10-22 as merged, OIDC for Entra + Google, free in open core, documented in self-hosted-setup.md section 6). |
| 2026-10-28 | Open-source prep: git history scan (gitleaks, clean) and open-core boundary doc (commercial/plugin architecture); no code changes |
| 2026-10-28 | CLA text drafted: full Individual and Entity Contributor License Agreement legal text added to docs/CLA.md (inbound license grant with right to relicense for open-core dual licensing, patent grant, representations, Louisiana governing law, Project Steward is Darren Bell and successors/assigns); root CLA.md and CONTRIBUTING.md updated to present tense; checklist updated |
| 2026-10-20 | Plan drafted from competitive + IT/legal/SharePoint/vendor-agnostic requirements |
| 2026-10-20 | Phase 1 MVP merged to main (SignOps MVP #1) |
| 2026-10-20 | Phase 1b implemented on `cursor/signops-rollout-hardening-a5a6` |
| 2026-10-20 | This plan file committed to the repo |
| 2026-10-20 | The GitHub repo became the primary repo; Origin kept as second remote |
| 2026-10-20 | Plan merged to main (GitHub #1) |
| 2026-10-20 | Phase 1b recovered from the cloud session via git bundle and pushed to GitHub; PR opened |
| 2026-10-20 | Decision: Phase 2 targets both Microsoft 365 and Google Workspace |
| 2026-10-20 | Decision: no SharePoint Graph in Phase 2; URL registration is enough |
| 2026-10-20 | Phase 1b merged to main (GitHub #2, squash `5301736`) |
| 2026-10-21 | Phase 2 least-privilege permission map added (`docs/phase2-permissions.md`) and Phase 2 approach recorded |
| 2026-10-21 | Decision: hosting is both eventually, starting self-hosted by each customer's IT; hosted multi-tenant later |
| 2026-10-21 | Phase 2 UNVERIFIED items checked (`docs/phase2-verification.md`); Phase 2a read-only directory sync (M365 + Google) opened as a PR; self-hosted setup guide added |
| 2026-10-21 | PR #4 review fixes: mass-deactivation guard with explicit override, app-wide admin token + Host allowlist, CSV import can't override synced rows, bounded paging |
| 2026-10-21 | Phase 2a merged to main (GitHub #4, squash `b80e366`) after code review; 2a hardening follow-up PR opened (fail-closed token, API docs off, deadline-bounded retries) |
| 2026-10-21 | 2a hardening merged to main (GitHub #5, squash `f165141`); slice 2b Gmail signature push opened as a PR (preview + confirm, DWD `gmail.settings.basic` only); slices renumbered (Gmail push 2b, Group/OU rules 2c) |
| 2026-10-21 | PR #6 review fixes: per-mailbox commit of results and audit plus crash-safe run end, atomic single-use preview claim, `sendAs.patch` with the signature only; stricter CSS filter, http links blocked by default |
| 2026-10-21 | Phase 2b Gmail signature push merged to main (GitHub #6, squash `6747806`) after code review; follow-up PR opened so in-flight writes drained after a crash keep their real outcome in run counts |
| 2026-10-21 | Slice 2f opened (docs + Cloud Shell setup script): keyless Google setup via IAM `signJwt`, after the test tenant hit the default block on service account keys; code support planned as 2g |
| 2026-10-21 | Slice 2g opened merged : keyless Google credentials in code (`GOOGLE_AUTH_MODE=keyless`, runtime identity + IAM Credentials `generateAccessToken` / `signJwt`, validated WIF file, key file kept as fallback) |
| 2026-10-21 | PR #7 merged to main (squash `2c1b905`). PR review fixes: IAM API enabled for every runtime principal and gcloud prompts disabled; Admin SDK list failures stop the script before any write (`inherit_errexit`, explicit checks, JSON via files); exact `gmail.settings.basic` capabilities and the domain-wide impersonation risk with mitigations documented; script prints the Workspace customer ID; script tests |
| 2026-10-21 | Dependency pins merged (merged, squash `1880d4c`): fastapi 0.159.1 with starlette 1.9.0, python-multipart 0.0.32, pytest 9.1.1 / pytest-asyncio 1.4.0; pip-audit clean |
| 2026-10-21 | 2g follow-ups merged (merged, `81700dc`). Slice 2c design approved by Darren after code review (drift waits for IT review, override = one-user plan, M365 attribute rules deferred, audit tab, client-side drafts); 2c backend opened as a PR on `feature/assignment-rules` |
| 2026-10-21 | Slice 2g merged to main (merged, squash `713faf2`) after code review and hardening (safe WIF file open, token-file allowlist, strict keys/audience/impersonation target, JWT skew, Gmail `sub` check); live keyless tenant test still pending |
| 2026-10-21 | 2g follow-ups opened (`fix/keyless-followups`): token-file open race closed, `gcp-` IDs refused, lifespan startup, full pins, dev requirements split out, universal hashed locks, `httpx2` 2.15.1 test client |
| 2026-10-21 | Slice 2c complete on main: backend (merged, squash `dd2a92d`), follow-ups (`9162f67`), console UI (`31af224`), review nits (`8913df4`); follow-ups opened (legal XSS and CSP), (template legal notice org check) and (console refresh nits) |
| 2026-10-21 | 2c follow-ups merged: legal XSS and CSP (`fe18096`), console refresh nits (`6bdff34`), template legal notice org check (`79156af`) |
| 2026-10-21 | Hardening follow-ups merged: headers on 500s, https links at save, sink check, test isolation (`a099188`); null-safe updates and tighter save-time link rule (`d9ece02`); one link rule for save and render, `Cf` characters and port 0 refused (`9c63be9`) |
| 2026-10-22 | Asset follow-ups merged: org logo must be the org's own asset, org-scoped `/assets` (`6b32e07`); images only, typed by bytes, safe `/assets` serving, https-only URL logos, 2 MB upload cap (`872f4f2`) |
| 2026-10-22 | Live keyless Google test passed via GitHub Actions + Workload Identity Federation, no billing account needed (`ac3f6a2`; run 39807055931: created=4, groups=5). `signops-sync` JSON key deleted; WIF trust kept as the reusable live-test path |
| 2026-10-22 | Live 2c rules check passed (run 39815753150, from `feature/keyless-wif-test` at `4985140`, ): 4 people evaluated, 4 assigned by rule, zero drift after the resync, drift audit matched for that run; promoted to main |
| 2026-10-22 | Multi-worker lock and scheduled directory sync opened as a PR on `feature/scheduled-sync` (design: `docs/phase2-scheduled-sync.md`): SQLite lease lock with TTL, heartbeat and fencing; scheduler off by default, no new permissions. Review follow-ups: the fence renews the lease by token inside the sync's own transaction (a long write phase no longer fails itself; a takeover still does), and Gmail push stops cleanly, audited, if it loses its lease. Merged to main (merged, squash `c2f7297`) |
| 2026-10-22 | Slice 2e IT sign-in merged to main (merged, squash `8691c88`), from `feature/it-signin`: OIDC with Entra ID and Google (PKCE, pinned endpoints, RS256 verified locally), server-side sessions with idle/absolute timeouts and CSRF, admin/viewer roles, identity pinning, named audit actors; admin token refused with sign-in on unless `SSO_ALLOW_ADMIN_TOKEN=true`; off by default; SAML deferred. Review follow-ups: Entra scopes cut to `openid profile` (no `User.Read`), Entra guest (`acct`) check, strict `email_verified`, SameSite=Strict session cookie plus Sec-Fetch-Site refusal, per-IP login rate limit, revocation documented (`DELETE /api/admins/{email}`). After merged: the schedule accepts sign-in as its guard, and `admin_guard` reports the real mode |
| 2026-10-22 | Hardening follow-ups from review nits (`fix/hardening-followups-2`): the Gmail push's pre-write lease check sets its own busy timeout, and a database still locked after it stops the run as `lease_lost` with no write (it used to be recorded as `unexpected_error`); the sign-in rate limit counts IPv6 clients per /64, so rotating addresses can't evict real users' pending logins; the setup guide says never `forwarded-allow-ips=*` and that uvicorn trusts a proxy on `127.0.0.1` by default |
| 2026-10-22 | Slice 2d Outlook add-in opened as a PR on `feature/outlook-addin` (design: `docs/phase2d-outlook-addin.md`): event-based `OnNewMessageCompose` add-in, XML manifest with `ReadWriteItem` only, NAA token for SignOps' own `access_as_user` scope (no Graph permission, no secret), token verified locally, own signature only, From-address check, 30,000-character Outlook limit, off by default. Generated manifest passes `office-addin-manifest validate`; client behaviour still needs a real-tenant pilot |
| 2026-10-22 | 2d review follow-ups : the email fallback never matches a row synced from Microsoft 365 with an object ID, so a token with a different `oid` and the same UPN gets nothing (logged as `linked_to_other_identity`); the From check fails closed with no fallback to the mailbox owner's address; ProviderName cut before escaping; MSAL MIT notices next to the bundle; CI workflow `addin-bundle.yml` rebuilds the bundle from the lockfile and fails on any difference (pinned action SHAs, read-only token, no secrets) |
| 2026-10-22 | Hardening follow-ups merged to main (merged, squash `5487a24`) |
| 2026-10-22 | Slice 2d Outlook add-in merged to main (merged, squash `0c05ecb`), off by default |
| 2026-10-22 | Microsoft 365 test tenant created on a Business Standard trial with a licensed pilot mailbox; cancel by 2026-11-21 (reminder 2026-11-14). Add-in app registration: single-tenant, own scope only, no Graph permission, no secret, admin consented |
| 2026-10-22 | Live add-in test blocked on public HTTPS hosting: Cloudflare quick tunnel unavailable from the host (port 7844 blocked), `signops-test` GCP project has no billing for Cloud Run; Vercel next, pending Darren's go |
| 2026-10-22 | Hosting research for hosted SignOps: DigitalOcean App Platform + Managed PostgreSQL early (~$20/month for 1 customer, ~$61 for 5), Fly.io + Managed Postgres at 20+ customers (~$372 at 20); not decided |
| 2026-10-22 | Review follow-ups 3 opened (`fix/review-followups-3`): seven review follow-ups from the / reviews, 1,135 tests on Python 3.13, ; in review |
| 2026-10-22 | Review follow-ups 3 merged to main (merged, squash `5017361`). Review follow-ups 4 opened on `fix/review-followups-4`: Review non-blocking follow-ups follow-ups (IPv6 /48 login bucket, least-recently-used eviction of tracked buckets, pending-login eviction partitioned by client, lease `acquire` maps only busy errors, mutation-tested test gaps, add-in node tests in CI); in review |
| 2026-10-22 | Review follow-ups 4 merged to main (merged, squash `bcbe09f`). Review follow-ups 5 opened on `fix/review-followups-5`: Review non-blocking follow-ups follow-ups (keyed HMAC `client_bucket` from a per-install key, O(1) front-popping eviction of tracked buckets, BEGIN IMMEDIATE around the pending-cap check, clearer neighbour-eviction docs); in review |
| 2026-10-22 | Review follow-ups 5 merged to main (merged, squash `5af3af8`). Review follow-ups 6 opened on `fix/review-followups-6`: review notes follow-ups (install key hardening, stale-sweep test, key-handling docs); in review |
| 2026-10-22 | Live Outlook add-in test passed in Outlook on the web (M365 Business Standard test tenant, temporary Azure Container Apps test deployment, torn down): NAA silent token, API 200, signature with logo and link inserted. Root cause of the first, empty run: no `Office.onReady()` call, so office.js skipped nested app auth setup. Fix opened as merged (top-level `Office.onReady()`, rebuilt bundle, regression test and bundle smoke test in CI, manifest 1.0.1.0 with Mailbox 1.5 kept for mobile); in review |
| 2026-10-22 | Review follow-ups 6 merged to main (merged, squash `440f84a`). Decision (Darren): shared and delegated mailboxes are deferred to Phase 2; the add-in keeps failing closed for a From that isn't the signed-in user. merged: the Mailbox 1.10 requirement was reverted, so the manifest stays at Mailbox 1.5 and Outlook mobile keeps working; manifest version 1.0.1.0 ships the `Office.onReady()` fix as an updated manifest; main merged in; in review. Review follow-ups 7 added to the backlog (Review non-blocking follow-ups notes) |
| 2026-10-22 | Add-in web fix merged to main (merged, squash `03733df`). Review follow-ups 7 opened on `fix/review-followups-7`: Review non-blocking follow-ups notes (install key `OSError` → 503, throttled log lines for a broken key, `.gitignore` tidy, doc wording, permission and 503 tests) and notes (drop the cached MSAL client after a failed silent token call; plan doc tidy-ups); in review |
| 2026-10-23 | Review follow-ups 7 merged to main (merged, squash `a13505e`); review follow-ups 8 added to the backlog (review notes notes). Phase 3 design opened on `docs/phase3-design` (`docs/phase3-server-side.md`): recommends slice 3a, a Microsoft 365 legal-notice mail flow rule that SignOps generates as a script and IT runs (pilot group, external only, marker exception, Audit then Enforce, rollback script), with no new SignOps permission; Google footer manual only (no API); relay deferred; in review. code review of fixed: generated scripts carry org text only as base64 (PowerShell also treats U+2018–U+201B as quotes), backup for reference only (no collection import), `-SetAuditSeverity Low`, `-Priority 0`, InvariantCulture `ExpiryDate`, Transport-Rules-only custom role group, marker caveats and a single-token per-org marker; D1–D8 decided at defaults, W1–W5 still Darren's. |
| 2026-10-23 | Phase 3 design merged to main (merged, `738ad6f`). Slice 3a in progress, then opened for review on `feat/phase3a-legal-notice-rule`: `app/server_rule.py` generates the seven rule scripts (org text only as base64, allowlisted parameters only, one rule found by fixed name or Comments tag and changed by Guid, digits-only expiry with `ParseExact`/InvariantCulture, priority chosen after reviewing existing rules and DLP, Low audit severity), per-org marker `SIGNOPSLEGAL` + 16 characters with generate and rotate (renders replace the legacy `SIGNOPS-LEGAL` once it exists), admin-only console panel with CSRF behind `SERVER_RULE_ENABLED` (off by default), runbook in `docs/self-hosted-setup.md` section 7; no new SignOps permission; live tenant test not run |
| 2026-10-23 | Open decision added for Darren: open source at public launch (leaning open core under FSL, source-available, with a CLA and a SignOps trademark; not decided) |
| 2026-10-23 | Slice 3a merged to main (merged, squash `8e0b76f`). Review follow-ups 9 opened for review on `fix/review-followups-9` (review notes notes: ASCII-only expiry and priority digits, GUID guard before every rule change, six mutant-killing tests, UTC expiry, legacy marker exception, font-stack allowlist, StrictBool rotate, loud pwsh skip and a pwsh CI job, runbook section 7 additions); follow-ups 8 stays in the backlog |
| 2026-10-24 | Review follow-ups 9 updated for review notes review: ReDoS blocker fixed in the font-stack check (split on commas, fullmatch each family, 200-character limit first), safe fallback for stored font stacks, regex sweep (`render.py` tag strip, `static/audit.js`), clear_expiry StrictBool and 200/201 boundary tests, wider pwsh paths filter, `.deb` fallback dropped, new full-suite CI workflow; 1,370 tests on 3.11 to 3.13; mutation 56 of 56 killed |
| 2026-10-24 | Review follow-ups 9 merged to main (merged, squash `92bca86`). Review follow-ups 10 opened on `fix/review-followups-10`, covering review notes approval notes and the follow-ups 8 backlog (pytest-timeout with a 60 s per-test limit; more refused font names; `audit.js` and server-rule form tests in node; install-key log wording, held-back counts flushed by timer, reset and shutdown, NUL key path as a clean 503; add-in token timeout that drops a hung client). Behaviour note: since the plain-text tag strip in `render.py` is `<[^<>]+>`, so unsanitized input with a `<` inside a tag strips differently (`Terms <a<b> apply` used to give `Terms apply`; now it gives `Terms <a apply`, only `<b>` going), pinned by a test. Legal notice text is stored as entered, so this reaches the plain-text fallback. The `<[^<>]*>` mutant of that pattern was reported as equivalent, but it isn't on raw input: it would turn a literal `<>` into a space, so the same test keeps `a <> b` and kills it. Opened as merged, approved in code review at `3b42a37`. Also in : CI minute cuts while Actions is blocked by a billing limit on the account. The CI workflows run on pull requests and on pushes to main only, so a PR branch push no longer runs twice. A newer push to the same PR cancels the run in progress; a main run already in progress is never cancelled (a queued one can be superseded). Path filters: `tests.yml` skips only `docs/**` and `README.md`; the add-in workflow runs only for `addin/**` or itself. Every job has a time limit of 15 minutes or less, and `tests/test_ci_config.py` checks all of this. review notes nit: the group control-character test also refuses `a\x1fb` and `a\x7fb`, which kills the `< 31` mutant. Temporary merge gate (Darren, until the Actions minutes reset on 2026-11-01), see Open decisions; CI is the gate again from 2026-11-01. |
| 2026-10-24 | updated after review's approval at `3b42a37`: `server-rule-pwsh.yml` folded into `tests.yml` and deleted. `tests.yml` now checks that PowerShell 7 is present (the step fails if it isn't), runs the suite with `SIGNOPS_REQUIRE_PWSH=1`, and deletes `docs/` and `README.md` from the checkout before the suite. Correction: the earlier entry said the pwsh workflow ran only for the server-rule code and what `test_server_rule.py` imports; that filter only listed direct imports, so it missed modules reached indirectly (for example `app/signature_html.py`, which `app/server_rule.py` imports), and it is gone with the workflow. Also found and fixed: `SIGNOPS_REQUIRE_PWSH=1` never took effect, because `tests/conftest.py` deletes every `SIGNOPS_*` variable before `test_server_rule.py` read it; conftest now checks it before isolation, and a test runs pytest with pwsh off PATH to prove the run fails. The docs guard is now the run itself: the earlier static scan of tests for `docs`/`README` strings missed paths built other ways (`Path(__file__).parent / '../docs'`, a glob), so it was replaced; a test that needs those files now fails in CI. Limit: a test that reads them only if they exist would still pass. |
| 2026-10-24 | Open-core decision recorded (Darren): open core with closed commercial features in a separate private repo or package; the earlier FSL open-core leaning is marked superseded. Remaining open-source questions listed (license, CLA, trademark, timing, admin SSO). New Open-source release checklist, including the Phase 3a part 2 live results (Audit mode, rule restored) |
| 2026-10-27 | Decisions (Darren): Apache 2.0 license for the open core (not FSL); admin SSO stays free; go public when the open-source release checklist is done, not gated on any other project shipping (earlier leaning superseded). CLA and trademark still open. review notes nits applied: FSL called source-available in history, Phase 3a part 2 results marked done, 12,177-byte line notes acceptance only, licensed-users line made a sweep task, Outlook desktop dated |
| 2026-10-27 | Decision (Darren): CLA requirement confirmed. SignOps will require a Contributor License Agreement for all contributions. Assignee is Darren Bell for now, with successors and assigns provision for a future LLC. Open-source release checklist updated to include CLA document text (individual and entity forms), CLA bot enforcement (e.g., CLA Assistant) for automated PR verification, and CONTRIBUTING.md section pointing contributors to the CLA requirement. Trademark decision remains open. |
| 2026-10-27 | Decisions (Darren): Public home will be the original personal GitHub repo (superseded 2026-12-24: `darrenbell09/signops`) (no GitHub org or transfer yet). Flip the repository from private to public only after full testing is complete (align with checklist completion / live proof done), distinct from the earlier product go-public timing. Support channel will be GitHub only (Issues / Discussions as appropriate); no Discord at launch. SECURITY.md and support docs should point to GitHub private vulnerability reporting and GitHub as the contact surface. Trademark decision remains open. |
| 2026-10-28 | Open-source prep: git history scan (gitleaks, clean) and open-core boundary doc (commercial/plugin architecture); no code changes |
| 2026-10-28 | Logo preview bug fixed (). Root cause: PUBLIC_BASE_URL host mismatch breaks CSP `img-src 'self'` in sandboxed preview iframes. Fix: signature API `/api/employees/{id}/signature` returns both `html` (absolute URLs for Copy HTML) and `preview_html` (rewritten, scoped to PUBLIC_BASE_URL only). Template preview rewrites `html` on the server. Gmail push, Outlook render, and export keep absolute https URLs. Regression tests: `tests/test_logo_preview_sandbox.py` (8 tests: Gmail/Outlook/export/signature API absolute URLs, preview_html relative, CDN URLs with `/assets/<n>/` preserved) plus static guard for `state.lastHtml`/`#htmlSource`. Licensed-users terminology sweep verified (already consistent). Merge gate: 1,405 tests pass on Python 3.11, 3.12, 3.13 with SIGNOPS_REQUIRE_PWSH=1. |
