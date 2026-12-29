# Easy setup plan

**Status:** planning only. This document does not change product behaviour.  
**Audience for the product change:** Microsoft 365 and Google Workspace IT admins at small and mid-size organizations, often working from Windows.  
**Date of source checks:** 2026-12-29. Prices, limits, and platform rules below are taken from the cited pages on that date. Anything not confirmed on a fetched page is marked **unknown** or **UNVERIFIED**.

Customer-facing copy in later docs must say **licensed users**.

## 1. Problem

The current setup path assumes Linux, Git, Docker, shell commands, file permissions, and `.env` editing. The target admin often does not have those skills, so they stop before SignOps is running.

The goal is one simple path: pick where to run SignOps, click deploy, sign in, connect Microsoft 365 or Google Workspace.

## 2. Audit of the current path

Sources: [`README.md`](../../README.md), [`docs/setup.md`](../setup.md), [`docs/self-hosted-setup.md`](../self-hosted-setup.md), [`docs/google-setup.md`](../google-setup.md), [`docs/troubleshooting.md`](../troubleshooting.md), [`docker-compose.yml`](../../docker-compose.yml), [`.env.example`](../../.env.example).

### 2.1 What a new admin is asked to do today

**A. Start SignOps with Docker Compose (README “Quick start”, Option A)**

Documented commands:

1. `git clone …`
2. `cd signops`
3. `./scripts/setup.sh --defaults`
4. `mkdir -p data/assets && sudo chown -R 10001:10001 data`
5. `docker compose up -d`

That is **5 documented commands** after Docker and Git are already installed. The README also says the process needs Python 3.11+ or Docker, and later points at production HTTPS, PostgreSQL, and `--print-env`.

**B. Start SignOps with local Python (README Option B)**

1. Create a virtualenv  
2. Activate it (different command on Windows)  
3. `pip install -r requirements.txt`  
4. Run `python scripts/setup.py` or a shell wrapper  
5. Start uvicorn  

**C. Manual `.env` (optional, still documented)**

Generate a token with a Python one-liner, or export `SIGNOPS_ADMIN_TOKEN`. Management routes fail closed (HTTP 503) until a token of at least 24 characters or IT sign-in is configured.

**D. Production hosting ([`docs/setup.md`](../setup.md) section 4)**

The admin must:

- Put SignOps behind a TLS reverse proxy  
- Keep the console IT-only, unless the Outlook add-in needs public HTTPS  
- Run as a service account and `chmod 600` credential files  
- Set `PUBLIC_BASE_URL` and `ALLOWED_HOSTS`  
- Optionally configure IT sign-in with a **separate** Entra or Google app  

**E. Connect Microsoft 365 directory sync ([`docs/self-hosted-setup.md`](../self-hosted-setup.md) section 1)**

Counted portal and host steps on the recommended certificate path:

1. Entra admin center → App registrations → New registration  
2. Name the app; single tenant; no redirect URI  
3. Copy Application (client) ID and Directory (tenant) ID  
4. Add Graph application permission `User.Read.All`  
5. Add Graph application permission `GroupMember.Read.All`  
6. Remove default delegated `User.Read`  
7. Grant admin consent  
8. Confirm both rows show Granted  
9. Create a certificate with `openssl` (four shell commands in the guide)  
10. Upload the public `.crt`  
11. Keep the PEM on the host, `chmod 600`  
12. Set a calendar reminder before certificate expiry  
13. Put `M365_TENANT_ID`, `M365_CLIENT_ID`, and `M365_CLIENT_CERT_PATH` in the environment  
14. Restart SignOps  
15. Open `/directory`, unlock, click Sync now  

**About 15 steps**, plus OpenSSL and environment editing. A client secret is documented only as a fallback.

**F. Connect Google Workspace ([`docs/google-setup.md`](../google-setup.md), recommended keyless path)**

The Google guide is already closer to the target: Cloud Shell script, custom admin role, one domain-wide delegation paste, then environment variables. Remaining friction: choosing a runtime identity, Cloud Shell, and editing SignOps settings. Domain-wide delegation has no Google API, so one Admin console paste stays manual ([google-setup.md](../google-setup.md) Step 3).

**G. Settings surface**

[`.env.example`](../../.env.example) lists **59** settings (`NAME=` lines, including commented ones). SignOps reads settings at startup (`app/config.py`); a change needs a restart.

**H. Troubleshooting**

[`docs/troubleshooting.md`](../troubleshooting.md) starts with `curl http://127.0.0.1:8742/api/health` and then explains 503/401, host headers, and reverse-proxy flags. Those fixes assume the reader can run a shell and edit environment variables.

### 2.2 Skills the current docs assume

| Skill | Where it appears |
|---|---|
| Install Git and clone a repository | README, setup.md |
| Use a Linux or macOS shell, or PowerShell | README, setup.sh / setup.ps1 |
| Install Docker Engine and Compose v2 | README, setup.md, docker-compose.yml |
| `sudo`, `chown`, numeric container UID 10001 | README, setup.md, docker-compose.yml |
| Understand loopback bind `127.0.0.1` vs public HTTPS | docker-compose.yml, setup.md |
| Create and store a long random secret | setup wizard, `.env` |
| Edit `.env` or process environment | `.env.example`, all integration guides |
| Run a TLS reverse proxy and set forwarded headers | setup.md section 4 |
| Register Entra apps, grant admin consent, upload certificates | self-hosted-setup.md |
| Use OpenSSL | self-hosted-setup.md section 1.3 |
| Use Google Cloud Shell / `gcloud` | google-setup.md |
| Read HTTP status codes and health JSON | troubleshooting.md |

A Windows-centric Microsoft 365 admin can complete none of the recommended start path without picking up most of that list.

### 2.3 What already helps

- CLI setup wizard (`scripts/setup.py`) writes `.env` and generates an admin token.  
- Docker Compose pulls `ghcr.io/darrenbell09/signops:latest`.  
- Google keyless setup is already a script plus a short Admin console flow.  
- Fail-closed admin auth is the right default and must stay.

Those pieces still sit behind Git, Docker, and environment files.

## 3. Recommended path (one path)

**Recommend: Deploy to Azure, then an in-app first-run wizard.**

Target flow for the admin:

1. Open the SignOps quick start.  
2. Click **Deploy to Azure**.  
3. Sign in to Azure, accept the pre-filled template, wait until the site is ready.  
4. Open the HTTPS address Azure shows.  
5. Complete the in-app wizard: unlock with the one-time setup token, create the first admin, connect Microsoft 365 (or Google Workspace).  
6. Sync licensed users and continue in the console.

Why this path:

- The stated audience already lives in Microsoft 365 and Entra. Azure is the same identity family, even when the org does not yet have a subscription.  
- Azure Container Apps can terminate HTTPS and issue a managed certificate for a custom domain ([ingress](https://learn.microsoft.com/en-us/azure/container-apps/ingress-overview?tabs=bash), [managed certificates](https://learn.microsoft.com/en-us/azure/container-apps/custom-domains-managed-certificates)).  
- Persistent disks and managed database backups exist, so SignOps data can survive restarts and redeploys.  
- A public GitHub repo can expose a Deploy to Azure button that opens an ARM JSON template in the portal ([Deploy to Azure button](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deploy-to-azure-button)). That page also says the button method **does not support deploying remote Bicep files**, so the published artifact must be compiled ARM JSON (Bicep may still be the source of truth in the repo).

### 3.1 Azure shape (required for persistence)

| Piece | Choice | Why |
|---|---|---|
| Compute | Azure Container Apps, published GHCR image, HTTPS ingress, min replicas = 1 | Matches the existing container. Do not scale to zero: Outlook add-in and signature image URLs must stay reachable. |
| Database | Azure Database for PostgreSQL Flexible Server | SQLite must not live on a network share. Microsoft: do not use storage mounts for local databases such as SQLite ([App Service storage mounts](https://learn.microsoft.com/en-us/azure/app-service/configure-connect-to-azure-storage?pivots=container-linux)). SQLite’s own docs warn that network filesystem locking can corrupt a database ([SQLite over a network](https://www.sqlite.org/useovernet.html)). Azure Container Apps persistent storage is Azure Files ([storage mounts](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts)). |
| Files | Azure Files share mounted for `/app/data/assets` and other non-database files (`install.key`, generated certs) | Uploaded logos must survive a new revision. Container Apps default storage is ephemeral ([storage mounts](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts)). |
| Secrets | Template-generated database password and one-time setup token, stored as Container Apps secrets | The admin never edits `.env`. |
| Database backups | Flexible Server automated backups | Default retention **7 days**, configurable up to **35 days**; point-in-time restore in that window ([backup and restore](https://learn.microsoft.com/en-us/azure/postgresql/backup-restore/concepts-backup-restore)). |
| File backups | Azure Files snapshots / Azure Backup for the assets share | Share snapshots and Azure Backup are documented ([snapshots](https://learn.microsoft.com/en-us/azure/storage/files/storage-snapshots-files), [Azure Files backup](https://learn.microsoft.com/en-us/azure/backup/azure-file-share-backup-overview?tabs=snapshot)). The template must turn backup on; snapshots are not automatic unless configured. |

**App Service** is a workable alternative compute target: Linux custom containers can persist `/home` when `WEBSITES_ENABLE_APP_SERVICE_STORAGE=true` ([custom container storage](https://learn.microsoft.com/en-us/azure/app-service/configure-custom-container?pivots=container-linux)). Prefer Container Apps because the project already used it for a live HTTPS test, and ingress plus managed certificates are first-class. Either Azure target still needs PostgreSQL, not SQLite on the share.

### 3.2 Cost

Do not publish a single “SignOps on Azure costs $X/month” figure. A full monthly total depends on region, replica size, database SKU, disk size, backup retention, and egress. That combined total is **unknown**.

Cited unit prices from official pages (USD, pay-as-you-go, checked 2026-12-29):

- Azure Container Apps consumption: first 180,000 vCPU-seconds, 360,000 GiB-seconds, and 2 million requests per subscription per month free; then $0.000024 per vCPU-second active, $0.000003 per GiB-second, $0.40 per million requests ([Container Apps pricing](https://azure.microsoft.com/en-us/pricing/details/container-apps/)). Always-on minimum replicas are billed; exact SignOps replica size is a template choice, so the monthly compute total is **unknown**.  
- Azure Database for PostgreSQL Flexible Server: Burstable **B1ms** (1 vCore, 2 GiB) listed at **$12.410/month** compute; Premium SSD storage **$0.115/GiB-month**; backup storage included up to 100% of provisioned server storage, then **$0.095/GiB-month** ([Flexible Server pricing](https://azure.microsoft.com/en-us/pricing/details/postgresql/flexible-server/)). Storage size for SignOps is **unknown** until the template picks a disk.  
- Azure Files and Azure Backup monthly cost for the assets share: **unknown** (not taken from a pricing page in this plan).

Azure also requires a subscription and a payment method. Whether a given Microsoft 365 tenant already has Azure is **unknown** per customer.

### 3.3 What the admin still must do on Azure

Keep this list short and screenshot-driven:

1. Have or create an Azure subscription.  
2. Click Deploy to Azure and fill only: resource group, region, SignOps hostname (optional at first; the `*.azurecontainerapps.io` name can be the first URL).  
3. Copy the one-time setup token from the deployment outputs (shown once).  
4. Open the HTTPS URL and finish the wizard.  
5. If they want a custom domain: add the DNS records Azure shows.

Custom domain DNS is the remaining non-click step. The first-run URL can be the Azure-generated HTTPS hostname so DNS is not a blocker for evaluation.

## 4. Other deploy options (ranked)

Persistent storage and backups are mandatory. No recommended path may use an ephemeral database.

| Rank | Option | Fit for this audience | Persistence / backups | Verdict |
|---|---|---|---|---|
| 1 | **Deploy to Azure** (Container Apps + PostgreSQL Flexible Server + Azure Files) | Best for Microsoft 365 admins | PostgreSQL PITR 7–35 days; Azure Files backups if the template enables them | **Recommended** |
| 2 | **Single-command installer on an existing Linux VM** | Good when the org already has a VM; weaker for Windows-only admins | Local disk for SQLite is acceptable; installer must schedule backups of `data/` | **Second path**, after Azure |
| 3 | **Render Blueprint / Deploy to Render** | Simple UI; less familiar to Microsoft 365 admins | Default filesystem is ephemeral. Paid services can attach a persistent disk (daily snapshots, 7-day retention). Paid Postgres has PITR (Hobby 3 days, Pro+ 7 days). Free plans are unfit. Sources: [disks](https://render.com/docs/disks), [Postgres backups](https://render.com/docs/postgresql-backups), [Deploy to Render](https://render.com/docs/deploy-to-render). Disk-backed services cannot scale past one instance and lose zero-downtime deploys. | Later optional button, **paid plans only**, Postgres + disk for assets |
| 4 | **Railway template button** | Simple UI | Volumes persist; volume backups can be scheduled. Docs: non-root images need `RAILWAY_RUN_UID=0` because volumes mount as root ([volumes](https://docs.railway.com/volumes)). That conflicts with the SignOps image running as UID 10001 unless the template documents a root override, which is a security regression. Backup schedules: [volume backups](https://docs.railway.com/volumes/backups). | Not recommended until the UID/volume permission issue is solved without running as root |
| 5 | **DigitalOcean App Platform Deploy button** | Easy button | App Platform has **no volumes**; local disk is ephemeral; SQLite is lost on redeploy ([store data](https://docs.digitalocean.com/products/app-platform/how-to/store-data/), [limits](https://docs.digitalocean.com/products/app-platform/details/limits/)). The Deploy button supports only **Dev Databases**, and cannot attach Managed Databases ([Deploy button](https://docs.digitalocean.com/products/app-platform/how-to/add-deploy-do-button/)). Dev databases have **no built-in backup** ([dev database backups](https://docs.digitalocean.com/support/how-do-i-back-up-my-dev-database-on-app-platform/)). SignOps assets are local files today; there is no Spaces/S3 adapter in the product. | **Do not ship** this button for production SignOps |
| — | App Service instead of Container Apps | Same Azure audience | Same PostgreSQL + persistent files rule | Acceptable Azure variant, not the first template |

Render and DigitalOcean list prices exist on their pricing pages ([Render pricing](https://render.com/pricing), [App Platform pricing](https://www.digitalocean.com/pricing/app-platform)). A SignOps monthly total on those platforms is still **unknown** without a chosen instance size. They are not the recommended path.

Hosted multi-tenant SignOps stays a commercial decision and is out of scope for this open-core setup plan.

## 5. First-run in-app setup wizard

The CLI wizard stays for developers. Production first-run moves into the browser.

### 5.1 When the wizard runs

- Fresh install, no admin configured: only `/setup` (and health, static files) is reachable. Everything else fails closed.  
- Deploy injects `SIGNOPS_SETUP_TOKEN` (one-time, high entropy). The first screen asks for that token. Knowing the public URL is not enough.  
- After the wizard completes, setup routes return 404. Re-opening setup requires a documented break-glass procedure (new token via the host’s secret store, not a public form).

### 5.2 Wizard steps

1. **Unlock** with the setup token.  
2. **Create the first admin.** Prefer “Sign in with Microsoft” or “Sign in with Google” (existing IT sign-in, authorization-code + PKCE). If the org is not ready for SSO, set a local admin password / keep a generated break-glass token, shown once.  
3. **Public URL.** Confirm the HTTPS origin. The template should already set `PUBLIC_BASE_URL` and `ALLOWED_HOSTS`.  
4. **Connect Microsoft 365** or **Connect Google Workspace** (or skip and use CSV).  
5. **Validate** with a live read: token works, Graph or Directory API returns at least one licensed user, errors in plain English.  
6. **Lock the wizard** and land in the console.

Secret generation (admin token, install key, Microsoft certificate private key) happens on the server. The UI never asks the admin to invent a token or run OpenSSL.

Settings today are environment variables loaded at startup. The wizard therefore needs a small persisted config store (database plus files on the data volume) **or** a documented restart. Prefer persisted config so Azure admins never open a shell. Environment variables remain the override for advanced installs.

### 5.3 Microsoft 365 connection

Requirements: least privilege stays `User.Read.All` + `GroupMember.Read.All` (application), certificate credential preferred, **no device-code flow**.

Microsoft documents device code flow as high-risk and recommends blocking it wherever possible ([Conditional Access authentication flows](https://learn.microsoft.com/en-us/entra/identity/conditional-access/concept-authentication-flows)). New Entra tenants block device code flow under security defaults from 2026-07-01 ([security defaults](https://learn.microsoft.com/en-gb/entra/fundamentals/security-defaults)). SignOps setup must use browser redirects (authorization code), never a device code.

**Recommended automation (phased):**

1. **First shippable version:** wizard generates a PowerShell script. The admin runs it in Azure Cloud Shell or Windows PowerShell. The script uses interactive browser sign-in (`Connect-MgGraph` or equivalent), creates the customer’s own single-tenant app, uploads the certificate SignOps generated, adds only the two application permissions, and starts admin consent. The wizard then asks for nothing except “I’ve run the script” and validates.  
2. **Later, only after a security review:** in-app “Connect Microsoft 365” that redirects the admin to Entra, creates the same customer-owned app, and discards the short-lived delegated token.

Creating an app registration through Graph requires an existing client. Least-privileged create permission is `AppRegistration.Create`; higher privileges include `Application.ReadWrite.All` ([Create application](https://learn.microsoft.com/en-us/graph/api/application-post-applications?view=graph-rest-1.0)). `Application.ReadWrite.All` can manage credentials and act as other apps ([permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference)). An in-app flow must not keep a long-lived Graph write grant on the SignOps server.

Admin consent for Microsoft Graph application permissions needs a Global Administrator or Privileged Role Administrator ([grant admin consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent?pivots=ms-powershell)). The wizard must say that in one sentence and fail closed if consent is missing.

Keep a separate app for IT sign-in (OIDC only) and a third for the Outlook add-in, as today.

### 5.4 Google Workspace connection

Reuse the existing keyless design:

1. Wizard shows the Cloud Shell command with values filled in.  
2. Admin assigns the read-only custom role and pastes the domain-wide delegation entry (`gmail.settings.basic` only when push is enabled).  
3. Wizard validates directory read, then optional Gmail preview on one user.

Do not add a Google key file to the easy path. Key files stay in advanced docs.

### 5.5 Plain-English errors (examples)

| Situation | Message the admin should see |
|---|---|
| Wrong setup token | “That setup code is not valid. Copy it from the Azure deployment Outputs page.” |
| Consent not granted | “Microsoft 365 has not approved SignOps yet. Sign in as a Global Administrator and accept the two read-only permissions.” |
| Certificate missing | “SignOps cannot prove its identity to Microsoft 365. Run the connection script again.” |
| Google customer ID missing | “Enter the Customer ID from Google Admin → Account → Account settings.” |
| Database unreachable | “SignOps cannot reach its database. Wait a minute and retry. If this continues, open the Azure database status page.” |

Never show raw exception text, tokens, or connection strings.

## 6. Plain-English quick start (docs)

Replace the README “Quick start” for new customers with a short page:

**Pick where to run it → click → sign in → connect Microsoft 365.**

Outline:

1. Before you start: Microsoft 365 or Google Workspace admin account; for the recommended path, an Azure subscription.  
2. Click Deploy to Azure. Screenshot placeholder: Azure template form.  
3. Copy the setup code. Screenshot placeholder: deployment Outputs.  
4. Open SignOps and sign in. Screenshot placeholder: wizard unlock.  
5. Connect Microsoft 365. Screenshot placeholder: consent screen listing the two read-only permissions.  
6. Sync people. Screenshot placeholder: Directory page after a successful sync.

Move to **Advanced setup**:

- Docker Compose, local Python, manual `.env`  
- Linux VM installer details  
- Certificate rotation, PostgreSQL migration, reverse proxies  
- Current [`docs/setup.md`](../setup.md), [`docs/self-hosted-setup.md`](../self-hosted-setup.md), and [`.env.example`](../../.env.example) reference material  

Troubleshooting for the easy path should start with on-screen wizard errors, not `curl`.

## 7. Security model (pre-build threat model)

This section is the input to the required pre-build security review. Fail closed everywhere.

### 7.1 Assets

- One-time setup token  
- Admin token / IT sign-in sessions  
- Database credentials  
- Microsoft certificate private key and any client secrets  
- Google runtime identity / WIF material  
- Directory data for licensed users  
- Uploaded signature images  

### 7.2 Threats and required controls

| Piece | Threat | Required control |
|---|---|---|
| Deploy template | Attacker deploys a look-alike template | Button URL points only at ARM JSON in this public repo; pin to a release tag, not a moving branch, once published. |
| Setup token | Anyone who finds the URL completes setup | High-entropy token, single use, constant-time compare, rate limit, not logged. |
| Wizard lockdown | Setup re-opened after go-live | Setup routes 404 after completion; re-enable only with host secret access. |
| Secrets at rest | Disk or backup leak | Prefer platform secret store; file secrets `0600`; never commit; never return in API or health. |
| Secrets in transit | Token in query string or logs | POST body or Authorization header only. |
| Bootstrap admin | First visitor becomes admin | Impossible without the setup token. |
| Microsoft consent | Over-broad Graph rights | Request only the two read application permissions. Show them on the consent screen. No `Mail.*`, no directory write. |
| Device code | Phishing | Forbidden in SignOps setup and docs. |
| Delegated setup token | Stolen admin session creates extra apps | Short-lived; discard after app creation; do not store refresh tokens for Graph write. |
| Certificate | Private key leaves the host | Generate on the SignOps data volume; upload public cert only. |
| Google DWD | Domain-wide Gmail settings | Keep current warning: Token Creator + DWD is powerful; wizard must not hide that. |
| Public HTTPS | Console exposed | IT sign-in required for production Azure; IP restriction optional later. Signature images stay public because mail clients must fetch them. |
| Backups | Backup contains secrets and personal data | Treat backup stores as production data; document who can restore. |
| SQLite on Azure Files | Corruption / lock failures | Forbidden on the Azure path. |
| Fail closed | Misconfig opens the console | Keep today’s rule: no token and no SSO → 503. Wizard incomplete → setup only. |

### 7.3 Consent scopes (unchanged product permissions)

| Action | Scope |
|---|---|
| Microsoft 365 directory sync | Application `User.Read.All`, `GroupMember.Read.All` |
| Microsoft IT sign-in | `openid`, `profile` (no Graph) |
| Google directory | four `admin.directory.*.readonly` scopes via custom role |
| Gmail push | DWD `gmail.settings.basic` only |

Setup automation may add temporary rights to **create** the customer app. Those rights must not remain on the running SignOps app.

## 8. Phased delivery

Risk labels used here: **high-risk** = auth, permissions, secrets, or infra. Those slices need a pre-build security review and a post-build review. Docs and copy are lower risk.

| Phase | Work | Risk | Acceptance criteria |
|---|---|---|---|
| 0 | This plan; owner decisions in section 9; pre-build security review of sections 5–7 | Review only | Plan merged; open decisions answered or explicitly deferred |
| 1 | Plain-English quick start + advanced docs split; screenshot placeholders | Low | A reader with no Linux/Docker knowledge can follow the recommended path on paper; advanced docs still cover Compose and `.env` |
| 2 | Azure ARM/Bicep template: Container Apps, PostgreSQL, Azure Files, secrets, backups, HTTPS | **High (infra, secrets)** | One-click deploy yields an HTTPS URL; restart and redeploy keep database and logos; backup restore of database and assets is demonstrated once; SQLite is not on Azure Files |
| 3 | In-app wizard: setup token, first admin, secret generation, lockdown | **High (auth, secrets)** | Fresh deploy cannot be claimed without the token; after setup, `/setup` is gone; fail-closed rules still hold; pytest covers token reuse, lockdown, and secret non-disclosure |
| 4 | Guided Microsoft 365 connect (script first) + validation | **High (permissions)** | Admin with consent rights can connect without device code or OpenSSL; granted rights are only the two read permissions; missing consent fails with a plain-English error |
| 5 | Guided Google connect using the existing keyless script | **High (permissions)** | Wizard validates directory read; DWD paste remains explicit; no key file on the easy path |
| 6 | Linux VM one-command installer | **High (infra)** | One command on a fresh supported VM yields HTTPS SignOps with persistent `data/` and a scheduled backup; still no `.env` editing |
| 7 | Optional Render (and only if persistence rules are met) | **High (infra)** | Blueprint uses paid compute, Postgres with backups, and a disk for assets; free/ephemeral plans refused in docs |

Do not start phases 2–7 until phase 0 review is done. Phase 1 docs can proceed in parallel with that review if they describe the planned path and do not claim the buttons already exist.

Out of scope for this plan: hosted multi-tenant SignOps, UI visual redesign, Outlook add-in client coverage, S3 asset adapter (needed only if a volume-less PaaS is ever reconsidered).

## 9. Open decisions for the owner

1. **Azure subscription:** Is “create or use an Azure subscription” acceptable as the default ask for Microsoft 365 admins?  
2. **Google-first orgs:** Should Google Workspace customers use the same Azure path, or should the Linux VM installer ship in the same first release?  
3. **Microsoft connect v1:** Ship the generated PowerShell / Cloud Shell script first, or wait for in-app app registration?  
4. **First URL:** Allow the Azure-generated HTTPS hostname for first run, and treat custom domain as a later wizard step?  
5. **First admin:** Require Microsoft or Google IT sign-in on the Azure path, or allow a local admin password for evaluation?  
6. **Publisher app:** Is a SignOps-owned multi-tenant bootstrap app acceptable later, given the product rule that customers own their directory credentials?  
7. **Render button:** Add it after Azure, or skip PaaS buttons other than Azure?

## 10. Sources checked 2026-12-29

- https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deploy-to-azure-button  
- https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts  
- https://learn.microsoft.com/en-us/azure/container-apps/ingress-overview?tabs=bash  
- https://learn.microsoft.com/en-us/azure/container-apps/custom-domains-managed-certificates  
- https://learn.microsoft.com/en-us/azure/app-service/configure-custom-container?pivots=container-linux  
- https://learn.microsoft.com/en-us/azure/app-service/configure-connect-to-azure-storage?pivots=container-linux  
- https://learn.microsoft.com/en-us/azure/postgresql/backup-restore/concepts-backup-restore  
- https://learn.microsoft.com/en-us/azure/backup/azure-file-share-backup-overview?tabs=snapshot  
- https://learn.microsoft.com/en-us/azure/storage/files/storage-snapshots-files  
- https://azure.microsoft.com/en-us/pricing/details/container-apps/  
- https://azure.microsoft.com/en-us/pricing/details/postgresql/flexible-server/  
- https://www.sqlite.org/useovernet.html  
- https://docs.digitalocean.com/products/app-platform/how-to/store-data/  
- https://docs.digitalocean.com/products/app-platform/details/limits/  
- https://docs.digitalocean.com/products/app-platform/how-to/add-deploy-do-button/  
- https://docs.digitalocean.com/support/how-do-i-back-up-my-dev-database-on-app-platform/  
- https://www.digitalocean.com/pricing/app-platform  
- https://render.com/docs/disks  
- https://render.com/docs/deploy-to-render  
- https://render.com/docs/postgresql-backups  
- https://render.com/pricing  
- https://docs.railway.com/volumes  
- https://docs.railway.com/volumes/backups  
- https://learn.microsoft.com/en-us/entra/identity/conditional-access/concept-authentication-flows  
- https://learn.microsoft.com/en-gb/entra/fundamentals/security-defaults  
- https://learn.microsoft.com/en-us/graph/api/application-post-applications?view=graph-rest-1.0  
- https://learn.microsoft.com/en-us/graph/permissions-reference  
- https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent?pivots=ms-powershell  
