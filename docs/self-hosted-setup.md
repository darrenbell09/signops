# SignOps self-hosted setup: directory sync, Gmail push, IT sign-in, and server-side legal notice

**Start here if SignOps is not running yet:** [Getting started](getting-started.md). Docker Compose is an Advanced option. The Easy path uses the in-app wizard script. The steps below are the Advanced click path.

This guide is for the customer's IT team. Use it after the console opens.

In plain language:

1. SignOps reads names and job details from Microsoft 365 or Google Workspace. It does not write to the directory.
2. You create the Microsoft or Google connection in **your** tenant. SignOps vendors never hold those credentials.
3. A Microsoft 365 admin must approve two read-only permissions. SignOps never asks for mail read or send rights.
4. Do not use a device code. Sign in with a normal browser window.

The rest of this page is the detailed click path.

**Current release:** public **v0.4.0** (Visual Signature Designer + advisory Deliverability Check,
multi-brand kits, Outlook internal vs. external rules). Those console features need no extra
env vars; see [setup.md](setup.md) and [architecture.md](architecture.md). Docker installs pull
`ghcr.io/darrenbell09/signops:latest` by default (`docker compose pull && docker compose up -d`
to upgrade; pin a tag such as `:0.4.0` if you prefer).

Phase 2a is **read-only**. It reads licensed users (name, title, department, office, phones,
email, company) plus group/OU membership so IT can assign locked templates later. It does not
write to the directory or read mail.

Phase 2b adds **Gmail signature push** (section 3). It needs its own, separate grant: domain-wide
delegation for exactly one scope, `gmail.settings.basic`. It never reads or sends mail. The
Outlook add-in (Phase 2d, off by default) has its own setup: see
[`phase2d-outlook-addin.md`](phase2d-outlook-addin.md), section 8. Shared mailboxes and
delegated user mailboxes (`Send As` / `Send on Behalf`) are covered there in section 3.6; an
optional Exchange Online sync script is documented below in [section 8](#8-optional-sync-exchange-delegates-into-signops).

Background and sources: [`phase2-permissions.md`](phase2-permissions.md) (permission map) and
[`phase2-verification.md`](phase2-verification.md) (verification of its open items).

---

## 0. Before you start: protect the SignOps host

1. Generate an admin token and put it in the environment:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   # then set SIGNOPS_ADMIN_TOKEN=<that value> in the service environment, not in git
   ```

   What the token does:

   - **Every management API route needs it** (or IT sign-in via `SSO_PROVIDERS`): roster
     (`/api/employees`), bulk export, audit log, CSV import, directory sync, and all
     create/update routes. Without a token and without SSO the console **fails closed**
     (HTTP 503) — including local CSV-only installs. Only the page shells (`/`, and `/directory`, which redirects into the console),
     static files, `/api/health` and the public signature images under `/assets/...`
     (email recipients must be able to load them) stay open.
   - **Directory sync** (`/api/directory/*`) also uses the same guard. Synced data can only
     exist on an install that has a token or IT sign-in.
   - **Images are PNG, JPEG, GIF or WebP only.** An upload is typed by its bytes, not by its
     filename or declared type; the stored file takes that type's extension (SVG and anything
     else is refused). `/assets/...` serves a file only as its stored type, with `nosniff`, an
     inline filename and `Content-Security-Policy: default-src 'none'; sandbox`. Files stored
     before this check that are not one of those images answer 404; startup logs how many.
     Registered image URLs must be `https://` links with one of those four types; a URL logo
     stored before that check is left out of signatures. Uploads are capped at 2 MB (413, enforced
     while the upload streams in). `/assets/...` never follows a symlink, and answers `HEAD`
     with the same headers as `GET`.
   - The console (`/`, including Directory sync at `/#sync`; `/directory` redirects there) asks for the token, keep it only in that browser
     tab's memory, and send it as an `Authorization: Bearer` header. Because it is a header and
     not a cookie, another website cannot make your browser send it (no CSRF).
   - A token shorter than 24 characters **fails closed**: protected routes return 503 until it
     is fixed.
   - **API docs** (`/docs`, `/redoc`, `/openapi.json`) are off by default. Setting
     `ENABLE_API_DOCS=true` serves them only to an authenticated admin (same bearer or IT
     sign-in as other API routes); they are never public.

2. Keep SignOps on `127.0.0.1` (`uvicorn app.main:app --host 127.0.0.1 --port 8742`) or behind a
   TLS reverse proxy restricted to IT. The token is a single shared secret, not per-user sign-in,
   so do not expose SignOps to the internet. For per-person sign-in with your Microsoft or
   Google accounts, roles and named audit entries, turn on IT sign-in (section 6).
   SignOps rejects requests whose `Host` header is not the host of `PUBLIC_BASE_URL`,
   `localhost`, `127.0.0.1` or `::1` (DNS-rebinding protection). Behind a proxy with another
   hostname, add it to `ALLOWED_HOSTS` (comma-separated).
3. Store credential files outside the repo, readable only by the SignOps service account
   (`chmod 600`). Pass **paths** in environment variables, never file contents. SignOps never
   logs or returns secrets, tokens or key material, and the status page shows env var *names*
   only.
4. **Database:** SQLite under `data/` is the zero-config default (`DATABASE_URL=sqlite:///…`).
   For optional PostgreSQL, set `DATABASE_URL` to a `postgres://` or `postgresql://` URL
   (SignOps uses the psycopg3 SQLAlchemy dialect). Keep credentials out of git.

---

## 1. Microsoft 365 (Entra ID)

### 1.1 Register the app

1. Microsoft Entra admin center → **Identity → Applications → App registrations → New registration**.
2. Name: `SignOps Directory Sync (read-only)`. Supported account types: **Accounts in this
   organizational directory only** (single tenant). No redirect URI.
3. Note the **Application (client) ID** and **Directory (tenant) ID**.

### 1.2 Grant exactly two application permissions

API permissions → **Add a permission → Microsoft Graph → Application permissions**:

| Permission | Type | Why SignOps needs it |
|---|---|---|
| `User.Read.All` | Application | Read users with the attributes a signature needs: `displayName`, `givenName`, `surname`, `jobTitle`, `department`, `officeLocation`, `businessPhones`, `mobilePhone`, `mail`, `companyName` (plus `accountEnabled`/`userType` to skip disabled and guest accounts). `User.ReadBasic.All` does not include title, department or phones. |
| `GroupMember.Read.All` | Application | Read group membership (`/groups/{id}/transitiveMembers`) for group → template rules. Reads memberships and basic group properties only, not conversations or files (unlike `Group.Read.All`). |

Then:

- Remove the default delegated `User.Read` permission; SignOps does not sign anyone in.
- Click **Grant admin consent for &lt;your tenant&gt;**. Application permissions always need
  tenant-wide admin consent; for Microsoft Graph application permissions this is a Global
  Administrator or Privileged Role Administrator.
- Confirm both rows show **Granted**.

Do **not** add `Directory.Read.All`, `Directory.ReadWrite.All`, `Group.Read.All`,
`Mail.*`, `MailboxSettings.*`, or `Group-NestingSupport.ReadWrite.All` (one Graph doc page lists
that write permission as "least privileged" for listing groups; ignore it). Hidden-membership
groups need `Member.Read.Hidden`; SignOps does not request it, so expect members of such
groups to be missing from sync.

### 1.3 Credential: use a certificate (recommended)

A certificate is preferred over a client secret: the private key never leaves the SignOps host,
nothing reusable is sent over the wire (SignOps signs a short-lived `private_key_jwt` assertion,
PS256 with an `x5t#S256` thumbprint, valid 5 minutes), and Entra only stores the public half.

```bash
openssl req -x509 -newkey rsa:3072 -sha256 -days 365 -nodes \
  -subj "/CN=SignOps Directory Sync" \
  -keyout signops-m365.key -out signops-m365.crt
cat signops-m365.key signops-m365.crt > signops-m365.pem   # key + cert, for SignOps
chmod 600 signops-m365.pem && rm signops-m365.key
```

- Upload **`signops-m365.crt` only** under **Certificates & secrets → Certificates → Upload certificate**.
- Keep `signops-m365.pem` on the SignOps host. Optionally encrypt the key and set
  `M365_CLIENT_CERT_PASSWORD`.
- Put a calendar reminder before expiry; upload the new cert before removing the old one.

**Client secret (fallback only):** Certificates & secrets → New client secret, shortest expiry
your process allows. Set `M365_CLIENT_SECRET`. If both are set SignOps uses the certificate, and
the status page warns while a secret is in use.

### 1.4 Configure SignOps

```bash
M365_TENANT_ID=<Directory (tenant) ID>
M365_CLIENT_ID=<Application (client) ID>
M365_CLIENT_CERT_PATH=/etc/signops/signops-m365.pem
# M365_CLIENT_CERT_PASSWORD=...   # only if the key is encrypted
# M365_CLIENT_SECRET=...          # fallback; prefer the certificate
```

Then open Directory sync at `/#sync`, unlock with the admin token, and click **Sync now** for Microsoft 365.

What sync does: users without a mailbox (`mail` empty), disabled accounts and guests are
skipped. Paging follows `@odata.nextLink` (only to `graph.microsoft.com`); 429/503/504 responses
are retried honoring `Retry-After`.

---

## 2. Google Workspace

> **Recommended: keyless setup.** Follow [`google-setup.md`](google-setup.md): one Cloud Shell
> script and one Admin console paste, with no service account key. It uses one service account
> (`signops-sync`) for both directory reads and Gmail signatures, and SignOps runs with
> `GOOGLE_AUTH_MODE=keyless` (section 2.5). The steps below remain the reference for key-file
> installs (`GOOGLE_AUTH_MODE=key_file`), a fallback for servers with no runtime identity. New
> Google Cloud organizations block key creation by default; see the key file option in that
> guide for a project-only exception.

### 2.1 Google Cloud project: must be in your own organization

1. Create the project **inside your own Google Cloud organization** (the one linked to your
   Workspace domain), not in a personal account and not in a vendor's organization. This keeps
   SignOps under Google's internal-use exemption: no app verification or security assessment
   for the restricted Gmail scope SignOps will use in a later slice (see
   [`phase2-verification.md`](phase2-verification.md), item 5). If an OAuth consent screen is
   ever configured in this project, set the user type to **Internal**.
2. **APIs & Services → Library → Admin SDK API → Enable.**

### 2.2 Service account and key

1. **IAM & Admin → Service Accounts → Create service account**, e.g. `signops-directory`.
   Grant it **no** Google Cloud IAM roles; they are not needed for Workspace data.
2. **Keys → Add key → Create new key → JSON.** Store it on the SignOps host with `chmod 600`.
   This file is the only copy of the private key. (New organizations block key creation with
   `iam.managed.disableServiceAccountKeyCreation` or `iam.disableServiceAccountKeyCreation`. Make
   an exception for this project only, never the organization, and remove it after creating the
   key: see [`google-setup.md`](google-setup.md#key-file-option-only-if-keyless-is-not-possible).)

### 2.3 Custom admin role with read-only privileges (recommended path)

Admin console → **Account → Admin roles → Create new role**, e.g. `SignOps Directory Reader`.
Under **Admin API privileges** select only:

| Privilege | Why |
|---|---|
| **Users › Read** | List users and their name, title, department, office, phones (`users.list`). Can be limited to specific OUs, which suits a pilot. |
| **Groups › Read** | List groups and members for group → template rules. Do not grant the full **Groups** privilege, which is full control. |
| **Organizational Units › Read** | List OUs for OU → template rules. |

No Create, Update or Delete. Then on the role: **Assign admin → Assign service accounts**, enter
the service account's email, **Add → Assign role**. (A Super Admin performs this step. Google
lets any role except Super Admin be assigned to a service account.)

With this path the service account calls the Directory API **as itself**, so **no domain-wide
delegation is needed for directory sync**.

SignOps requests only these OAuth scopes in its token:

```
https://www.googleapis.com/auth/admin.directory.user.readonly
https://www.googleapis.com/auth/admin.directory.group.readonly
https://www.googleapis.com/auth/admin.directory.group.member.readonly
https://www.googleapis.com/auth/admin.directory.orgunit.readonly
```

### 2.4 Alternative: domain-wide delegation + dedicated admin (only if 2.3 is not possible)

1. Create a dedicated admin user (e.g. `signops-reader@yourdomain`) and assign it **only** the
   `SignOps Directory Reader` role from 2.3. Never a Super Admin.
2. Admin console → **Security → Access and data control → API controls → Manage Domain Wide
   Delegation → Add new**. Client ID: the service account's unique (OAuth 2) client ID.
   Scopes: exactly the four `admin.directory.*.readonly` scopes above, comma-separated.
3. Set `GOOGLE_ADMIN_SUBJECT=signops-reader@yourdomain`. Changes can take up to 24 hours.

Gmail signature push (section 3) needs a DWD entry with `gmail.settings.basic` **only**. If you
use 2.3 for directory reads, that DWD entry never needs any directory scope.

### 2.5 Configure SignOps

Choose the credential mode explicitly with `GOOGLE_AUTH_MODE`. SignOps never switches to
keyless on its own; if the variable is unset and a key file is set, it keeps using the key
file (older installs keep working) and the Directory page recommends keyless.

**Keyless (recommended, set up with [`google-setup.md`](google-setup.md)):**

```bash
GOOGLE_AUTH_MODE=keyless
GOOGLE_SERVICE_ACCOUNT_EMAIL=signops-sync@PROJECT.iam.gserviceaccount.com
GOOGLE_CUSTOMER_ID=C0xxxxxxx            # required with 2.3: your customer ID (see below)
# GOOGLE_APPLICATION_CREDENTIALS=/etc/signops/google-wif.json   # WIF only; unset on Google Cloud
# GOOGLE_ADMIN_SUBJECT=...              # only for the DWD alternative in 2.4
```

The SignOps runtime identity (the service account attached on Google Cloud, or the Workload
Identity Federation principal) needs `roles/iam.serviceAccountTokenCreator` on
`GOOGLE_SERVICE_ACCOUNT_EMAIL` only, and the project needs the IAM and IAM Service Account
Credentials APIs. Directory reads use `generateAccessToken` for the four read-only scopes; with
`GOOGLE_ADMIN_SUBJECT` set, SignOps instead has Google sign a JWT (`signJwt`) with that admin as
`sub`. Key file settings are ignored in this mode (the Directory page warns if one is still
set). See [`google-setup.md`](google-setup.md#step-4-connect-signops) for the rules SignOps
applies to the WIF credential file.

**Environment variables google-auth still reads (leave them unset).** SignOps passes the
runtime credential source to google-auth explicitly and validates the WIF file, but the library
also reads some process environment variables on its own. None are needed for SignOps; leave
them unset in the SignOps service environment unless you know why you need one:

| Variable | What google-auth does with it |
|---|---|
| `GCE_METADATA_HOST`, `GCE_METADATA_IP`, `GCE_METADATA_ROOT` | Sends metadata-server requests (including the runtime token request on Google Cloud) to this host instead of `metadata.google.internal` / `169.254.169.254`. |
| `GCE_METADATA_MTLS_MODE`, `GCE_METADATA_TIMEOUT`, `GCE_METADATA_DETECT_RETRIES`, `NO_GCE_CHECK` | Change how the metadata server is reached or detected. |
| `GOOGLE_API_CERTIFICATE_CONFIG`, `GOOGLE_API_USE_CLIENT_CERTIFICATE` | Load a client certificate configuration for mTLS. |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_REGION`, `AWS_DEFAULT_REGION` | For an AWS WIF file, used **instead of** the instance metadata service, so SignOps' metadata-URL checks no longer apply to where the AWS credentials come from. |
| `GOOGLE_EXTERNAL_ACCOUNT_ALLOW_EXECUTABLES` | Lets an executable-sourced WIF file run its command (SignOps also requires `GOOGLE_WIF_ALLOW_EXECUTABLE=true`). |
| `GOOGLE_CLOUD_QUOTA_PROJECT` | Bills API quota to another project. |

`GOOGLE_APPLICATION_CREDENTIALS` is read by SignOps itself (validated as described above), not
handed to google-auth's discovery.

**Key file (fallback):**

```bash
GOOGLE_AUTH_MODE=key_file
GOOGLE_SERVICE_ACCOUNT_KEY_FILE=/etc/signops/signops-directory.json
GOOGLE_CUSTOMER_ID=C0xxxxxxx
# GOOGLE_ADMIN_SUBJECT=...
```

**Customer ID.** Find it in the Admin console under **Account → Account settings → Customer
ID**. It is `C` followed by letters and digits (for example `C01ab2cd3`). It is an identifier,
not a secret.

- **Service account calling as itself (2.3, recommended):** `GOOGLE_CUSTOMER_ID` is required.
  Google's `my_customer` alias means "the caller's own account" and only resolves for a user.
  A service account is not a user in your account, so Google rejects it (`users.list` returns
  `400 invalid`, `groups.list` returns `404 Domain not found`). SignOps checks this before it
  calls Google: the Directory page lists `GOOGLE_CUSTOMER_ID` as missing and Sync now is refused
  with a setup error.
- **DWD alternative (2.4, `GOOGLE_ADMIN_SUBJECT` set):** `GOOGLE_CUSTOMER_ID` may be left unset
  or set to `my_customer`, because the impersonated admin resolves the alias. A real customer
  ID also works.

If the first directory read still fails with a 400 or 404, the sync error names Google's
reason code (for example `HTTP 400 badRequest`) and points back to `GOOGLE_CUSTOMER_ID`.

In key file mode, SignOps reads the key file only when it needs a token and always uses Google's fixed token
endpoint (it ignores `token_uri` inside the file). Suspended and archived users are skipped.
Paging uses `pageToken`; 429, 5xx and 403 `rateLimitExceeded`/`userRateLimitExceeded` are
retried with exponential backoff.

---

## 3. Gmail signature push (Phase 2b)

SignOps sets each targeted user's signature on their **primary** Gmail address with the Gmail API
method `users.settings.sendAs.patch`, sending only the signature. Only active licensed users that came from the Google
Workspace sync are eligible. CSV-only, Microsoft 365, and deactivated people never are.
Non-primary send-as aliases are not touched.

### 3.1 Why domain-wide delegation is needed

A Gmail signature is a per-user mail setting. To set it for everyone without each person signing
in and consenting, Google requires a service account with **domain-wide delegation (DWD)**. The
service account then acts as each user, one at a time, for the scopes you authorize, and nothing
else. SignOps asks for exactly one scope:

```
https://www.googleapis.com/auth/gmail.settings.basic
```

That scope lets SignOps manage basic mail settings such as signatures. It does **not** allow
reading, sending or deleting mail. SignOps never requests `gmail.settings.sharing` (forwarding
and delegation), `https://mail.google.com/`, `gmail.modify`, `gmail.readonly` or
`gmail.compose`. Google classes both settings scopes as *restricted*. For an internal app in
your own Cloud organization, see item 5 of
[`phase2-verification.md`](phase2-verification.md).

### 3.2 Service account (recommended: a separate one for push)

**Keyless mode trade-off:** SignOps uses the same `GOOGLE_SERVICE_ACCOUNT_EMAIL` (`signops-sync`)
for directory reads and for Gmail push. There is no separate keyless push identity today
(optional `GMAIL_PUSH_SERVICE_ACCOUNT_EMAIL` is not wired in keyless mode). That keeps setup
simple, but it means the one service account's client ID must hold both the read-only Admin SDK
role and the DWD entry for `gmail.settings.basic`. Revoking push DWD and directory reads are
therefore coupled at that client ID; prefer key-file mode with a dedicated
`GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE` when you need those grants fully separated.

In keyless mode, skip the key-file steps below and authorize `signops-sync`'s client ID in 3.3
(the setup script prints it). Each mailbox token comes from a JWT that Google signs with
`signJwt` (`sub` = the user, only `gmail.settings.basic`). `GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE`
is ignored. The steps below are for key file mode.

1. In the same Cloud project as in 2.1, go to **IAM & Admin → Service Accounts → Create
   service account**, e.g. `signops-gmail-push`. Grant it **no** Cloud IAM roles and **no**
   Workspace admin role.
2. Create a **JSON key** and store it on the SignOps host with `chmod 600`.
3. Open the service account's **Details** and copy its **Unique ID**. This is the OAuth 2
   client ID, a long number.

A separate account keeps the two grants apart. A leaked directory key cannot write signatures,
and revoking push does not break directory sync. If you skip this,
SignOps falls back to `GOOGLE_SERVICE_ACCOUNT_KEY_FILE`, and the directory service account's
client ID then needs the DWD entry below. The Gmail push panel shows a warning when the fallback
is in use.

### 3.3 Authorize the client ID for exactly `gmail.settings.basic`

A **Super Admin** does this in the Google Admin console:

1. Go to **Security → Access and data control → API controls → Manage Domain Wide
   Delegation → Add new**.
2. **Client ID:** the Unique ID from 3.2.
3. **OAuth scopes:** exactly `https://www.googleapis.com/auth/gmail.settings.basic`, and nothing
   else.
4. Click **Authorize**. Changes can take up to 24 hours. If multi-party approval is on, a second
   Super Admin must approve.

If this entry is missing or does not include the scope, Google refuses the token. SignOps stops
the preview or push and reports **`dwd_not_authorized`** (HTTP 403 from the SignOps API). Nothing
is written.

### 3.4 Configure SignOps

Keyless mode needs nothing beyond section 2.5. Key file mode:

```bash
GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE=/etc/signops/signops-gmail-push.json
# GMAIL_PUSH_CONCURRENCY=4            # mailboxes in parallel (1-10)
# GMAIL_PUSH_MAX_FAILURE_PCT=10       # stop at max(3, this % of planned updates) failures
# GMAIL_PUSH_TIMEOUT_SECONDS=1800     # overall deadline for one preview or push
# GMAIL_PUSH_PREVIEW_TTL_MINUTES=30   # confirm a preview within this time
# GMAIL_SIGNATURE_MAX_CHARS=10000     # Gmail's limit; can only be lowered
# GMAIL_BLOCK_HTTP_LINKS=true         # reject plain http:// links (false = allow, flag only)
```

Setting a push key also makes `SIGNOPS_ADMIN_TOKEN` mandatory (section 0). All Gmail push
endpoints require the admin token, and they are disabled while no token is set.

### 3.5 How a push works

1. **Target**: all eligible users, one Google group or OU, or one user (Directory page →
   *Gmail signature push*).
2. **Preview**: SignOps renders each signature, sanitizes and validates it, reads the current
   signature with `sendAs.get`, and shows a per-user diff. Each user is marked `update`,
   `unchanged`, `blocked` (failed validation), or `error` (could not be read). **Nothing is
   written.** The diff is shown once and is never stored or logged.
3. **Confirm**: type the exact number of planned updates. A preview is single-use and expires
   (30 minutes by default).
4. **Push**: each planned user is rendered again. If their signature changed since the
   preview, they are skipped (`changed_since_preview`). SignOps then reads the current
   signature again and skips mailboxes that already match. Each remaining mailbox gets one
   `sendAs.patch` call whose body is exactly `{"signature": ...}`. The display name, reply-to
   and every other send-as setting are never sent, so a change a user makes at the same time
   cannot be overwritten. Claiming the preview is a single atomic database update, so a
   preview cannot be pushed twice, not even by a double-click or a second browser tab.
5. **Results**: every user's outcome (`updated`, `unchanged`, `failed` with a code, `skipped`,
   `not_attempted`) is recorded with the run. Each update and each failure is audited as
   `gmail_signature_push`, and the run as `gmail_push`. Only addresses, hashes and codes are
   stored; signature HTML is never stored. Each mailbox result and its audit event are saved
   as soon as that mailbox finishes. If SignOps hits an unexpected error, the run stops and
   ends as `stopped` or `failed`, never stuck at `running`. Every write made before the error
   stays recorded and audited.

Safety limits:
- **Validation**:
  - signatures are allowlist-sanitized: simple tables and text formatting only
  - scripts, styles, embeds, event handlers and unsafe CSS are removed
  - links must be `https`, `mailto` or `tel`. Generated links (org website, LinkedIn, X, CTA)
    must be `https://` with a host name (or empty), at most 500 characters, with no spaces,
    quotes, `<`/`>`, backticks, backslashes, control or invisible format characters (zero-width
    space, bidi overrides, BOM), `user@` part or port 0. One rule applies on save and at render:
    the console and API refuse anything else (422), a CSV import with such a link is refused as a
    whole (400, nothing written), and a value saved before the rule (or before it was tightened)
    is left out of the signature; the server logs their count per field at startup. A plain
    `http` link in legal notice HTML blocks that user by default (`http_link_not_allowed`). Set
    `GMAIL_BLOCK_HTTP_LINKS=false` to allow them; they are then shown as a warning in the preview.
  - inline CSS that could load resources, hide text from the filter (CSS escapes `\`,
    comments), or overlay the message (`position: fixed/absolute/sticky`) is removed, along with
    `image()`, `image-set()`, `cross-fade()`, `behavior` and `-moz-binding`
  - **images must use `https`**: a logo or photo on `http` blocks that user
  - signatures over 10,000 characters are blocked
- **Throttling**: 429, 5xx and 403 `rateLimitExceeded`/`userRateLimitExceeded` are retried with
  backoff, honoring `Retry-After`, within the run deadline. Mailboxes are processed with bounded
  concurrency.
- **Stop rule**: the run stops when failures reach `max(3, GMAIL_PUSH_MAX_FAILURE_PCT% of
  planned updates)`, or immediately on `dwd_not_authorized` or a deadline. Remaining users are
  recorded as `not_attempted`. Up to `GMAIL_PUSH_CONCURRENCY - 1` mailboxes already in flight
  may still finish.
- Signature views and exports never push. `DEPLOY_PROVIDER=gmail` is rejected. Push only
  happens through preview and confirm.

Gmail sanitizes signature HTML when it saves it. SignOps remembers the hash of what Gmail
stored after each push, so the next preview still shows the mailbox as `unchanged`.

### 3.6 How to revoke

- **Stop all pushes immediately:** Admin console → **Security → Access and data control → API
  controls → Manage Domain Wide Delegation**, find the client ID, then **Delete** it (or remove
  the scope). This can take up to 24 hours to apply everywhere.
- **Kill the credential:** Cloud console → **IAM & Admin → Service Accounts →
  signops-gmail-push → Keys**, delete the key (or disable the service account). Then delete
  the key file from the SignOps host and unset `GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE`.
- Signatures that were already pushed stay in place until a user or admin changes them.
  Revoking does not remove them.
- Google recommends reviewing DWD clients regularly and deleting unused ones.

---

## 4. How sync behaves

- **Idempotent.** A second run with no directory changes reports everything as `unchanged`.
- **Removed or disabled users are deactivated, not deleted.** Their audit trail and template
  assignment survive, and they are reactivated if they come back. Inactive people are excluded
  from bulk export.
- **Mass-deactivation guard.** Before writing anything, SignOps counts how many active synced
  people the run would deactivate. If that is more than `max(5, DIRECTORY_SYNC_MAX_DEACTIVATE_PCT`
  (default 10) `% of active synced people)`, or the directory returned no usable users at all,
  the run fails and **nothing is changed**. A partial result (role scoped to one OU, a narrowed
  permission, a paging problem) therefore cannot offboard people. If the removals are real,
  re-run with the explicit override `POST /api/directory/sync/{provider}?allow_deactivations=N`
  (the "Allow deactivations" box on the Directory sync page); N must cover every pending
  deactivation.
- **Bounded runs.** Paging only follows links to the expected API (`https`, exact host, default
  port, `/v1.0/` for Graph), never follows redirects, stops on a repeated paging cursor or after
  1000 pages, and each provider fetch has an overall deadline
  (`DIRECTORY_SYNC_TIMEOUT_SECONDS`, default 900). A failed fetch writes nothing.
- **CSV rows are adopted** by matching email the first time a directory sync finds them. A
  person already owned by one directory is never taken over by the other (counted as a conflict).
- **CSV import never overrides the directory.** Once a person is managed by Microsoft 365 or
  Google sync, a CSV row with the same email is skipped and counted under `conflicts`: it cannot
  change their fields or reactivate a leaver.
- Groups (and Google OUs) are mirrored read-only with their members for upcoming
  group/OU → template rules. Google OUs hold their **direct** members only. The root OU, which
  Google's `orgunits.list` never returns, is mirrored as `/` so users placed there (often the
  first admin) belong to an OU too.
- **Scheduled sync (optional, off by default).** Set `DIRECTORY_SYNC_SCHEDULE_MINUTES` (15 to
  10080) and `DIRECTORY_SYNC_SCHEDULE_PROVIDERS` (e.g. `google`), or call
  `POST /api/directory/sync/{provider}` from cron with the admin token. The in-app schedule
  also needs a guard on the directory data: IT sign-in (section 6) or `SIGNOPS_ADMIN_TOKEN`;
  with sign-in on it doesn't need the break-glass token. Scheduled runs never
  override the mass-deactivation guard and never apply rule drift. A failed scheduled run is
  retried only after a full cadence (up to 7 days at the maximum); run a manual sync to retry
  sooner. Settings are read at startup, so changing any of them needs a restart of every
  worker. See [`phase2-scheduled-sync.md`](phase2-scheduled-sync.md).
- **Several workers are safe.** Sync, rules apply and Gmail push hold a lease in the database,
  so only one runs at a time across workers. A crashed worker's lease frees itself after
  `LOCK_LEASE_TTL_SECONDS` (default 120). Leases use the host's wall clock, so keep it
  NTP-synced: a big clock jump can expire a live lease early or keep a crashed one longer.
- Each run is recorded (counts and an admin-safe error) and audited as `directory_sync`.

### Upgrading to slice 2c (assignment rules): automatic database backup

The first start of a 2c build migrates existing data once: it adds the assignment columns and records how each
person's template was chosen (see `docs/phase2c-design.md` §4). Nobody's signature changes.

- Before that migration, SignOps copies the SQLite database to `<database file>.pre-2c-<UTC timestamp>.bak` in the
  same folder (a consistent snapshot, owner-only permissions `0600`) and logs the path at WARNING level.
  It happens only once: fresh installs and later starts write no backup. If the migration fails, the next
  start backs up again; SignOps keeps only the **newest three** such `.bak` files for that database and
  deletes older ones (files you renamed or copied elsewhere are never touched).
- The backup holds the same personal data as the database. Keep it on the same protected disk, include it in your
  normal backups if you want it, and delete it once you are happy with the upgrade.
- To roll back: stop SignOps, put the previous build back, and copy the `.bak` file over the database file.
- The migration runs in one transaction. If it fails, nothing is changed and the next start tries again.
- Directory syncs never move existing people to a new template under 2c. They record "drift", which IT reviews
  and applies on the **Assignment rules** tab. Only people created by a sync get their rule template straight away.

## 5. Real-tenant results and what is still to confirm

**Confirmed on a Google Workspace test tenant (2026-10-21; details in the PR and
[`phase2-verification.md`](phase2-verification.md) item 3):**
- The custom role (Users/Groups/OU **Read**) assigned directly to the service account, calling
  as itself with only the four read-only scopes, is enough for `users.list`, `groups.list`,
  `members.list` with `includeDerivedMembership`, and `orgunits.list`, as long as
  `GOOGLE_CUSTOMER_ID` is the real customer ID (section 2.5). No 403s were seen; the role was
  already in effect at the first attempt.
- A DWD entry with only `gmail.settings.basic` allows `sendAs.get` and `sendAs.patch` on the
  primary address. Gmail settings work even when the domain has no MX records.
- `sendAs.patch` with only `{"signature": ...}` kept a non-empty `displayName` and
  `replyToAddress` as they were.
- Gmail rewrites signature HTML on save: it drops `role="presentation"`, lowercases hex
  colours, trims trailing `;` and spaces in styles, adds `target="_blank"` to links and turns a
  bare email address into a `mailto:` link. The visible content is unchanged, and a second
  preview shows `unchanged`.

**Still to confirm:** Graph `$top=999` and the `transitiveMembers` response shape (Microsoft
365). That a missing DWD entry fails at the token step with `unauthorized_client`, which SignOps
reports as `dwd_not_authorized`. Whether Gmail's 10,000-character limit applies to the HTML or
to the visible text (SignOps checks the HTML, the stricter reading). How suspended users and
users with Gmail turned off respond (expected: `user_token_rejected` or `gmail_access_denied`).
Run a single-user push first, then a pilot group of 10-20 licensed users.

---

## 6. IT sign-in (Phase 2e, optional)

IT sign-in replaces the shared admin token in the console with each person's own Microsoft or
Google account. It's off until `SSO_PROVIDERS` is set. Design and threat model:
[`phase2-it-signin.md`](phase2-it-signin.md).

What changes once it's on:

- The console shows **Sign in with Microsoft / Google**. Sessions end after
  `SSO_SESSION_IDLE_MINUTES` (default 30) without activity and after `SSO_SESSION_MAX_HOURS`
  (default 8) in any case.
- Only listed people get in: `SSO_ADMIN_EMAILS`, people an admin adds in the console
  (`/api/admins`), or, on Entra, people assigned the `SignOps.Admin` / `SignOps.Viewer` app role.
  Viewers can look at everything but change nothing.
- Every audit entry names the person (`it.admin@example.org`) instead of `it-admin`.
- **The admin token is refused** unless you set `SSO_ALLOW_ADMIN_TOKEN=true`. Set it only if you
  need break-glass access or automation, for example a cron job calling
  `POST /api/directory/sync/{provider}` with the token. Token use is audited as `admin-token`.
  Signed-in admins can run directory sync, rules and Gmail push without the token.
- If the sign-in settings are incomplete or invalid, every protected route answers 503 naming
  the variable to fix (never its value). An allowed admin token still works, so you can get in.

Sign-in uses a **separate** app registration from directory sync and needs **no** Graph
application permission or Google API scope: it only reads who signed in.

### 6.1 `PUBLIC_BASE_URL`

Set it to the exact address IT opens, for example `https://signops.example.org` (scheme and
host, no path). It must be `https://`; `http://localhost:8742` or `http://127.0.0.1:8742` is
accepted for a local trial only. The identity provider sends people back to
`{PUBLIC_BASE_URL}/auth/callback/entra` or `{PUBLIC_BASE_URL}/auth/callback/google`.

### 6.2 Microsoft Entra ID

1. **Entra admin center > App registrations > New registration.** Name: `SignOps sign-in`.
   Supported account types: **this organizational directory only** (single tenant).
   Redirect URI: platform **Web**, `{PUBLIC_BASE_URL}/auth/callback/entra`.
2. **API permissions:** remove the default Microsoft Graph `User.Read`; sign-in never calls
   Graph. Add **Microsoft Graph > Delegated permissions** `openid`, `profile` and `email` only
   (the OpenID Connect scopes), then click **Grant admin consent for &lt;your tenant&gt;** so
   people aren't asked to consent. Add no application permissions. SignOps requests exactly
   `openid profile` from Entra (`profile` carries the sign-in name it uses); `email` is listed
   for completeness and grants nothing beyond the email claim, which SignOps ignores.
   Editing the registration doesn't withdraw a grant already given: if `User.Read` was ever
   consented, revoke it under **Enterprise applications > SignOps sign-in > Permissions** (the
   same step as for the sync app in section 1).
3. **Credential, recommended: a certificate.** Create one the same way as in section 1.3, upload
   the public `.cer` under **Certificates & secrets > Certificates**, and keep the PEM (private
   key + certificate) on the SignOps host, `chmod 600`. A client secret works as a fallback;
   give it the shortest expiry you can manage.
4. **Optional app roles** (recommended): under **App roles**, create `SignOps.Admin` and
   `SignOps.Viewer` (allowed member types: Users/Groups). Then in **Enterprise applications >
   SignOps sign-in > Properties** set **Assignment required** to **Yes**, and under **Users and
   groups** assign the IT people to a role. Assigning a group needs Entra ID P1 or higher;
   assigning individual users doesn't.
5. Configure SignOps:

   ```bash
   SSO_PROVIDERS=entra
   SSO_ENTRA_TENANT_ID=<Directory (tenant) ID>
   SSO_ENTRA_CLIENT_ID=<Application (client) ID>
   SSO_ENTRA_CLIENT_CERT_PATH=/etc/signops/signops-signin.pem
   # SSO_ENTRA_CLIENT_SECRET=...        # fallback; prefer the certificate
   SSO_ADMIN_EMAILS=it.admin@example.org
   ```

SignOps accepts only v2.0 tokens from your tenant, refuses guest accounts (by the `idp` claim,
and by the `acct` claim if you add it as an optional claim), and identifies people
by their sign-in name (`preferred_username`). It never trusts the `email` claim, which a user can
set on some accounts. The first time an email signs in, SignOps pins it to that account; if the
account is later deleted and the email reused, sign-in is refused until an admin resets the pin
(`DELETE /api/admins/{email}/pin`).

### 6.3 Google Workspace

1. **Google Cloud console > APIs & Services > OAuth consent screen:** user type **Internal**
   (only your Workspace users can sign in). Scopes: `openid`, `email`, `profile` only.
2. **Credentials > Create credentials > OAuth client ID:** type **Web application**, authorized
   redirect URI `{PUBLIC_BASE_URL}/auth/callback/google`.
3. Configure SignOps:

   ```bash
   SSO_PROVIDERS=google            # or entra,google
   SSO_GOOGLE_CLIENT_ID=<...>.apps.googleusercontent.com
   SSO_GOOGLE_CLIENT_SECRET=<client secret>
   SSO_GOOGLE_HOSTED_DOMAINS=example.org
   SSO_ADMIN_EMAILS=it.admin@example.org
   ```

SignOps accepts only verified addresses whose Workspace domain (`hd`) is in
`SSO_GOOGLE_HOSTED_DOMAINS`; personal Gmail accounts are refused. Google groups can't grant
console access yet: list admins in `SSO_ADMIN_EMAILS` or add them in the console.

### 6.4 Roles and console users

- `SSO_ADMIN_EMAILS` are always admins and can't be changed or removed from the console.
- An admin adds people with `PUT /api/admins/{email}` (`{"role": "admin"}` or `"viewer"`) and
  removes them with `DELETE /api/admins/{email}`. Removing someone ends their sessions at once.
  Both are audited. SignOps refuses to remove or demote the last admin when no
  `SSO_ADMIN_EMAILS` are set.
- When someone is in more than one place (for example an Entra viewer role and a console admin
  row), the higher role wins.

### 6.5 Turning it off, revoking

- Unset `SSO_PROVIDERS` and restart: the console goes back to the admin token. Existing sessions
  stop working at once.
- To lock one person out **now**:
  1. Stop new sign-ins at the source: remove their `SignOps.Admin` / `SignOps.Viewer` app role
     in Entra, take them out of `SSO_ADMIN_EMAILS` (restart), and/or disable the account at
     the IdP.
  2. End the sessions they already have: `DELETE /api/admins/{email}` (or remove them in the
     console). This works even when they have no console row (app-role users don't): the
     answer is `{"removed": false, "sessions_revoked": N}`. SignOps refuses it for someone still
     in `SSO_ADMIN_EMAILS`, so do step 1 first for them.

  Step 1 alone is not enough. The Entra role is captured in the session at sign-in, and every
  request extends the idle timer, so someone active keeps their session until they next sign
  in, up to `SSO_SESSION_MAX_HOURS` (default 8) after they signed in. Disabling the account at
  the IdP doesn't reach SignOps' sessions either.
- **Rate limit:** each client address can start at most 30 sign-ins per 10 minutes (then 429),
  so one client can't crowd out others' pending sign-ins. IPv6 clients count per /64, because
  one host or site usually has a whole /64 to rotate through, and also share 60 per /56 and 240
  per /48 (common end-site sizes). If more than 500 sign-ins are pending at once, the one
  evicted to make room comes from whichever address (IPv4) or /48 (IPv6) has the most pending,
  so a flood pushes out its own sign-ins, not your users'. Two limits to know about:
  - Someone who shares a user's address can still evict that user's pending sign-in: someone
    behind the same NAT (same public IPv4 address) with about 16 other addresses, or in the
    same IPv6 /48 with about 9 other addresses. The user's sign-in fails when they come back
    from the IdP, and they just sign in again.
  - Under a very wide flood, many ISP customers sharing one /48 can see 429s; they can retry
    after the time in `Retry-After`.

  The pending sign-ins table never holds an address: it stores a pseudonym, an HMAC-SHA256 of
  the address (IPv4) or /48 (IPv6) keyed with a per-install secret, so a copy of the database
  alone can't be matched back to addresses.
- **Per-install key (`data/install.key`):** SignOps generates this 32-byte random file on the
  first sign-in, readable by its owner only (0600). It keys the pseudonyms above and nothing
  else today. It isn't a credential: keep it on the protected disk, never log or share it, and
  leave it out of backups if you like. Every worker on the install must see the same file.
  - **Deleting it is harmless only while SignOps is stopped** (a new one is made on the next
    sign-in; sign-ins in progress just go on). If it's deleted while workers run, each running
    worker keeps its old key and newly started ones make a new file, so workers disagree until
    they all restart. That only weakens the fair eviction of pending sign-ins; nothing leaks.
    To rotate it, stop SignOps, delete the file and start again.
  - **Moving it:** set `SIGNOPS_INSTALL_KEY_FILE` to an **absolute** path (for example
    `/var/lib/signops/install.key`). A relative path is refused at startup, because it would
    depend on each worker's working directory.
  - **Permissions:** on Linux and macOS SignOps creates it as 0600 and logs a warning (path
    only) if an existing file has any group or other permission bit set (read, write or
    execute, for example 0640 or 0604); fix it with `chmod 600`. On
    Windows the file gets the ACL inherited from its folder, so restrict `data\` (or the
    folder you chose) to the service account and administrators.
  - **Copies and backups:** copying all of `data/` copies the database and the key together,
    and the pair maps pseudonyms back to addresses by trial. To share or archive a database
    copy without that, copy `signops.db` alone (or keep the key outside `data/` with
    `SIGNOPS_INSTALL_KEY_FILE`).
  - Upgrading from a version that stored a plain hash needs no migration: those rows expire
    within 10 minutes. A key file that isn't exactly 32 bytes is refused, and so is a key path
    SignOps can't read or create (a directory, a dangling symlink, a permission error): sign-in
    shows "Sign-in unavailable" (503, without the path) and the log names the file. Fix the
    file or its permissions, or stop SignOps and delete it; the next sign-in picks the change
    up. While it stays broken, the same log line is repeated at most once every 5 minutes,
    with "(N more like this since the last report)"; a count still held back when attempts stop
    is logged when its 5 minutes end, on the fix, or at shutdown. A path with a NUL character in
    it is refused at startup, like a relative one.
- **Behind a reverse proxy,** SignOps sees the proxy's address unless uvicorn trusts the proxy,
  and then everyone shares the proxy's limit. Run uvicorn with
  `--proxy-headers --forwarded-allow-ips=<proxy IP>`, listing only your proxy's address(es).
  **Never `*`.** With `*`, uvicorn trusts every hop and takes the leftmost `X-Forwarded-For`
  entry, which the client wrote itself, even behind a proxy that appends the real address.
  Anyone could then pick their own address and slip the limit. uvicorn trusts `127.0.0.1` by
  default (`--proxy-headers` is on and `--forwarded-allow-ips` defaults to `127.0.0.1`, or the
  `FORWARDED_ALLOW_IPS` environment variable). So a proxy on the same host needs no flag, but
  anything else on that host that can reach SignOps' port can also set the client address.
  Local admin sign-in and setup do not use uvicorn's proxy headers. Set
  `SIGNOPS_TRUSTED_PROXIES` to the proxy address (the VM installer sets the Docker bridge gateway).
  When two proxies each append an address, as CloudFront and a load balancer do, set
  `SIGNOPS_TRUSTED_PROXY_HOPS=2`.
  SignOps then reads `X-Forwarded-For` and `X-Forwarded-Proto` only from that proxy, and
  rate-limits the real client address. The Secure cookie flag is set when the browser used
  HTTPS, including when `PUBLIC_BASE_URL` is `https://` and the proxy talks to SignOps over HTTP.
  Leave `SIGNOPS_TRUSTED_PROXIES` empty when nothing proxies SignOps.
- To cut off sign-in completely, delete the app registration (Entra) or OAuth client (Google).


## 7. Server-side legal notice for Microsoft 365 (Phase 3, slice 3a, optional)

The add-in and the Gmail push put the legal notice in the signature, but mail sent from a phone,
a CRM or another app can leave without it. Slice 3a closes that gap for Microsoft 365 with **one
Exchange Online mail flow rule** that appends the active legal notice to outgoing mail.
**SignOps never connects to Exchange and needs no new permission.** It only generates PowerShell
scripts; IT reads them and runs them by hand. Design: [`docs/phase3-server-side.md`](phase3-server-side.md).

Microsoft docs cited below were checked on **2026-10-23**. Anything no fetched page confirms is
marked **UNVERIFIED**; check it in a test tenant before the full-org step.

### 7.1 Turn it on and generate the scripts

1. Set `SERVER_RULE_ENABLED=true` and restart. While it's off, the panel is hidden and its API
   (`/api/server-rule/*`) answers **404** to a signed-in admin. A caller without valid sign-in
   or token gets **401** whether the flag is on or off: the console's sign-in gate runs before
   the flag check, so it doesn't reveal which features are turned on.
2. Open **Deploy & rollout** → **Server-side notice** in the console as an **admin** (`/#serverRule`). Viewers can't see this panel or the scripts.
3. **Generate marker.** This makes the per-org marker (`SIGNOPSLEGAL` plus 16 random characters).
   From now on the signatures SignOps renders carry this marker in a hidden span instead of the
   old shared `SIGNOPS-LEGAL`. Push the signatures again (Gmail push; the add-in picks it up on
   its own) so mail sent with a signature carries the new marker.
4. Check the preview: it's the notice exactly as the rule will append it.
5. Fill in the form and **Generate scripts**:
   - **Group:** start with a pilot group of 10–20 licensed users (its email address or name).
     Use the all-staff group only for the full-org step.
   - **Priority:** 0 means the rule runs first. Before you keep 0, review your existing mail
     flow rules that change the message body (other disclaimers, rules that stop processing) and
     your Purview DLP policies, and pick the place this rule should run. The create script
     refuses a priority higher than the number of existing rules (Microsoft: a new rule's
     priority must be from 0 to N, where N is the number of rules).
   - **Expiry** (optional, **UTC**): a date and time after which the rule stops. Enter it in
     **UTC**, not your local time; the field says so. SignOps checks it against the current UTC
     time, sends it as ASCII digits only (`yyyyMMddHHmm`, exactly 12), and the script builds
     the date with `ParseExact`, the invariant culture and `AssumeUniversal, AdjustToUniversal`,
     so the result is a UTC `DateTime` whatever the time zone and regional date format of the
     computer running it (.NET: `AssumeUniversal` reads a string without a zone as UTC, and
     `AdjustToUniversal` returns it as UTC). UNVERIFIED: how Exchange Online stores and applies
     a UTC `DateTime` passed to `-ExpiryDate` (the cmdlet page only describes the regional short
     date format). Check `Get-TransportRule | Format-List Name,ExpiryDate` after the run and set
     the expiry with an hour or more of margin. **Clear the expiry** removes it (with
     `-ExpiryDate $null`; UNVERIFIED that this clears it, so check `Get-TransportRule`
     afterwards).
   - **Also skip the legacy marker** (on by default): the rule's exception lists both the
     per-org marker and the old shared `SIGNOPS-LEGAL`, so mail whose signature was rendered
     before you generated the per-org marker doesn't get the notice twice. Exchange limits
     `ExceptIfSubjectOrBodyContainsWords` to 128 characters; the two words together are 42
     (`SIGNOPSLEGAL` + 16 characters, a comma, `SIGNOPS-LEGAL`) and SignOps refuses anything
     longer. Once every signature has been pushed again, generate the scripts with the host
     unticked and run `30-update-rule.ps1` to drop it (UNVERIFIED that `Set-TransportRule`
     replaces the whole word list rather than adding to it; check with `Get-TransportRule`).
6. Download the seven scripts. Generating them is audited (category "Server-side notice"),
   without the group or the notice text.
7. **Unblock the downloads (Windows).** Browsers mark downloaded files as coming from the
   internet (Mark of the Web, a `Zone.Identifier` stream). Under the default `RemoteSigned`
   execution policy PowerShell won't run an unsigned script that carries it. Read the scripts
   first, then unblock only those: `Get-Item .\*-rule*.ps1, .\00-backup-rules.ps1 | Unblock-File`.
   Don't lower the execution policy for the machine to get round it.

Each script carries org text (notice, marker, group, comment) only as base64, decoded inside
the script, so no character in the notice can break out of a PowerShell string. The rule is
called **SignOps legal notice** and its Comments field carries a tag (`[signops-rule:org-<id>]`).
Every script finds the rule by that name **or** that tag, refuses to run if more than one rule
matches, and acts on it by its Guid, so a second SignOps rule is never created and renaming the
rule by hand doesn't lose it. Before any `Set`, `Enable`, `Disable` or `Remove`, the script also
checks that the Guid it found is exactly one GUID and stops otherwise: an empty or missing
`-Identity` must never reach a cmdlet.

**The one remaining way to get a duplicate rule:** if someone edits **both** the rule's name
and the `[signops-rule:org-<id>]` tag in its Comments in the Exchange admin center, the scripts
can no longer recognize it, and `10-create-rule-audit.ps1` would create a second rule (and the
other scripts would say the rule doesn't exist). Don't edit the Comments field; if it happened,
remove one of the two rules in the admin center, restore the name, and run `30-update-rule.ps1`.

### 7.2 Who runs them

The person running the scripts needs the Exchange **Transport Rules** role. Microsoft lists
Organization Management for mail flow rules and accepts an equivalent custom role group; the
role is also in Compliance Management and Records Management. All three carry far more than
rule editing, so **create a custom role group that holds only the Transport Rules role** and add
the IT admins who run the scripts. Run them in Exchange Online PowerShell after
`Connect-ExchangeOnline`. Nothing gives SignOps itself any Exchange access.

### 7.3 Run order

| Step | Script | What it does |
|---|---|---|
| 1 | `00-backup-rules.ps1` | Exports your current rule collection to `signops-rules-backup-<time>.xml` in the current folder and lists the rules. **For reference only:** the scripts never import a collection (an import replaces every rule). |
| 2 | `10-create-rule-audit.ps1` | First run: lists the current rules and stops, so you can review them. Second run, with `-IReviewedExistingRules`: creates the rule in **Audit** mode at the chosen priority, with `-StopRuleProcessing $false` and audit severity Low. Refuses if the rule already exists. |
| 3 | (wait and check) | In Audit mode nothing changes on messages; the would-be action goes to the message tracking log. Send test mail from the pilot group (desktop with signature, phone without, a reply to a thread) and check message trace. |
| 4 | `20-enforce-rule.ps1` | Switches the rule to **Enforce**: the notice is added. Changes nothing else (except the expiry, if you chose one). |
| 5 | `30-update-rule.ps1` | After the notice, marker or group changes in SignOps: generate the scripts again and run this. It updates the notice, marker, group, scope and comment, and keeps the rule's mode and priority. It refuses (instead of leaving a stale recipient scope) if the notice now covers internal and external mail but the rule still has a scope; then use 50 and create it again. |
| Full org | `30-update-rule.ps1` | Generate the scripts again with the all-staff group and run 30. |

**Propagation:** Microsoft says a new or changed rule can take 30 minutes or more to apply.
Wait before you judge a test.

Mail that already contains the marker (the signature's hidden span, or a quoted earlier message
that got the notice) is skipped, so threads don't stack notices.

### 7.4 Kill switch and rollback

- **Kill switch:** `40-disable-rule.ps1` turns the rule off and keeps it; `41-enable-rule.ps1`
  turns it on again in the mode it had.
- **Full rollback:** `50-remove-rule.ps1` removes only the SignOps rule. Exchange asks you to
  confirm; the script doesn't skip that.
- Both act only on the rule found by name or tag, by its Guid. They never pipe
  `Get-TransportRule` into a change, so no other rule can be touched.
- Removing the rule doesn't touch the signatures: mail sent with a signature still carries the
  notice from the signature.

### 7.5 Rotating the marker

Anyone who types the marker into a message stops the rule from adding the notice to that
message. The marker is random and per org, which makes that unlikely, not impossible. If it
leaks, **Rotate marker** in the panel, then right away: generate the scripts, run
`30-update-rule.ps1`, and push the signatures again. Until all three are done the signatures and
the rule disagree, and messages can get the notice twice. Older threads that quote the old
marker get the notice once more. Rotations are audited with the last four characters only.

### 7.6 Limits and UNVERIFIED items

- The notice HTML is limited to 5,000 characters (`ApplyHtmlDisclaimerText`), including the
  styling and hidden marker, and SignOps keeps the rule content under 7 KB (Exchange's per-rule
  limit is 8 KB; UNVERIFIED exactly how Exchange measures it). The notice can't contain `%%`,
  because Exchange would replace `%%Token%%` with sender details.
- The fallback action is **Ignore**: if Exchange can't insert the notice, the message is
  delivered without it (Microsoft: "the rule is ignored and the original message is delivered
  without the disclaimer"). The default, Wrap, interferes with Safe Attachments scanning, per
  the same page.
- The group is required in 3a; a rule for everyone without a group condition isn't generated.
- UNVERIFIED: that `Get-TransportRule` output has the `Comments` and `SentToScope` properties the
  scripts read (the scripts run with `Set-StrictMode`, so a missing property stops them with an
  error rather than doing the wrong thing). Also UNVERIFIED: the items in design section 8
  (plain-text messages, DKIM order, replies). No live tenant test has been run for 3a yet.

- The organization's font stack goes into the notice's style attribute, so it must be
  comma-separated family names only (letters, digits, spaces, hyphens, optionally in quotes).
  The console refuses anything else on save, and the scripts refuse to generate from an older
  stored value that doesn't match; fix it under Organization.
- The scripts' own PowerShell tests run in CI (`.github/workflows/tests.yml`, on the runner's
  preinstalled PowerShell 7, with `SIGNOPS_REQUIRE_PWSH=1` so a missing pwsh fails the run).
  Locally they're skipped without `pwsh`, and the test summary lists each skip with the reason;
  set `SIGNOPS_REQUIRE_PWSH=1` to fail instead.

Sources (checked 2026-10-23):

- New-TransportRule (Name ≤ 64 characters, Comments ≤ 1,024, `ApplyHtmlDisclaimerText` ≤ 5,000
  and `%%` tokens, `ExceptIfSubjectOrBodyContainsWords`, `Mode`, `Priority` 0 to N, `ExpiryDate`
  in the regional short date format, `SetAuditSeverity`):
  https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/new-transportrule?view=exchange-ps
- Set-TransportRule (`Identity` takes a name, DN or GUID):
  https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/set-transportrule?view=exchange-ps
- Get-TransportRule (`-ResultSize Unlimited`, default 1000):
  https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/get-transportrule?view=exchange-ps
- Disable-, Enable- and Remove-TransportRule (`-Identity`; Enable keeps the mode without `-Mode`;
  Remove asks to confirm):
  https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/disable-transportrule?view=exchange-ps,
  https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/enable-transportrule?view=exchange-ps,
  https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/remove-transportrule?view=exchange-ps
- Export-TransportRuleCollection (`$file.FileData` written with `WriteAllBytes`):
  https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/export-transportrulecollection?view=exchange-ps
- Import-TransportRuleCollection (why the scripts never import):
  https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/import-transportrulecollection?view=exchange-ps
- Manage mail flow rules (30 minutes or more to apply):
  https://learn.microsoft.com/en-us/exchange/security-and-compliance/mail-flow-rules/manage-mail-flow-rules
- Disclaimers, signatures, footers or headers:
  https://learn.microsoft.com/en-us/exchange/security-and-compliance/mail-flow-rules/disclaimers-signatures-footers-or-headers
- Feature permissions (mail flow rules) and the Transport Rules role:
  https://learn.microsoft.com/en-us/exchange/permissions-exo/feature-permissions,
  https://learn.microsoft.com/en-us/exchange/security-and-compliance/mail-flow-rules/use-rules-to-set-scl
- Exchange Online limits (8 KB per rule):
  https://learn.microsoft.com/en-us/office365/servicedescriptions/exchange-online-service-description/exchange-online-limits
- `ExceptIfSubjectOrBodyContainsWords`: "The maximum length of this parameter is 128
  characters", words separated by commas (New-TransportRule page above).
- DateTimeStyles (`AssumeUniversal`, `AdjustToUniversal`):
  https://learn.microsoft.com/en-us/dotnet/api/system.globalization.datetimestyles?view=net-8.0
- Unblock-File (removes the `Zone.Identifier` stream) and execution policies (RemoteSigned
  needs downloaded scripts signed or unblocked):
  https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/unblock-file,
  https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_execution_policies
- PowerShell quoting rules (U+2018–U+201B are single quotes too):
  https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_quoting_rules

### 7b. Google Workspace Content compliance / Append footer (Phase 3, slice 3b, optional)

Same goal as 7.1 for Google Workspace: append the active legal notice when the Gmail signature is
missing. **SignOps never connects to Google Admin and needs no new Google Workspace permission.**
It generates sanitized footer HTML, a plain-text fallback, and a Markdown runbook; IT pastes them
under Apps → Google Workspace → Gmail → Compliance. Design: [`docs/phase3-server-side.md`](phase3-server-side.md)
section 6b. Google docs cited below were checked on **2026-12-17**.

1. Turn on `SERVER_RULE_ENABLED` (same flag as Microsoft 365). Open **Deploy & rollout** →
   **Server-side notice** → **Google Workspace** (`/#serverRuleGoogle`).
2. Generate the shared per-org marker if needed (same control as Microsoft 365).
3. Optional: set a **pilot OU** path (10–20 licensed users). Prefer a child OU before the org root.
4. Preview the Append footer HTML (sandboxed) and plain-text fallback. Copy the dedup marker,
   HTML, or plain text with one click.
5. **Download Markdown runbook** (`signops-google-legal-notice.md`). Generating the bundle is
   audited (category "Server-side notice", action `server_rule_google`) without the notice body
   or marker.
6. In Google Admin (Gmail Settings privilege):
   - **Preferred — Content compliance:** description `SignOps legal notice`; email messages to
     affect from the notice's external/internal flags; expressions **If ALL of the following
     match** → Advanced content match → Body → **Not contains text** → paste the marker (and
     legacy `SIGNOPS-LEGAL` while migrating); action Modify message and append the footer.
   - **Alternative — Append footer:** paste the plain-text form (the editor does not accept HTML
     source; up to 10,000 characters). Tick internal messages only when `apply_internal` is on.
     Append footer has no marker exception — test stacking with the SignOps Gmail signature.
7. Propagation can take **up to 24 hours**. CSE mail is not covered by Append footer.
8. **Rollback:** delete or disable the Content compliance rule and/or Append footer setting on
   that OU, then Save.

Google sources:

- Append footer: https://knowledge.workspace.google.com/admin/gmail/advanced/add-a-standard-footer-to-outgoing-emails
- Content compliance: https://knowledge.workspace.google.com/admin/gmail/advanced/set-up-rules-for-advanced-email-content-filtering
- Policy API (no mutate for Gmail footers): https://cloud.google.com/identity/docs/concepts/supported-policy-api-settings

---

## 8. Optional: sync Exchange delegates into SignOps

When licensed users compose **From:** a shared mailbox or a delegated user mailbox (`Send As` /
`Send on Behalf`, for example an executive and an EA), the Outlook add-in needs those addresses
authorized in SignOps (fail closed). Full rules: [`phase2d-outlook-addin.md`](phase2d-outlook-addin.md)
section 3.6.

You can assign delegates in **People → Delegates**, via the admin API, or with the opt-in script
`scripts/sync-m365-delegates.ps1`. The script:

- Uses **interactive browser** `Connect-ExchangeOnline` on the admin’s machine (never device-code
  auth). **Zero Exchange permissions are ever granted to the SignOps server.**
- Reads `Get-EXOMailbox` (`SharedMailbox` and, by default, `UserMailbox`) plus
  `Get-EXORecipientPermission` (Send As) and each mailbox’s `GrantSendOnBehalfTo`.
  An empty successful Send As dump fails closed and does not clear SignOps delegates.
  If permission rows omit `AccessControlType` and that leaves no usable Send As rows
  for a mailbox that already has delegates, the script fails closed and does not PUT
  an empty list. Trustees resolve by SMTP, object id, or distinguished name when present,
  otherwise by a unique `Get-EXORecipient` match (display-name-like `GrantSendOnBehalfTo`
  values are accepted only when exactly one recipient is returned and a returned identifier
  matches the lookup key). Name lookups that are ObjectNotFound fail closed.
- Diffs against SignOps (`GET /api/employees`, `GET …/shared-mailbox-delegates`) and applies only
  changes (`PATCH` flag, `PUT` delegates). Idempotent.
- Supports `-WhatIf` for a complete dry-run preview (`[CmdletBinding(SupportsShouldProcess)]`).
- Respects SignOps invariants (no self-delegate, shared mailboxes cannot be delegates, skip
  addresses missing from SignOps). Trustees that are themselves shared mailboxes, or that are
  missing from SignOps, count toward `skipped_unknown_delegates` in preview (intended; they are
  not applied as delegates).

```powershell
# Preview (no SignOps writes):
.\scripts\sync-m365-delegates.ps1 -SignOpsUrl https://signatures.example.com -WhatIf

# Apply:
.\scripts\sync-m365-delegates.ps1 -SignOpsUrl https://signatures.example.com

# Shared mailboxes only; leave is_shared_mailbox untouched:
.\scripts\sync-m365-delegates.ps1 -SignOpsUrl https://signatures.example.com `
  -SharedMailboxesOnly -SkipSharedFlag
```

Admin token: `-AdminToken` (SecureString or string) or `$env:SIGNOPS_ADMIN_TOKEN`. The script
never prints or logs the token. `SignOpsUrl` must be `https` unless the host is `localhost` /
`127.0.0.1`.

When a shared mailbox exists in Exchange but not yet in SignOps, the script can create it with
`POST /api/employees/shared-mailbox` (`source=m365`, `external_id` = Entra object id). Use
`-SkipCreateMissing` to keep the older skip behaviour. Prefer **Graph auto-create** during
directory sync for shared mailboxes (see [designs/shared-mailbox-auto-sync.md](designs/shared-mailbox-auto-sync.md)).

### 8.1 Optional: Exchange delegate sync on the SignOps server (read-only)

Off by default. After each **successful** Microsoft 365 directory sync, SignOps may refresh Send As
and Send on Behalf into `shared_mailbox_delegates` using app-only `Connect-ExchangeOnline` on the
**SignOps host** (`pwsh` + `ExchangeOnlineManagement`). It **never writes** to Exchange.

1. Complete Graph directory connect (certificate on the server).
2. On Windows, macOS, or Linux with a **desktop browser**, run
   `scripts/grant-m365-exchange-read.ps1 -AppId <your client id>` (interactive Entra + Exchange
   admin). It refuses Cloud Shell, WSL without a browser, and non-interactive hosts. It never
   passes `-Device`. Documented `Get-ConnectionInformation` output cannot tell every interactive
   flow from device-code; after connect the script refuses certificate, disconnected, device-code,
   and other non-interactive Exchange sessions. Graph sign-in refuses device-code / non-interactive
   credential types and otherwise proceeds (it logs `TokenCredentialType`).
   If Exchange reports `IsDehydrated=True`, `New-ManagementRole` needs a one-time irreversible
   `Enable-OrganizationCustomization`. Pass `-EnableOrganizationCustomization` or confirm
   interactively; the script polls until the org is ready (can take several minutes).
   Permission assignments can take a few minutes to propagate before SignOps can read delegates.
3. On the SignOps host set `M365_EXCHANGE_DELEGATE_SYNC=1` and `M365_EXCHANGE_ORGANIZATION=example.onmicrosoft.com`
   (primary `*.onmicrosoft.com` domain only).
4. Install PowerShell 7 and `ExchangeOnlineManagement` on the host that runs directory sync.
   The Docker image copies `scripts/`; add `pwsh` and the Exchange module if this container runs (B).
5. The first successful Exchange read is always a **preview** (`exchange_status=preview`) and does
   not change delegates, even if the confirm box is checked on that run. The preview audit and run
   error include mailbox and delegate emails (truncated with `(+N more)` when needed). On Directory sync, open
   **Review delegates** on the preview run (or re-run with **Confirm Exchange delegate changes after
   reviewing a preview**). Confirm applies only when the plan, current SignOps mappings, and
   projected shared flags still match that preview, including after the org is already confirmed.
   A stale reviewed fingerprint returns HTTP 409. Scheduled runs after the first confirm keep the
   removal-limit guard. A blocked removal does not consume confirm.
   Large removals also need **Allow Exchange delegate removals above the limit** (limit is based on
   mappings for mailboxes in the Exchange plan; removing every mapping on those mailboxes always
   needs the override). Exchange sync covers **mailbox delegates, user and shared** (Send As and
   Send on Behalf on every in-scope `UserMailbox` and `SharedMailbox`). The worker `permissions`
   array lists every `(delegate, right)` pair (both Send As and Send on Behalf when both exist);
   the flat `delegates` list stays unique SMTP addresses for apply/fingerprint. Trustees that are
   themselves shared mailboxes (or unknown to SignOps) are skipped and counted in
   `skipped_unknown_delegates` — that is intended, not a sync failure.
6. CSV-imported shared mailboxes stay in conflict until you use **Link to Microsoft 365** on
   People (`POST /api/employees/{id}/link-m365`) with the Entra object id. When Microsoft 365 is
   connected, SignOps looks the id up in Graph before saving.

**Blast radius:** the same certificate used for Graph is reused for Exchange. Host compromise
exposes Graph read plus recipient-permission read. RBAC is stripped to Get-style cmdlets only;
see [security/shared-mailbox-auto-sync-prebuild-review.md](security/shared-mailbox-auto-sync-prebuild-review.md).

Directory sync runs record `exchange_status` (`off`, `preview`, `connected`, `missing_permission`,
`unavailable`, `error`). Graph success with Exchange failure leaves Graph data saved and does not
clear delegates. Connect → Microsoft 365 shows a locked Exchange line until Graph is connected,
then a full-width optional Exchange delegates card (Off/On, setup steps, Advanced env notes).
The Groups column on a run is that run’s count; the Groups and OUs table is what SignOps still
stores from the latest successful sync.
