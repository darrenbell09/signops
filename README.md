# <img src="static/logo.svg" alt="" width="36" height="36" align="absmiddle" /> SignOps

IT-controlled, vendor-agnostic email signatures for organizations of any size.

Employees do not design signatures. IT owns templates, brand kit, legal notices, shared images, and rollout. Directory, asset storage, and deploy targets are **ports**: CSV/local/export out of the box, with Microsoft 365, Google Workspace and Gmail adapters built in, and SharePoint, S3 and others able to plug in without rewriting the control plane.

## Documentation

| Guide | Read it for |
|---|---|
| [Setup guide](docs/setup.md) | Local quickstart, optional PostgreSQL, production with IT sign-in (Entra ID / Google), Outlook add-in deployment |
| [How SignOps works](docs/architecture.md) | Architecture, stack, repo layout, and the end-to-end flow from IT setup to a delivered signature |
| [Troubleshooting](docs/troubleshooting.md) | Admin auth errors, host and URL mismatches, Outlook add-in problems, database issues, logos and duplicate signatures |
| [Self-hosted setup](docs/self-hosted-setup.md) | Directory sync, Gmail signature push, IT sign-in and the server-side legal notice, in detail |
| [Outlook add-in](docs/phase2d-outlook-addin.md) | Add-in design, client support, settings and setup |
| [Google Workspace setup](docs/google-setup.md) | Keyless Google connection |
| [Project plan](docs/PROJECT_PLAN.md) | Phases, status and decisions |

## Features

- Locked signature templates (links, CTA, logo/photo toggles) with a clickable logo capped at 180×60 px; optional **Visual Signature Designer** (IT-only, `@usewaypoint/email-builder` self-hosted bundle) plus Classic and Raw HTML modes; advisory **Deliverability Check** on template preview (local warnings only — never blocks save; includes a dark-mode warning when an uploaded PNG logo is dark on a transparent background); optional compact signature on Outlook replies/forwards
- Optional **multi-brand kits per tenant** for subsidiaries or email domains inside a single Microsoft 365 or Google Workspace tenant (employee → exact sender domain → template → organization fallback)
- Optional **internal vs. external signature rules** for the Outlook add-in (exact domain match on To/Cc/Bcc; compact or no signature for internal-only mail; Gmail stays per-mailbox)
- Versioned **legal notice** with a hidden dedup marker, so threads don't stack notices
- People from a CSV import, or read-only directory sync from Microsoft 365 or Google Workspace
- Group / OU **assignment rules** that decide which template each person gets
- Local image upload with email-safe public URLs (asset port)
- HTML + plain-text render (table-based, email-safe)
- Delivery: bulk HTML export, Gmail signature push (preview + confirm), the Outlook add-in (inserts each person's signature on compose, including IT-authorized shared and delegated user mailboxes), a generated Exchange Online mail flow rule that adds the legal notice server-side, and a Google Workspace Content compliance / Append footer runbook (same dedup marker; zero extra Google permissions on SignOps)
- Optional `scripts/sync-m365-delegates.ps1` to preview (`-WhatIf`) and sync Exchange Online `Send As` / `Send on Behalf` into SignOps — interactive admin sign-in; zero Exchange permissions on the SignOps server
- IT sign-in for the console with Microsoft Entra ID or Google (optional; the admin token works otherwise)
- Audit log of admin actions

## Screenshots

**Template Studio:** locked signature templates with Classic toggles, optional Visual Designer, or Raw HTML, plus a live Full / Compact reply preview. End users cannot edit the layout. Compact replies are off by default so existing orgs keep the full signature everywhere.

![SignOps Template Studio with live preview](docs/images/template-studio.png)

**Preview & export:** render IT-owned HTML for any licensed user, or bulk export packages for IT-led rollout.

![SignOps Preview and Export](docs/images/preview-export.png)

**Rollout:** pin templates by department and deliver signatures centrally through the Outlook add-in, Gmail bulk push, or the server-side legal notice, with no end-user action.

![SignOps Centralized IT Rollout](docs/images/rollout.png)

## Quick start

Requires Python 3.11 or newer, or Docker. **Recommended:** run the setup wizard first — it writes a private `.env`, generates a strong admin token, and prints the exact start commands.

### Option A — Docker Compose (self-hosted)

Fresh installs pull the prebuilt image `ghcr.io/darrenbell09/signops:latest` by default (no local build required). To pin a release, set `image: ghcr.io/darrenbell09/signops:v0.4.0` (or another published tag) in `docker-compose.yml` instead of `:latest`.

```bash
git clone https://github.com/darrenbell09/signops.git
cd signops
./scripts/setup.sh --defaults    # writes .env + admin token (Python, Docker, or native fallback)
mkdir -p data/assets && sudo chown -R 10001:10001 data   # container user UID/GID 10001
docker compose up -d             # pulls GHCR image; binds http://127.0.0.1:8742 (loopback only)
```

**Upgrade** (zero rebuild): `docker compose pull && docker compose up -d`.

To build from local source instead, uncomment `build: .` in `docker-compose.yml` (or run `docker compose build`).

Optional PostgreSQL: set `DATABASE_URL` and the Compose `POSTGRES_*` vars in `.env` (see [`.env.example`](.env.example)), then
`docker compose --profile postgres up -d`. Details: [docs/setup.md](docs/setup.md).

### Option B — local Python

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Any one of these (same wizard; shell wrappers fall back to Docker or a native .env if Python is missing):
python scripts/setup.py            # or: python scripts/setup.py --defaults
./scripts/setup.sh                 # Linux / macOS
.\scripts\setup.ps1                # Windows PowerShell

uvicorn app.main:app --host 127.0.0.1 --port 8742
```

Open [http://127.0.0.1:8742](http://127.0.0.1:8742) and enter the admin token the wizard printed (save it in a password manager). Keep SignOps bound to `127.0.0.1`, or put it behind an IT-only TLS reverse proxy. Production HTTPS, PostgreSQL, and `--print-env` for managed hosts: [docs/setup.md](docs/setup.md).

### Manual `.env` (optional)

There is no unauthenticated local mode. Management routes fail closed (HTTP 503) until `SIGNOPS_ADMIN_TOKEN` (at least 24 characters) or IT sign-in is configured. If you prefer not to use the wizard:

```bash
export SIGNOPS_ADMIN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
# or put SIGNOPS_ADMIN_TOKEN=… in a git-ignored .env (see .env.example)
```

- **Dependencies** are pinned in `requirements.txt` (production) and `requirements-dev.txt` (adds test-only packages). The hashed locks `requirements.lock` and `requirements-dev.lock` cover Linux, Windows and macOS on Apple Silicon (arm64), on CPython 3.11 to 3.13. Install with hash checking: `pip install --require-hashes -r requirements.lock`. Intel Macs aren't covered by the hashed locks (cryptography 50.0.2 publishes no Intel macOS wheel). Linux is the recommended platform for self-hosting.
- **Admin access:** every management API route requires `SIGNOPS_ADMIN_TOKEN` or IT sign-in (`SSO_PROVIDERS`). API docs stay off unless `ENABLE_API_DOCS=true`, and even then they need a valid admin.
- **Database:** SQLite is the default. Set `DATABASE_URL` to a `postgres://` / `postgresql://` URL for optional PostgreSQL.
- **Settings:** SignOps reads a `.env` file in the working directory if present (git-ignored). All variables: [`.env.example`](.env.example).

### Tests

```bash
pip install -r requirements-dev.txt   # or: pip install --require-hashes -r requirements.lock -r requirements-dev.lock
pytest                                # Python suite

cd addin/outlook && node --test test/launchevent.test.js test/bundle-naa.test.js   # Outlook add-in (Node 20+)
```

## Architecture at a glance

| Port | Adapters |
|------|----------|
| Directory | CSV import; Microsoft 365 and Google Workspace read-only sync |
| Assets | Local filesystem (uploaded PNG, JPEG, GIF or WebP, or registered https image URLs) |
| Deploy | HTML export; Gmail signature push; Outlook add-in (pull at compose time); Exchange Online legal-notice rule (generated scripts, run by IT); Google Workspace Content compliance / Append footer runbook |

Core rules: render only consumes normalized people + email-safe absolute image URLs; legal HTML is IT-versioned; templates stay locked. Details: [docs/architecture.md](docs/architecture.md).

## Directory sync (read-only)

Sync licensed users, groups and OUs from your own Microsoft 365 or Google Workspace tenant at
`/directory`. Requires admin access plus your own Entra app registration and/or Google
service account; see [docs/self-hosted-setup.md](docs/self-hosted-setup.md). Read-only: no
directory writes, no mailbox access.

## Gmail signature push

On the same page, IT can push rendered signatures to the primary Gmail address of active licensed
users synced from Google Workspace: all users, one group or OU, or one user. Every push starts with
a preview showing the per-user diff, and nothing is written until you confirm the exact number of
updates. The push uses your own service account with domain-wide delegation for exactly
`gmail.settings.basic`, with no mail read or send access. Setup and revocation:
[docs/self-hosted-setup.md](docs/self-hosted-setup.md#3-gmail-signature-push-phase-2b).

## Sample CSV

Use [`static/sample-employees.csv`](static/sample-employees.csv). Required column: `email`.

## Safety / control model

- Admin UI is for IT only (no end-user designer)
- Legal text is published as immutable versions (prior versions deactivated)
- Asset providers must expose recipient-reachable URLs (auth-only SharePoint deep links are not enough for Outlook)
- Least privilege throughout: directory sync is read-only, the Gmail push uses one settings scope, the Outlook add-in holds no Microsoft Graph permission, and SignOps never connects to Exchange

## Pro & MSP Waitlist

The single-organization self-hosted core is free forever under Apache 2.0. If you are interested in upcoming commercial features — **MSP multi-tenant management**, **scheduled campaign banners**, **advanced governance** (domain allowlists, two-person approval, real-time change alerts, SAML SSO), or a **managed hosted option** — [join the Pro / MSP waitlist](https://github.com/darrenbell09/signops/issues/new?template=pro_msp_waitlist.yml) so we know what to prioritize first.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Licensed under [Apache 2.0](LICENSE).
