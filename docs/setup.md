# SignOps setup guide

This guide takes you from a fresh checkout to a running SignOps install, first locally and then
in production. It links to the detailed guides rather than repeating them:

- [self-hosted-setup.md](self-hosted-setup.md): admin token, directory sync, Gmail signature push, IT sign-in, server-side legal notice
- [google-setup.md](google-setup.md): keyless Google Workspace connection
- [phase2d-outlook-addin.md](phase2d-outlook-addin.md): Outlook add-in
- [phase2-permissions.md](phase2-permissions.md): least-privilege permission map

## 1. Requirements

- Python 3.11 or newer (3.11, 3.12 and 3.13 are tested in CI), **or** Docker Engine with
  Compose v2
- Git, to clone the repository
- Node.js 20 or newer only if you rebuild the Outlook add-in bundle, rebuild the Visual Signature
  Designer (`static/builder/`), or run those Node tests; running SignOps from the committed
  bundles does not need Node
- PowerShell 7 only if you want to run the server-rule script tests

## 2. Local quickstart

### 2.0 Docker Compose (recommended for self-hosted IT)

```bash
git clone https://github.com/darrenbell09/signops.git
cd signops
./scripts/setup.sh --defaults    # writes a private .env and prints the admin token
mkdir -p data/assets && sudo chown -R 10001:10001 data
docker compose up -d             # pulls ghcr.io/darrenbell09/signops:latest by default
```

SignOps listens on [http://127.0.0.1:8742](http://127.0.0.1:8742) (loopback only). The compose
file mounts `./data` for SQLite and uploaded assets, runs as non-root UID/GID `10001`
(`signops`) inside the image, and sets `no-new-privileges`. Make the data directory writable
by that user once (`mkdir -p data/assets && sudo chown -R 10001:10001 data`). Save the printed
`SIGNOPS_ADMIN_TOKEN`.

**Upgrade** (pull the latest published image, no local rebuild):
`docker compose pull && docker compose up -d`.

To **pin a version**, set `image: ghcr.io/darrenbell09/signops:v0.4.0` (or another published
tag) in `docker-compose.yml` instead of `:latest`, then `docker compose up -d`.

To build from local source instead, uncomment `build: .` in `docker-compose.yml`
(or run `docker compose build`).

Optional PostgreSQL (same stack):

```bash
# In .env: DATABASE_URL=postgresql://signops:<password>@postgres:5432/signops
#          POSTGRES_USER=signops
#          POSTGRES_PASSWORD=<password>   # must match the URL; never keep the compose default
#          POSTGRES_DB=signops
docker compose --profile postgres up -d
```

Default image: `ghcr.io/darrenbell09/signops:latest` (release tags such as
`ghcr.io/darrenbell09/signops:v0.4.0` are also published).

### 2.0b Local Python

```bash
git clone https://github.com/darrenbell09/signops.git
cd signops
python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

For a hash-checked install on Linux, Windows or Apple Silicon macOS, use
`pip install --require-hashes -r requirements.lock` instead (see the README).

### 2.1 Configure with the setup wizard (recommended)

**There is no unauthenticated local mode.** Every management API route requires
`SIGNOPS_ADMIN_TOKEN` or IT sign-in. If neither is configured, protected routes fail closed
with HTTP 503, including on a local CSV-only install. A token shorter than 24 characters also
fails closed.

Run the setup wizard. The Python entry point is stdlib-only (3.11+, no extra packages). Thin
shell wrappers call it when Python is installed; on Docker-only hosts they run the same script
inside `python:3.12-slim` (override with `SIGNOPS_SETUP_IMAGE`), or write a basic local `.env`
natively (`openssl` / `/dev/urandom` on Bash, `RandomNumberGenerator` on PowerShell) with
`0600` permissions on POSIX.

It writes a private `.env`, generates a strong admin token by default, sets safe local or
production URL/host values (never `*`), and leaves Entra/Google SSO, the Outlook add-in, and
Gmail push commented out for later:

```bash
python scripts/setup.py              # interactive prompts
python scripts/setup.py --defaults   # local evaluation + SQLite, non-interactive
./scripts/setup.sh                   # Linux / macOS (forwards to Python, else Docker / native)
./scripts/setup.sh --defaults
```

```powershell
.\scripts\setup.ps1                  # Windows PowerShell
.\scripts\setup.ps1 --defaults
```

Save the printed `SIGNOPS_ADMIN_TOKEN` in a password manager. It is a SignOps admin token, not
a Microsoft or Google app secret. If `.env` already exists, the wizard asks before overwriting
(and writes a timestamped `.bak`); use `--force` / `--keep-token` non-interactively.

For managed hosts (Azure Container Apps, Render, Railway, and similar), print a copy-paste
block without writing a local file:

```bash
python scripts/setup.py --defaults --mode production \
  --public-base-url https://signatures.example.com \
  --print-env --no-write
# same flags work on ./scripts/setup.sh and .\scripts\setup.ps1 when Python or Docker is available
```

Production mode requires an `https://` origin with a real hostname and sets
`ALLOWED_HOSTS` to that hostname only. Optional PostgreSQL: `--database postgres --database-url
'postgresql://…'`. The native shell fallback only supports basic local SQLite settings; use
Python or Docker for production/Postgres. Full variable list: [`.env.example`](../.env.example).

### 2.2 Manual admin token (optional)

If you prefer not to use the wizard, generate a token and put it in the environment or in a
`.env` file in the project folder (`.env` is git-ignored and read automatically):

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

```bash
# .env
SIGNOPS_ADMIN_TOKEN=<the generated value>
PUBLIC_BASE_URL=http://127.0.0.1:8742
ALLOWED_HOSTS=127.0.0.1,localhost
```

Or export it for the current shell: `export SIGNOPS_ADMIN_TOKEN=<the generated value>`.
Never commit the token. Never set `ALLOWED_HOSTS=*`.

### 2.3 Start SignOps

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8742
```

Open [http://127.0.0.1:8742](http://127.0.0.1:8742). The console asks for the admin token, keeps
it only in that browser tab's memory, and sends it as an `Authorization: Bearer` header.

Check that the install is configured as expected (this endpoint is public and returns no
secrets):

```bash
curl http://127.0.0.1:8742/api/health
```

`admin_token_configured` should be `true`.

### 2.4 First steps in the console

1. **Organization:** name, colours, website and logo. Optionally add **brand kits** for
   subsidiaries or email domains, and set **internal domains** / internal signature mode for
   the Outlook add-in.
2. **Legal notice:** write and publish the notice.
3. **Template:** design the locked signature with Classic toggles, **Open Visual Designer**, or
   Raw HTML; preview Full / Compact. The Visual Designer shows an advisory Deliverability Check
   (warnings only — never blocks save).
4. **Assets:** upload logos and images (PNG, JPEG, GIF or WebP, up to 2 MB).
5. **People:** import [`static/sample-employees.csv`](../static/sample-employees.csv), or sync
   from Microsoft 365 / Google Workspace on the **Directory** page (`/directory`).
6. **Assignment rules:** map groups and OUs to templates (optional).
7. **Preview & export** or **Rollout:** export signatures, or use a delivery channel below.

### 2.5 Run the tests

```bash
pip install -r requirements-dev.txt
pytest

cd addin/outlook
npm test          # runs: node --test test/launchevent.test.js test/bundle-naa.test.js
```

## 3. Database: SQLite (default) or PostgreSQL

- **SQLite** is the zero-config default: `DATABASE_URL=sqlite:///./data/signops.db` (or
  `sqlite:////app/data/signops.db` in the container). The process needs write access to
  `data/` (Compose mounts `./data` there).
- **PostgreSQL** is optional. Set `DATABASE_URL` to a `postgres://` or `postgresql://` URL;
  SignOps maps both to the psycopg 3 SQLAlchemy dialect, and psycopg is already in
  `requirements.txt`. With Compose, use the optional `postgres` profile (section 2.0) and
  point `DATABASE_URL` at the `postgres` service hostname.

  ```bash
  DATABASE_URL=postgresql://signops:<password>@db.example.org:5432/signops
  ```

  Give SignOps its own database and a role that can create and alter its own tables, because
  SignOps creates and migrates its schema on startup. Keep the URL out of git.

SignOps applies schema changes automatically at startup. Before the one-off assignment-rules
migration on an existing SQLite database, it writes a `.pre-2c-<timestamp>.bak` copy next to the
database file (see [self-hosted-setup.md](self-hosted-setup.md#upgrading-to-slice-2c-assignment-rules-automatic-database-backup)).
On PostgreSQL, SignOps doesn't make that backup; take your own before upgrading.

To move from SQLite to PostgreSQL, start SignOps once against the new empty PostgreSQL database
so it creates the schema, then migrate the data with your own tooling, or start fresh and
re-import or re-sync the roster. Back up the SQLite file first.

## 4. Production

### 4.1 Hosting basics

- Put SignOps behind a TLS reverse proxy. Keep the console reachable only by IT (for example on
  a private network or behind the proxy's access controls), unless you use the Outlook add-in,
  which needs its own routes reachable by Outlook clients (section 5).
- Run SignOps as its own service account. Store credential files outside the repository,
  readable only by that account (`chmod 600`).
- Behind a proxy, run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy IP>`, listing
  only your proxy's address. **Never `*`.**

### 4.2 `PUBLIC_BASE_URL` and `ALLOWED_HOSTS`

- `PUBLIC_BASE_URL` is the exact address people use, scheme and host, no path, for example
  `https://signops.example.org`. It is used for image URLs in signatures, the IT sign-in
  redirect URIs and the Outlook add-in URLs.
- SignOps refuses requests whose `Host` header isn't the host of `PUBLIC_BASE_URL`,
  `localhost`, `127.0.0.1` or `::1`. If the proxy forwards a different hostname, add it to
  `ALLOWED_HOSTS` (comma-separated hostnames). List exact hostnames only; never use `*`.

### 4.3 Admin access: token or IT sign-in

- **Admin token:** keep `SIGNOPS_ADMIN_TOKEN` in the service environment or a secrets store.
- **IT sign-in (recommended for production):** set `SSO_PROVIDERS=entra`, `google` or
  `entra,google` so each IT person signs in with their own Microsoft or Google account, with
  admin and viewer roles and named audit entries. Sign-in needs `PUBLIC_BASE_URL` to be
  `https://` (plain `http://localhost` only for a local trial). Once sign-in is on, the admin
  token is refused unless `SSO_ALLOW_ADMIN_TOKEN=true` (break-glass and automation only).
- **Microsoft Entra ID:** register a **separate** single-tenant app for sign-in, with a **Web**
  redirect URI `{PUBLIC_BASE_URL}/auth/callback/entra`. It needs only the OpenID Connect
  delegated scopes (`openid`, `profile`, `email`); remove the default Graph `User.Read`.
  Prefer a certificate over a client secret. Steps:
  [self-hosted-setup.md section 6.2](self-hosted-setup.md#62-microsoft-entra-id).
- **Google:** an Internal OAuth consent screen and a Web application client with redirect URI
  `{PUBLIC_BASE_URL}/auth/callback/google`, limited to your Workspace domains with
  `SSO_GOOGLE_HOSTED_DOMAINS`. Steps:
  [self-hosted-setup.md section 6.3](self-hosted-setup.md#63-google-workspace).
- Set `SSO_ADMIN_EMAILS` to the first admins.

### 4.4 Directory and delivery integrations (least privilege)

| Integration | Permission | Guide |
|---|---|---|
| Microsoft 365 directory sync | Graph application `User.Read.All` + `GroupMember.Read.All`, admin consent, certificate credential | [self-hosted-setup.md section 1](self-hosted-setup.md#1-microsoft-365-entra-id) |
| Google Workspace directory sync | Read-only custom admin role; keyless credentials recommended | [google-setup.md](google-setup.md) |
| Gmail signature push | Domain-wide delegation for exactly `gmail.settings.basic` | [self-hosted-setup.md section 3](self-hosted-setup.md#3-gmail-signature-push-phase-2b) |
| Outlook add-in | Its own app registration, no secret, no Graph permission, one exposed scope | [phase2d-outlook-addin.md section 8](phase2d-outlook-addin.md#8-customer-setup-it-about-15-minutes) |
| Server-side legal notice | Nothing for SignOps; the IT admin running the scripts needs only the Exchange Transport Rules role | [self-hosted-setup.md section 7](self-hosted-setup.md#7-server-side-legal-notice-for-microsoft-365-phase-3-slice-3a-optional) |

Don't add broader permissions such as `Directory.Read.All`, `Mail.*` or `MailboxSettings.*`.

## 5. Outlook add-in: manifest and deployment overview

The add-in is off by default. In short:

1. **App registration:** a dedicated single-tenant Entra app for the add-in, with the
   single-page application redirect URI `brk-multihub://<your SignOps host>`, an exposed scope
   `api://<client-id>/access_as_user` that the app pre-authorizes for itself, and
   `"accessTokenAcceptedVersion": 2`. No secret and no Graph permission.
2. **Hosting:** SignOps must serve the add-in over HTTPS with a publicly trusted certificate
   from a hostname Outlook clients can reach, including phones. `PUBLIC_BASE_URL` must be that
   https origin.
3. **Settings:** `OUTLOOK_ADDIN_ENABLED=true`, `OUTLOOK_ADDIN_CLIENT_ID`,
   `OUTLOOK_ADDIN_TENANT_ID` (your tenant GUID) and `PUBLIC_BASE_URL=https://<host>`. Restart.
   `/api/health` then reports `outlook_addin: "on"`.
4. **Manifest:** download `https://<host>/addin/outlook/manifest.xml` while signed in to the
   console. SignOps generates it from your settings; there is nothing to edit by hand.
5. **Deploy centrally:** Microsoft 365 admin center → Settings → **Integrated apps** → Upload
   custom apps → *Office Add-in* → upload the manifest → assign a pilot group → accept the
   permissions. Event-based add-ins only work when deployed by an admin; users install nothing.
   Clients can take hours to pick it up.
6. **Updates:** if a SignOps release raises the manifest version, download the manifest again
   and update it in Integrated apps. Until the admin accepts it, users are blocked from the
   add-in.

Full steps, client support and limits: [phase2d-outlook-addin.md](phase2d-outlook-addin.md).

## 6. Settings reference

[`.env.example`](../.env.example) lists every SignOps setting (from `app/config.py`) plus the
optional Compose `POSTGRES_*` variables for the postgres profile, each with a comment. Settings
are read at startup, so restart SignOps after changing any of them.
