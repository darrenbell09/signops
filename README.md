# SignOps

IT-controlled, vendor-agnostic email signatures for companies (~300 licensed users and up).

Employees do not design signatures. IT owns templates, brand kit, legal notices, shared images, and rollout. Directory, asset storage, and deploy targets are **ports** — CSV/local/export today; SharePoint, Entra, Google, S3, Gmail/M365 adapters plug in without rewriting the control plane.

**Project plan (phases & status):** [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md)

## What’s in the MVP

- Locked signature templates (links, CTA, logo/photo toggles)
- Versioned **legal notice** with dedup marker
- CSV employee import (directory port)
- Local image upload with email-safe public URLs (asset port)
- HTML + plain-text render (table-based, email-safe)
- Bulk export for IT-led install
- Planned adapters listed in `/api/providers`

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8742
```

Every dependency is pinned in `requirements.txt` (production) and `requirements-dev.txt`
(adds the test-only packages). The hashed locks `requirements.lock` and `requirements-dev.lock`
cover **Linux, Windows and macOS on Apple Silicon (arm64), on CPython 3.11 to 3.13**
(`uv pip compile --universal`; tested on Linux with 3.11, 3.12 and 3.13). Intel Macs aren't
covered by the hashed locks: cryptography 50.0.2 publishes no Intel macOS wheel, so they would
need a Rust toolchain to build cryptography from `requirements.txt`. Linux is the recommended
platform for self-hosting. On the covered platforms, install with hash checking:
`pip install --require-hashes -r requirements.lock` (add `-r requirements-dev.lock` to run the
tests). On any other platform or Python version, use `requirements.txt` /
`requirements-dev.txt`. After changing a pin, regenerate both locks with the command in their
header.

Open [http://127.0.0.1:8742](http://127.0.0.1:8742). Keep it bound to `127.0.0.1` (or behind an
IT-only TLS reverse proxy). Every management API route requires `SIGNOPS_ADMIN_TOKEN` or IT
sign-in (`SSO_PROVIDERS`); there is no open CSV-only console. API docs stay off unless
`ENABLE_API_DOCS=true`, and even then they need a valid admin. SQLite is the default database;
set `DATABASE_URL` to a `postgres://` / `postgresql://` URL for optional PostgreSQL. See
[docs/self-hosted-setup.md](docs/self-hosted-setup.md#0-before-you-start-protect-the-signops-host).

```bash
pip install -r requirements-dev.txt   # or: pip install --require-hashes -r requirements.lock -r requirements-dev.lock
pytest
```

Optional env vars: see [`.env.example`](.env.example).

## Architecture

| Port | MVP adapter | Later |
|------|-------------|--------|
| Directory | CSV; Microsoft 365 + Google Workspace read-only sync | SCIM, LDAP |
| Assets | Local filesystem | SharePoint, S3/R2, Google Drive |
| Deploy | HTML export; Gmail signature push (preview + confirm) | M365 add-in, server-side relay |

Core rules: render only consumes normalized people + email-safe absolute image URLs; legal HTML is IT-versioned; templates stay locked.

## Directory sync (Phase 2a, read-only)

Sync licensed users, groups and OUs from your own Microsoft 365 or Google Workspace tenant at
`/directory`. Requires `SIGNOPS_ADMIN_TOKEN` plus your own Entra app registration and/or Google
service account; see [docs/self-hosted-setup.md](docs/self-hosted-setup.md). Read-only: no
directory writes, no mailbox access.

## Gmail signature push (Phase 2b)

On the same page, IT can push rendered signatures to the primary Gmail address of active licensed
users synced from Google Workspace: all users, one group or OU, or one user. Every push starts with
a preview showing the per-user diff, and nothing is written until you confirm the exact number of
updates. The push uses your own service account with domain-wide delegation for exactly
`gmail.settings.basic`, with no mail read or send access. Setup and revocation:
[docs/self-hosted-setup.md](docs/self-hosted-setup.md#3-gmail-signature-push-phase-2b).

## Sample CSV

Use [`static/sample-employees.csv`](static/sample-employees.csv). Required column: `email`.

## Safety / control model

- Admin UI is for IT only (no end-user designer in MVP)
- Legal text is published as immutable versions (prior versions deactivated)
- Asset providers must expose recipient-reachable URLs (auth-only SharePoint deep links are not enough for Outlook)
