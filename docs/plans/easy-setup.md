# Easy setup plan

**Status:** planning only. This document does not change product behaviour.  
**Audience for the product change:** Microsoft 365 and Google Workspace IT admins at small and mid-size organizations, often working from Windows.  
**Date of source checks:** 2026-12-29. Prices, limits, and platform rules below are taken from the cited pages on that date. Anything not confirmed on a fetched page is marked **unknown** or **UNVERIFIED**.

Customer-facing copy in later docs must say **licensed users**.

> **Phase 6 (v0.6.0) pointer:** console access becomes Microsoft/Google sign-in only. Generated setup codes, loopback unlock, and `python -m app.recover_signin` replace operator-supplied `SIGNOPS_SETUP_TOKEN`, first-admin passwords, and `SIGNOPS_ADMIN_TOKEN`. Treat token/password steps in this historical plan as superseded; see [`docs/PROJECT_PLAN.md`](../PROJECT_PLAN.md) Phase 6 and [`docs/security/phase6-signin-only-prebuild-review.md`](../security/phase6-signin-only-prebuild-review.md).

## 1. Problem

The current setup path assumes Linux, Git, Docker, shell commands, file permissions, and `.env` editing. The target admin often does not have those skills, so they stop before SignOps is running.

The goal is a short, plain-English path: choose where to run SignOps, deploy with Easy setup, sign in, connect Microsoft 365 or Google Workspace. The bar is **very easy and non-technical, as much as possible**. A literal single click is not required. Azure stays available. It is one choice among several.

Every deploy target, and the in-app first-run wizard, has two modes:

- **Easy setup.** Sensible secure defaults, the fewest questions the platform allows, plain English, and the fewest steps that host can honestly offer.
- **Advanced setup.** Granular choices: database, storage, region and size, domain and HTTPS, SSO provider, backup retention, and similar.

Easy setup is the default. Advanced setup is always available from the same starting page.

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

## 3. Choose where to run SignOps

After every successful deploy, the same in-app first-run wizard runs (section 5). The admin picks a host that matches the cloud they already use, chooses Easy or Advanced setup, then finishes in the browser.

### 3.0 Easy setup and Advanced setup

| Mode | Who it is for | What the admin sees | What stays hidden |
|---|---|---|---|
| **Easy setup** (default) | First-time IT admins, often on Windows | A short form or guided script. Secure defaults already chosen. Plain-English labels. | Database engine, disk layout, secret generation, backup plumbing, replica counts |
| **Advanced setup** | Admins who already know the host | Database size, storage, region, compute size, custom domain and HTTPS, SSO provider, backup retention, and other host-specific knobs | Nothing required for a working install; Easy defaults remain the starting values |

Easy setup still uses the secure defaults in section 4: persistent data, backups on, generated secrets, fail-closed admin access, and HTTPS where the host can provide it without a custom domain. Advanced setup can change sizes and names. It cannot turn off persistence, backups, or fail-closed auth.

Count Easy deploy steps from the host’s Easy action through opening the running site. Choosing the host happens on the page before that. The shared in-app wizard is counted separately in section 5. Describe each path with its real step count. None of the four Easy deploy paths finish after a single click.

Shared rules for every target:

- Uploaded logos and other files must survive restarts and redeploys.  
- The database must survive restarts and redeploys.  
- SQLite must not live on a network share. SQLite’s docs warn that network filesystem locking can corrupt a database ([SQLite over a network](https://www.sqlite.org/useovernet.html)). Cloud PaaS paths use managed PostgreSQL. A single VM may keep SQLite on **local disk**.  
- Ephemeral container filesystems are unfit for SignOps data.  
- First-run HTTPS may be the provider-generated hostname. A custom domain is a later step.  
- Combined monthly totals are **unknown** until a template picks sizes. Cite unit prices only.

List **Azure first** for Microsoft 365 shops. AWS, Google Cloud, and a low-cost VPS are equal planned options. Each Easy path below states the real step count.

### 3.1 Comparison

| Target | Who it suits | Easy setup, honestly | Easy deploy steps | Cited cost basis |
|---|---|---|---|---|
| **Azure** (listed first for Microsoft 365) | Orgs already in Microsoft 365 / Entra | Deploy to Azure opens a short portal form with Easy defaults | **4** | Container Apps and PostgreSQL B1ms unit prices cited in 3.2. Combined monthly total **unknown** |
| **AWS** | Orgs already on AWS | CloudFormation quick-create (“Launch Stack”) after the template is hosted on S3 | **5** | Fargate Linux/x86 unit prices cited in 3.3. RDS instance hourly price **unknown** on the fetched pricing page. Combined total **unknown** |
| **Google Cloud** | Google Workspace orgs, or anyone already on Google Cloud | Open in Cloud Shell plus a guided tutorial. A supported Google “Run on Google Cloud” button for this stack is **UNVERIFIED** | **6** | Cloud Run and Cloud SQL unit prices cited in 3.4. Combined total **unknown** |
| **VPS** (Lightsail, DigitalOcean Droplet, or any Linux VM) | Lowest monthly VM price; orgs that already have a VM | No SignOps marketplace image today. Create the VM and paste the Linux VM installer as the launch script | **6** on Lightsail | Lightsail Linux public IPv4 from **$5/mo**; DigitalOcean Basic Droplet from **$4/mo**. Combined total with backups and HTTPS extras **unknown** |

DigitalOcean App Platform’s Deploy button can launch an App Platform app from a repo. It is unfit for production SignOps (section 3.5). DigitalOcean Marketplace 1-Click launches images already in that catalog. SignOps is not in that catalog (checked 2026-12-29).

### 3.2 Azure (Microsoft 365 shops: start here)

**Easy setup story.** A public GitHub repo can expose a Deploy to Azure button that opens an ARM JSON template in the portal ([Deploy to Azure button](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deploy-to-azure-button)). That page also says the button method **does not support deploying remote Bicep files**, so the published artifact must be compiled ARM JSON (Bicep may still be the source of truth in the repo). The admin still signs in, confirms a short form, and waits. That is Easy setup, not a single silent click.

**Easy deploy path: 4 steps** (Azure subscription already exists):

1. Click **Deploy to Azure** and sign in.  
2. Confirm the Easy form (resource group and region; other values already filled) and create.  
3. Copy the setup code and HTTPS URL from deployment Outputs.  
4. Open the HTTPS URL. The shared wizard continues from there.

**Advanced setup** on the same template asks for database SKU and storage size, Container Apps size, region, custom hostname, backup retention, and whether to require IT sign-in on first run.

| Piece | Choice | Why |
|---|---|---|
| Compute | Azure Container Apps, published GHCR image, HTTPS ingress, min replicas = 1 | Matches the existing container. Keep at least one replica so Outlook add-in and signature image URLs stay reachable. |
| Database | Azure Database for PostgreSQL Flexible Server | SQLite must not live on a network share. Microsoft: do not use storage mounts for local databases such as SQLite ([App Service storage mounts](https://learn.microsoft.com/en-us/azure/app-service/configure-connect-to-azure-storage?pivots=container-linux)). Azure Container Apps persistent storage is Azure Files ([storage mounts](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts)). |
| Files | Azure Files share mounted for `/app/data/assets` and other non-database files (`install.key`, generated certs) | Uploaded logos must survive a new revision. Container Apps default storage is ephemeral ([storage mounts](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts)). |
| Secrets | Template-generated database password and one-time setup token, stored as Container Apps secrets | The admin never edits `.env`. |
| HTTPS | Container Apps ingress terminates TLS. Managed certificates for a custom domain are documented ([ingress](https://learn.microsoft.com/en-us/azure/container-apps/ingress-overview?tabs=bash), [managed certificates](https://learn.microsoft.com/en-us/azure/container-apps/custom-domains-managed-certificates)). First run may use the `*.azurecontainerapps.io` hostname. | |
| Database backups | Flexible Server automated backups. Default retention **7 days**, configurable up to **35 days**; point-in-time restore in that window ([backup and restore](https://learn.microsoft.com/en-us/azure/postgresql/backup-restore/concepts-backup-restore)). | |
| File backups | Azure Files snapshots / Azure Backup for the assets share ([snapshots](https://learn.microsoft.com/en-us/azure/storage/files/storage-snapshots-files), [Azure Files backup](https://learn.microsoft.com/en-us/azure/backup/azure-file-share-backup-overview?tabs=snapshot)). The template must turn backup on. | |

**App Service** is a workable Azure variant: Linux custom containers can persist `/home` when `WEBSITES_ENABLE_APP_SERVICE_STORAGE=true` ([custom container storage](https://learn.microsoft.com/en-us/azure/app-service/configure-custom-container?pivots=container-linux)). Prefer Container Apps because the project already used it for a live HTTPS test. Either Azure target still needs PostgreSQL.

**Cost.** Combined monthly total: **unknown**. Cited unit prices (USD, pay-as-you-go, checked 2026-12-29):

- Azure Container Apps consumption: first 180,000 vCPU-seconds, 360,000 GiB-seconds, and 2 million requests per subscription per month free; then $0.000024 per vCPU-second active, $0.000003 per GiB-second, $0.40 per million requests ([Container Apps pricing](https://azure.microsoft.com/en-us/pricing/details/container-apps/)). Always-on minimum replicas are billed; exact SignOps replica size is a template choice, so the monthly compute total is **unknown**.  
- Azure Database for PostgreSQL Flexible Server: Burstable **B1ms** (1 vCore, 2 GiB) listed at **$12.410/month** compute; Premium SSD storage **$0.115/GiB-month**; backup storage included up to 100% of provisioned server storage, then **$0.095/GiB-month** ([Flexible Server pricing](https://azure.microsoft.com/en-us/pricing/details/postgresql/flexible-server/)). Storage size for SignOps is **unknown** until the template picks a disk.  
- Azure Files and Azure Backup monthly cost for the assets share: **unknown**.

Azure requires a subscription and a payment method. Whether a given Microsoft 365 tenant already has Azure is **unknown** per customer.

**After Easy deploy:** finish the shared wizard (section 5). Custom domain DNS is an Advanced or later step.

### 3.3 AWS

**Easy setup story.** CloudFormation quick-create links open the Quick create stack page with the template URL, stack name, and non-secret parameters prefilled ([quick-create links](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/cfn-console-create-stacks-quick-create-links.html)). The `templateURL` **must** be an Amazon S3 URL. A GitHub raw URL cannot be the quick-create template URL. Publishing the Easy link therefore requires hosting the template in S3 (or an equivalent S3 URL the project controls). The admin still signs in, reviews the short form, acknowledges IAM resources if the template creates them, and chooses Create stack. That is Easy setup: one link, then a short console review.

**Easy deploy path: 5 steps** (AWS account already exists):

1. Open the Launch Stack link and sign in.  
2. Confirm stack name and region. Easy defaults fill the rest.  
3. Acknowledge IAM resources if asked, then create the stack.  
4. Copy the HTTPS URL and setup code from Outputs.  
5. Open the HTTPS URL.

**Advanced setup** asks for RDS size and storage, Fargate CPU and memory, region, custom domain and ACM certificate, RDS and EFS backup retention, and Multi-AZ if offered.

**App Runner is not the AWS target.** AWS App Runner is no longer open to new customers; AWS recommends Amazon ECS Express Mode for new customers ([availability change](https://docs.aws.amazon.com/apprunner/latest/dg/apprunner-availability-change.html)). App Runner’s filesystem is ephemeral (3 GB) and App Runner does not support stateful apps ([develop](https://docs.aws.amazon.com/apprunner/latest/dg/develop.html)).

**ECS Express Mode** can start a Fargate service with an HTTPS URL from a container image, task execution role, and infrastructure role ([Express Mode overview](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-overview.html)). The same page describes Express Mode for **stateless** web applications. SignOps needs RDS and persistent files, so the planned AWS path is a **CloudFormation template** that creates the full stack, not Express Mode alone.

| Piece | Choice | Why |
|---|---|---|
| Compute | Amazon ECS on AWS Fargate, published GHCR image (or a copy in ECR if the template requires it), desired count = 1 | Fargate task storage is ephemeral: default minimum 20 GiB, gone when the task stops ([Fargate task storage](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-task-storage.html)). |
| HTTPS | Application Load Balancer with an HTTPS listener and ACM certificate ([HTTPS listener](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/create-https-listener.html), [ECS and ALB](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/alb.html)). First run may use the load balancer DNS name. Whether that default name can present a browser-trusted certificate without a custom domain is **UNVERIFIED** on the pages fetched for this plan; the template review must confirm it. | |
| Database | Amazon RDS for PostgreSQL | SQLite on EFS is forbidden (network share + SQLite locking). RDS supports TLS to the instance ([RDS SSL/TLS](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html)). |
| Files | Amazon EFS mounted into the Fargate task for assets and other non-database files. EFS on Fargate needs platform version 1.4.0 or later ([EFS volumes](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/efs-volumes.html)). | Current SignOps stores uploaded logos on the local filesystem. An S3 asset adapter is a later product change, not required for the first AWS template. |
| Secrets | Database password and setup token in AWS Secrets Manager, injected into the task ([ECS secrets](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/secrets-envvar-secrets-manager.html)). Quick-create URLs cannot carry `NoEcho` parameters. | |
| Database backups | RDS automated backups. Console create default retention **7 days**; CLI/API default **1 day**; range **0–35 days**; 0 disables backups ([backup retention](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_WorkingWithAutomatedBackups.BackupRetention.html)). The template must set retention to at least 7. | |
| File backups | AWS Backup for EFS. Console-created file systems get automatic backups by default; CLI/API creates enable them by default only for One Zone. Default plan: daily backups, 35-day retention ([EFS backups](https://docs.aws.amazon.com/efs/latest/ug/awsbackup.html)). The template must enable backups explicitly. | |

**Cost.** Combined monthly total: **unknown**. Cited unit prices (checked 2026-12-29):

- Fargate Linux/x86, US East (N. Virginia) example on the pricing page: **$0.000011244** per vCPU-second, **$0.000001235** per GB-second memory, **$0.0000000308** per GB-second ephemeral storage above the included 20 GB ([Fargate pricing](https://aws.amazon.com/fargate/pricing/)). SignOps task size is a template choice, so monthly Fargate cost is **unknown**.  
- RDS for PostgreSQL: official pricing page confirms On-Demand billing and a free-tier offer of 750 hours on selected Single-AZ instances for new customers; the instance-hour table did not render in the fetch, so a specific `db.t4g.micro` (or other) hourly price is **unknown** here ([RDS PostgreSQL pricing](https://aws.amazon.com/rds/postgresql/pricing/)).  
- EFS Standard storage unit price: **unknown** (pricing table did not render). EFS Infrequent Access is listed at **$0.016/GB-month** on the IA feature page; SignOps assets should stay on Standard unless a later review says otherwise ([EFS pricing](https://aws.amazon.com/efs/pricing/), [EFS IA](https://aws.amazon.com/efs/features/infrequent-access/)).  
- Application Load Balancer monthly price: **unknown**.  
- ECS Express Mode has no extra fee beyond underlying resources ([Express Mode overview](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-overview.html)); that does not by itself price the full SignOps stack.

**After Easy deploy:** finish the shared wizard. Custom domain and ACM DNS validation are Advanced or later steps, subject to the HTTPS verification above.

### 3.4 Google Cloud

**Easy setup story.** Official Google Cloud docs describe **Open in Cloud Shell**: a link that opens the console, clones a permitted GitHub or Bitbucket repository, and can launch a Markdown tutorial ([Open in Cloud Shell](https://docs.cloud.google.com/shell/docs/open-in-cloud-shell), [Cloud Shell tutorials](https://docs.cloud.google.com/shell/docs/cloud-shell-tutorials/tutorials)). That starts a guided deploy. The admin still picks a project, confirms billing, and follows the tutorial, which runs a script that creates Cloud Run, Cloud SQL, persistent asset storage, secrets, and backups.

**Easy deploy path: 6 steps** (Google account already exists):

1. Click **Open in Cloud Shell** and sign in.  
2. Choose or create a project and confirm billing.  
3. Follow the Easy tutorial prompts (region; other values already chosen).  
4. Wait for the deploy script to finish.  
5. Copy the `run.app` URL and setup code.  
6. Open the HTTPS URL.

**Advanced setup** asks for Cloud SQL tier and storage, Cloud Run CPU and memory, region, custom domain (production path is a load balancer), backup retention, and min instances.

A community repository named `GoogleCloudPlatform/cloud-run-button` exists. Its README was empty when fetched on 2026-12-29, and this plan found **no** official Google Cloud product page that documents a supported “Run on Google Cloud” button for an arbitrary Cloud Run + Cloud SQL + persistent disk stack. Treat that button as **UNVERIFIED**. Do not publish it as the Google path unless a later review finds official support.

Google Cloud Marketplace **Launch** / **Deploy** applies to products listed in Marketplace ([get products](https://docs.cloud.google.com/marketplace/docs/get-products)). SignOps is not listed. Marketplace listing is out of scope for the first release.

| Piece | Choice | Why |
|---|---|---|
| Compute | Cloud Run service, published container image, min instances = 1 | Cloud Run gives each service a stable HTTPS endpoint and managed TLS ([HTTPS requests](https://docs.cloud.google.com/run/docs/triggering/https-request), [What is Cloud Run](https://docs.cloud.google.com/run/docs/overview/what-is-cloud-run)). Default scale-to-zero would cold-start signature image fetches; keep a minimum instance ([min instances](https://docs.cloud.google.com/run/docs/configuring/min-instances)). |
| Database | Cloud SQL for PostgreSQL, connected from Cloud Run ([connect from Cloud Run](https://docs.cloud.google.com/sql/docs/postgres/connect-run)) | The Cloud Run filesystem is in-memory and discarded when the instance stops ([container contract](https://docs.cloud.google.com/run/docs/container-contract)). SQLite cannot live there. |
| Files | Filestore (NFS) mounted for assets and other non-database files | Cloud Storage volume mounts use FUSE, which is not fully POSIX-compliant and has no write locking ([Cloud Storage mounts](https://docs.cloud.google.com/run/docs/configuring/services/cloud-storage-volume-mounts)). Cloud Run NFS mounts are **no-lock** ([NFS mounts](https://docs.cloud.google.com/run/docs/configuring/services/nfs-volume-mounts)), so SQLite still must not sit on Filestore. Current local asset files can live on Filestore if the template sets share permissions for the container user (Filestore defaults write to root). |
| Secrets | Secret Manager, mounted or injected into Cloud Run ([Cloud Run secrets](https://docs.cloud.google.com/run/docs/configuring/services/secrets)) | |
| HTTPS | Default `*.run.app` HTTPS URL for first run. Custom domain mapping is Preview, limited availability, and **not recommended for production**; Google recommends a global external Application Load Balancer for production custom domains ([custom domains](https://docs.cloud.google.com/run/docs/mapping-custom-domains)). | |
| Database backups | Cloud SQL automated backups. Default retained backups **7**, range **1–365** ([instance settings](https://docs.cloud.google.com/sql/docs/postgres/instance-settings)). Console creates enable backups by default; gcloud, Terraform, and the Admin API must enable them explicitly ([PITR](https://docs.cloud.google.com/sql/docs/postgres/backup-recovery/configure-pitr)). The deploy script must turn backups and PITR on. | |
| File backups | Filestore backups exist; standard backups have **no** built-in schedule ([Filestore backups](https://docs.cloud.google.com/filestore/docs/backups)). The deploy must schedule backups (enhanced backups on Zonal/Regional, or a documented scheduled job). | |

**Cost.** Combined monthly total: **unknown**. Cited unit prices (USD, checked 2026-12-29):

- Cloud Run request-based billing, default prices on the pricing page: CPU **$0.000024** per vCPU-second active, **$0.0000025** idle min instance; memory **$0.0000025** per GiB-second; requests **$0.40** per million. Instance-based billing: CPU **$0.000018** per vCPU-second, memory **$0.000002** per GiB-second ([Cloud Run pricing](https://cloud.google.com/run/pricing)). Free-tier amounts are on that page. SignOps CPU/memory is a template choice, so monthly Cloud Run cost is **unknown**.  
- Cloud SQL PostgreSQL shared-core **db-f1-micro**: **$0.0105/hour**; **db-g1-small**: **$0.035/hour**. Shared-core types are not covered by the Cloud SQL SLA. Enterprise general-purpose vCPU **$0.0413/hour**, memory **$0.007/GiB-hour**; SSD storage **$0.000232877/GiB-hour** ([Cloud SQL pricing](https://cloud.google.com/sql/pricing)). Which SKU SignOps should use is a template choice.  
- Filestore Zonal, custom performance off, us-central1 table: **$0.000342466** per GiB-hour. Zonal capacity starts at **100 GiB** ([Filestore pricing](https://cloud.google.com/filestore/pricing), [service tiers](https://docs.cloud.google.com/filestore/docs/service-tiers)). Basic HDD non-GKE minimum is 1 TiB. Filestore backup storage: **$0.000109589** per GiB-hour. Monthly Filestore cost for a 100 GiB Zonal share is **unknown** until converted for the chosen region and hours; do not invent a monthly figure here.  
- Cloud SQL backup storage price: **unknown**.  
- Load balancer cost if a production custom domain is added: **unknown**.

**After Easy deploy:** finish the shared wizard. Production custom domain needs DNS plus the load balancer path above.

### 3.5 Low-cost VPS (Lightsail and similar)

**Easy setup story, said plainly.** No VPS provider checked for this plan offers a SignOps marketplace image today. Easy setup on a VPS means: create the VM, paste the installer as the launch script, turn backups on, then open the URL. That is the fewest steps those consoles allow without a published SignOps image.

| Provider feature | What it actually does | SignOps today |
|---|---|---|
| AWS Lightsail launch script | Runs a root shell script when a Linux instance is created ([launch scripts](https://docs.aws.amazon.com/lightsail/latest/userguide/lightsail-how-to-configure-server-additional-data-shell-script.html)) | Can paste the Linux VM installer as the launch script. That is create-VM-plus-script, not a published SignOps blueprint. |
| DigitalOcean Droplet startup script (user data) | cloud-init runs user data on first boot for supported images ([user data](https://docs.digitalocean.com/products/droplets/how-to/provide-user-data/)) | Same as Lightsail: paste the installer. |
| DigitalOcean Marketplace Droplet 1-Click Apps | Pre-built Droplet images for apps **already in the catalog** ([1-Click Apps](https://docs.digitalocean.com/products/marketplace/droplet-1-click-apps/)) | SignOps is **not** in the catalog fetched 2026-12-29. A future listing would shorten this path; it does not exist now. |
| DigitalOcean App Platform Deploy button | App Platform deploy from a public repo. Button supports only Dev Databases, not Managed Databases ([Deploy button](https://docs.digitalocean.com/products/app-platform/how-to/add-deploy-do-button/)). App Platform has **no volumes**; local disk is ephemeral; SQLite is lost on redeploy ([store data](https://docs.digitalocean.com/products/app-platform/how-to/store-data/)). Dev databases have no built-in backup (prior plan citation). | **Do not ship** this button for production SignOps. |

**Persistence.** On a single VM, SQLite on the VM’s **local disk** is acceptable. The installer stores `data/` on that disk and schedules backups. Lightsail automatic snapshots keep the latest **seven** daily snapshots ([automatic snapshots](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-configuring-automatic-snapshots.html)). DigitalOcean Droplet backups can be enabled at create; weekly backups are retained four weeks and daily backups seven days ([Backups quickstart](https://docs.digitalocean.com/products/backups/getting-started/quickstart/)). The VPS docs must tell the admin to turn backups on. A lost VM without backups loses SignOps data.

**HTTPS.** Lightsail certificates attach to load balancers, CDN distributions, and container services, **not** to a bare instance ([Lightsail certificates FAQ](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-faq-certificates.html)). The VM installer should terminate HTTPS on the VM (for example with a public certificate once a DNS name points at the VM). Until DNS exists, the first URL may be `https://` with a certificate the browser does not trust, or HTTP on a locked-down evaluation host. Proposed default (section 9): allow the provider or installer hostname first; require a trusted certificate before production use with real mail. Lightsail load balancer HTTPS is optional and costs extra.

**Secrets.** The installer generates the setup token, admin secrets, and install key on the VM, writes them with restrictive permissions, and prints the setup token once. The admin never edits `.env`.

**Easy deploy path on Lightsail: 6 steps** (Lightsail account already exists):

1. Start creating a Linux instance.  
2. Choose the Easy size named in the docs (tested later; smallest plan fitness is **unknown** today).  
3. Paste the installer launch script and turn on automatic snapshots.  
4. Create the instance and wait.  
5. Copy the setup code from the documented output location and open the printed URL.  
6. Continue in the shared wizard.

DigitalOcean Droplet Easy setup is the same shape: create Droplet, paste startup script, enable backups, open the URL.

**Advanced setup** asks for plan size, region, SSH keys, custom domain, whether to put a load balancer in front, and backup schedule.

If the VM already exists, Easy setup is one documented installer command, then the wizard.

**Cost.** Combined monthly total with backups: **unknown**. Cited unit prices (checked 2026-12-29):

- Lightsail Linux/Unix with public IPv4: **$5 USD/mo** (0.5 GB memory, 20 GB SSD) up through larger bundles; load balancer **$18 USD/mo**; snapshots **$0.05 USD/GB-month** ([Lightsail pricing](https://aws.amazon.com/lightsail/pricing/)). Whether 0.5 GB is enough for SignOps is **unknown** until tested.  
- DigitalOcean Basic Droplets: **$4.00/mo** (512 MiB) and **$6.00/mo** (1 GiB). Backups: 20% of Droplet cost (weekly) or 30% (daily); snapshots **$0.06/GB per month** ([Droplet pricing](https://www.digitalocean.com/pricing/droplets)). Whether 512 MiB is enough is **unknown** until tested.

The same installer is the path for any other Linux VM the org already has.

### 3.6 What stays out of the first release

- Hosted multi-tenant SignOps (commercial decision, separate from self-host setup).  
- DigitalOcean App Platform Deploy button.  
- AWS App Runner.  
- A Google Cloud button that is not backed by official docs.  
- An S3 / Spaces / Cloud Storage asset adapter, unless a later review requires it. Current uploads stay on persistent files.

## 4. Shared persistence and backup bar

Every shipped target must meet this bar before docs call it production-ready:

1. Database survives restart and redeploy.  
2. Uploaded logos survive restart and redeploy.  
3. Automated backups are on for the database (or for the whole VM disk on the VPS path).  
4. Asset files have a backup (share snapshots, EFS backup, Filestore backup, or VM snapshot).  
5. Restore of database and assets is demonstrated once per target during that target’s phase.  
6. SQLite is used only on local VM disk, never on Azure Files, EFS, Filestore, GCS FUSE, or any other network share.

## 5. First-run in-app setup wizard

The CLI wizard stays for developers. Production first-run moves into the browser. **One wizard serves every target** in section 3. It also has Easy setup and Advanced setup.

### 5.1 When the wizard runs

- Fresh install, no admin configured: only `/setup` (and health, static files) is reachable. Everything else fails closed.  
- Deploy injects `SIGNOPS_SETUP_TOKEN` (one-time, high entropy). The first screen asks for that token. Knowing the public URL is not enough.  
- After the wizard completes, setup routes return 404. Re-opening setup requires a documented break-glass procedure (new token via the host’s secret store, not a public form).

### 5.2 Easy setup in the wizard

Easy setup is the default after unlock. It uses secure defaults and asks only what the product cannot invent.

**Easy wizard path: 5 steps**

1. **Unlock** with the setup token.  
2. **Create the first admin** with a local password (or a generated break-glass token, shown once).  
3. **Confirm the public URL.** Easy deploy already set `PUBLIC_BASE_URL` and `ALLOWED_HOSTS`. Provider-generated hostnames are allowed for first run.  
4. **Connect Microsoft 365 or Google Workspace**, or skip and use CSV. Directory connect has its own short substeps (sections 5.3 and 5.4).  
5. **Finish.** SignOps validates a live directory read when a directory was connected, locks the wizard, and opens the console. The console then prompts to switch to Microsoft or Google IT sign-in.

### 5.2a Advanced setup in the wizard

Advanced setup is a link on the Easy screens. It can set:

- SSO provider and IT sign-in app details, including requiring SSO before the console opens  
- Custom domain and HTTPS, once DNS is ready  
- Backup retention, where the host lets SignOps or the admin change it  
- Database connection, if the admin brought their own PostgreSQL  
- Directory connection details beyond the Easy script or Cloud Shell command  

Advanced setup still generates secrets on the server and still fails closed.

Secret generation (admin token, install key, Microsoft certificate private key) happens on the server. The UI never asks the admin to invent a token or run OpenSSL.

Settings today are environment variables loaded at startup. The wizard therefore needs a small persisted config store (database plus files on the data volume) **or** a documented restart. Prefer persisted config so cloud admins never open a shell. Environment variables remain the override for advanced installs.

### 5.3 Microsoft 365 connection

Requirements: least privilege stays `User.Read.All` + `GroupMember.Read.All` (application), certificate credential preferred, **no device-code flow**.

Microsoft documents device code flow as high-risk and recommends blocking it wherever possible ([Conditional Access authentication flows](https://learn.microsoft.com/en-us/entra/identity/conditional-access/concept-authentication-flows)). New Entra tenants block device code flow under security defaults from 2026-07-01 ([security defaults](https://learn.microsoft.com/en-gb/entra/fundamentals/security-defaults)). SignOps setup must use browser redirects (authorization code), never a device code.

**Recommended automation (phased):**

1. **First shippable version (proposed default):** wizard generates a PowerShell script. The admin runs it in Azure Cloud Shell or Windows PowerShell. The script uses interactive browser sign-in (`Connect-MgGraph` or equivalent), creates the customer’s own single-tenant app, uploads the certificate SignOps generated, adds only the two application permissions, and starts admin consent. The wizard then asks for nothing except “I’ve run the script” and validates.  
2. **Later, only after a security review:** in-app “Connect Microsoft 365” that redirects the admin to Entra, creates the same customer-owned app, and discards the short-lived delegated token.

Creating an app registration through Graph requires an existing client. Least-privileged create permission is `AppRegistration.Create`; higher privileges include `Application.ReadWrite.All` ([Create application](https://learn.microsoft.com/en-us/graph/api/application-post-applications?view=graph-rest-1.0)). `Application.ReadWrite.All` can manage credentials and act as other apps ([permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference)). An in-app flow must not keep a long-lived Graph write grant on the SignOps server.

Admin consent for Microsoft Graph application permissions needs a Global Administrator or Privileged Role Administrator ([grant admin consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent?pivots=ms-powershell)). The wizard must say that in one sentence and fail closed if consent is missing.

Keep a separate app for IT sign-in (OIDC only) and a third for the Outlook add-in, as today.

No SignOps-owned multi-tenant bootstrap app in the first releases (section 9). Customers own their directory credentials.

### 5.4 Google Workspace connection

Reuse the existing keyless design:

1. Wizard shows the Cloud Shell command with values filled in.  
2. Admin assigns the read-only custom role and pastes the domain-wide delegation entry (`gmail.settings.basic` only when push is enabled).  
3. Wizard validates directory read, then optional Gmail preview on one user.

Do not add a Google key file to Easy setup. Key files stay in Advanced setup docs.

### 5.5 Plain-English errors (examples)

| Situation | Message the admin should see |
|---|---|
| Wrong setup token | “That setup code is not valid. Copy it from the deploy output for your host (Azure Outputs, CloudFormation Outputs, Cloud Shell, or the VM installer).” |
| Consent not granted | “Microsoft 365 has not approved SignOps yet. Sign in as a Global Administrator and accept the two read-only permissions.” |
| Certificate missing | “SignOps cannot prove its identity to Microsoft 365. Run the connection script again.” |
| Google customer ID missing | “Enter the Customer ID from Google Admin → Account → Account settings.” |
| Database unreachable | “SignOps cannot reach its database. Wait a minute and retry. If this continues, open the database status page for your host.” |

Never show raw exception text, tokens, or connection strings.

## 6. Plain-English quick start (docs)

Replace the README “Quick start” for new customers with a short page:

**Choose where to run SignOps → Easy setup → sign in → connect Microsoft 365 or Google Workspace.**

Outline:

1. Before you start: Microsoft 365 or Google Workspace admin account; an account on the chosen host.  
2. Choose Azure, AWS, Google Cloud, or a VPS. Azure is listed first for Microsoft 365 shops. Easy setup is preselected.  
3. Follow that host’s Easy steps (4 on Azure, 5 on AWS, 6 on Google Cloud, 6 on Lightsail). Screenshot placeholders per target.  
4. Copy the setup code from the deploy output.  
5. Open SignOps and finish Easy setup in the wizard (5 steps).  
6. Connect the directory and sync people.

Say plainly on the VPS page that no provider currently offers a SignOps marketplace image, and that Easy setup is create-the-VM plus paste-the-installer.

**Advanced setup** in the docs covers:

- Per-host Advanced deploy choices (size, region, domain, backups)  
- Docker Compose, local Python, manual `.env`  
- Linux VM installer details  
- Certificate rotation, PostgreSQL migration, reverse proxies  
- Current [`docs/setup.md`](../setup.md), [`docs/self-hosted-setup.md`](../self-hosted-setup.md), and [`.env.example`](../../.env.example) reference material  

Troubleshooting for Easy setup should start with on-screen wizard errors, not `curl`.

## 7. Security model (pre-build threat model)

This section is the input to the required pre-build security review. Fail closed everywhere. Each cloud template and the VM installer needs its own pre-build review before that phase starts.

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
| Deploy templates and scripts | Attacker publishes a look-alike button or launch script | Buttons and script URLs point only at artifacts in this public repo (ARM JSON, CloudFormation on the project’s S3 URL, Cloud Shell tutorial, installer). Pin to a release tag, not a moving branch, once published. |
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
| Public HTTPS | Console exposed | IT sign-in required for production; IP restriction optional later. Signature images stay public because mail clients must fetch them. |
| Backups | Backup contains secrets and personal data | Treat backup stores as production data; document who can restore. |
| SQLite on a network share | Corruption / lock failures | Forbidden on Azure Files, EFS, Filestore, and GCS FUSE. |
| Ephemeral disk | Data loss on redeploy | Forbidden for database and assets. |
| Fail closed | Misconfig opens the console | Keep today’s rule: no token and no SSO → 503. Wizard incomplete → setup only. |
| Launch script | Script fetched over HTTP or from a mutable URL | HTTPS only; pin to a release tag. |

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
| 0 | This plan; resolved and remaining decisions in section 9; pre-build security review of sections 5–7 | Review only | Plan merged; remaining decisions accepted or explicitly deferred |
| 1 | Plain-English quick start with Easy and Advanced setup; “Choose where to run SignOps”; screenshot placeholders | Low | A reader with no Linux/Docker knowledge can follow each Easy path on paper, including the stated step counts; Advanced docs still cover Compose and `.env`; VPS copy states that no SignOps marketplace image exists yet |
| 2 | Linux VM installer with Easy defaults (backs the VPS option) | **High (infra, secrets)** Pre-build review required | Easy installer on a fresh supported VM yields SignOps with persistent local `data/`, printed setup token, and a scheduled backup; Advanced flags exist for size, domain, and backup schedule; still no `.env` editing |
| 3 | In-app wizard with Easy and Advanced modes: setup token, first admin, secret generation, lockdown. Shared by every target | **High (auth, secrets)** Pre-build review required | Easy wizard is 5 steps; Advanced can set SSO, domain, and backups; fresh deploy cannot be claimed without the token; after setup, `/setup` is gone; fail-closed rules still hold; pytest covers token reuse, lockdown, and secret non-disclosure |
| 4 | Azure template with Easy and Advanced parameters: Container Apps, PostgreSQL, Azure Files, secrets, backups, HTTPS | **High (infra, secrets)** Pre-build review required | Easy Deploy to Azure is 4 steps and yields an HTTPS URL; Advanced exposes size, region, domain, and retention; restart and redeploy keep database and logos; backup restore demonstrated once; SQLite is not on Azure Files |
| 5 | AWS CloudFormation with Easy and Advanced parameters: ECS Fargate, ALB HTTPS, RDS PostgreSQL, EFS, Secrets Manager, backups; template hosted on S3 for Launch Stack | **High (infra, secrets)** Pre-build review required | Easy Launch Stack is 5 steps and yields a working URL; Advanced exposes size, region, domain, and retention; persistence and backup restore demonstrated; SQLite is not on EFS; App Runner is not used |
| 6 | Google Cloud Shell tutorial with Easy and Advanced prompts: Cloud Run, Cloud SQL PostgreSQL, Filestore (or reviewed equivalent), Secret Manager, backups, min instances = 1 | **High (infra, secrets)** Pre-build review required | Easy Cloud Shell path is 6 steps and yields an HTTPS `run.app` URL; Advanced exposes size, region, domain, and retention; persistence and backup restore demonstrated; SQLite is not on Filestore or GCS FUSE |
| 7 | VPS Easy docs for Lightsail and DigitalOcean Droplet, using the phase 2 installer | **High (infra)** Pre-build review required | Easy Lightsail path is 6 steps; docs show paste-the-installer as the real path; backups enabled; no claim of a Marketplace image that does not exist |
| 8 | Guided Microsoft 365 connect (script first) + validation | **High (permissions)** Pre-build review required | Admin with consent rights can connect without device code or OpenSSL; granted rights are only the two read permissions; missing consent fails with a plain-English error |
| 9 | Guided Google connect using the existing keyless script | **High (permissions)** Pre-build review required | Wizard validates directory read; DWD paste remains explicit; no key file on the easy path |

Do not start phases 2–9 until phase 0 review is done. Phase 1 docs can proceed in parallel with that review if they describe the planned paths and do not claim the buttons already exist.

Out of scope for this plan: hosted multi-tenant SignOps, UI visual redesign, Outlook add-in client coverage.

## 9. Decisions

### 9.1 Resolved by this revision (2026-12-29)

1. **Azure subscription as the only default ask.** Resolved: Azure remains the first listed path for Microsoft 365 shops. AWS, Google Cloud, and a VPS are planned as equal options.  
2. **Google-first orgs.** Resolved: they can choose Google Cloud or a VPS (or Azure if they prefer). They are not required to create an Azure subscription.  
7. **Other hosts.** Resolved: plan AWS CloudFormation, Google Cloud Shell deploy, and VPS launch scripts. Each host offers Easy setup and Advanced setup. Do not ship DigitalOcean App Platform for production SignOps. Other PaaS buttons are outside this revision unless a later plan shows they meet section 4.

The owner also clarified that the bar is very easy and non-technical, with honest step counts. A literal single click is optional.

### 9.2 Remaining open decisions (proposed defaults)

3. **Microsoft connect v1.** Proposed default: **script first** (generated PowerShell / Cloud Shell). In-app app registration waits for a later security review.  
4. **First URL.** Proposed default: **allow the provider-generated HTTPS hostname** for first run (`*.azurecontainerapps.io`, load balancer DNS, `*.run.app`, or the VM address). Custom domain is a later wizard step.  
5. **First admin.** Proposed default: **local admin for first run**, then prompt to switch to Microsoft or Google IT sign-in.  
6. **Publisher app.** Proposed default: **no SignOps-owned multi-tenant app for now.** Customers keep their own directory credentials.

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
- https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/cfn-console-create-stacks-quick-create-links.html  
- https://docs.aws.amazon.com/apprunner/latest/dg/apprunner-availability-change.html  
- https://docs.aws.amazon.com/apprunner/latest/dg/develop.html  
- https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-overview.html  
- https://docs.aws.amazon.com/AmazonECS/latest/developerguide/efs-volumes.html  
- https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-task-storage.html  
- https://docs.aws.amazon.com/AmazonECS/latest/developerguide/alb.html  
- https://docs.aws.amazon.com/AmazonECS/latest/developerguide/secrets-envvar-secrets-manager.html  
- https://docs.aws.amazon.com/elasticloadbalancing/latest/application/create-https-listener.html  
- https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_WorkingWithAutomatedBackups.BackupRetention.html  
- https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html  
- https://docs.aws.amazon.com/efs/latest/ug/awsbackup.html  
- https://aws.amazon.com/fargate/pricing/  
- https://aws.amazon.com/rds/postgresql/pricing/  
- https://aws.amazon.com/efs/pricing/  
- https://aws.amazon.com/efs/features/infrequent-access/  
- https://docs.cloud.google.com/shell/docs/open-in-cloud-shell  
- https://docs.cloud.google.com/shell/docs/cloud-shell-tutorials/tutorials  
- https://github.com/GoogleCloudPlatform/cloud-run-button  
- https://docs.cloud.google.com/marketplace/docs/get-products  
- https://docs.cloud.google.com/run/docs/overview/what-is-cloud-run  
- https://docs.cloud.google.com/run/docs/triggering/https-request  
- https://docs.cloud.google.com/run/docs/container-contract  
- https://docs.cloud.google.com/run/docs/configuring/min-instances  
- https://docs.cloud.google.com/run/docs/mapping-custom-domains  
- https://docs.cloud.google.com/run/docs/configuring/services/nfs-volume-mounts  
- https://docs.cloud.google.com/run/docs/configuring/services/cloud-storage-volume-mounts  
- https://docs.cloud.google.com/run/docs/configuring/services/secrets  
- https://docs.cloud.google.com/sql/docs/postgres/connect-run  
- https://docs.cloud.google.com/sql/docs/postgres/instance-settings  
- https://docs.cloud.google.com/sql/docs/postgres/backup-recovery/configure-pitr  
- https://cloud.google.com/run/pricing  
- https://cloud.google.com/sql/pricing  
- https://cloud.google.com/filestore/pricing  
- https://docs.cloud.google.com/filestore/docs/service-tiers  
- https://docs.cloud.google.com/filestore/docs/backups  
- https://docs.aws.amazon.com/lightsail/latest/userguide/lightsail-how-to-configure-server-additional-data-shell-script.html  
- https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-configuring-automatic-snapshots.html  
- https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-faq-certificates.html  
- https://aws.amazon.com/lightsail/pricing/  
- https://docs.digitalocean.com/products/droplets/how-to/provide-user-data/  
- https://docs.digitalocean.com/products/marketplace/droplet-1-click-apps/  
- https://docs.digitalocean.com/products/app-platform/how-to/add-deploy-do-button/  
- https://docs.digitalocean.com/products/app-platform/how-to/store-data/  
- https://docs.digitalocean.com/products/backups/getting-started/quickstart/  
- https://www.digitalocean.com/pricing/droplets  
- https://learn.microsoft.com/en-us/entra/identity/conditional-access/concept-authentication-flows  
- https://learn.microsoft.com/en-gb/entra/fundamentals/security-defaults  
- https://learn.microsoft.com/en-us/graph/api/application-post-applications?view=graph-rest-1.0  
- https://learn.microsoft.com/en-us/graph/permissions-reference  
- https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent?pivots=ms-powershell  
