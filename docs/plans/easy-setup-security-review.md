# Easy setup: Phase 0 pre-build security review

**Status:** required pre-build review. Planning only. No wizard, template, installer, or connect flow in this document is shipped.  
**Date:** 2026-12-29.  
**Inputs:** [`easy-setup.md`](easy-setup.md) sections 5–7 and 9, current fail-closed auth in `app/auth.py` and `app/sso.py`, current Microsoft 365 and Google guides.

This review is the gate before phases 2–9. A later implementation that weakens an invariant below needs a new review.

> **Phase 6 (v0.6.0) pointer:** auth threat model for removing the shared admin token and first-admin password is in [`docs/security/phase6-signin-only-prebuild-review.md`](../security/phase6-signin-only-prebuild-review.md). Invariants here that assume `SIGNOPS_ADMIN_TOKEN` / `SIGNOPS_SETUP_TOKEN` / local admin password remain historical for pre–v0.6.0 Easy setup planning.

Customer-facing copy must say **licensed users**.

## 1. Scope

In scope:

- Shared in-app first-run wizard: setup token, first admin, lockdown, secret generation and storage, local admin then IT sign-in.
- Per-host Easy and Advanced deploy: Azure, AWS, Google Cloud, and the Linux VM installer used for a VPS.
- Microsoft 365 and Google Workspace connect flows.

Out of scope: hosted multi-tenant SignOps, visual redesign, Outlook add-in client coverage, and any in-app Microsoft app-registration redirect (that waits for a later review).

## 2. Current baseline that must not regress

Today:

- Management routes fail closed (HTTP 503) until `SIGNOPS_ADMIN_TOKEN` is at least 24 characters, or IT sign-in is configured.
- The admin token is compared in constant time and sent as `Authorization: Bearer`, not as a cookie.
- IT sign-in uses authorization code with PKCE. Device code is not used.
- Microsoft directory sync is application `User.Read.All` and `GroupMember.Read.All` only.
- Google directory uses a read-only custom role. Gmail push uses domain-wide delegation for exactly `gmail.settings.basic`.
- Signature images under `/assets/` are public because mail clients must fetch them. The console is not.
- Compose binds `127.0.0.1:8742` by default.

Easy setup must keep these rules. A public cloud URL does not create an open console.

## 3. Shared invariants

These apply to every later phase.

1. **Fail closed.** No setup token, no admin, or incomplete wizard means only `/setup`, health, and static files answer. Every other management route stays closed.
2. **Knowing the URL is not enough.** First-run unlock needs the one-time setup token.
3. **Secrets are generated on the server.** The admin never invents a token and never runs OpenSSL on the Easy path.
4. **Secrets never appear in logs, health, HTML, query strings, or support bundles.**
5. **Persistence.** Database and uploaded logos survive restart and redeploy. SQLite is allowed only on local VM disk.
6. **Backups on.** Database (or whole-VM) backups and asset backups are enabled before docs call a target production-ready.
7. **HTTPS for production.** First run may use a provider hostname. Production use with real mail needs a trusted certificate.
8. **Least privilege.** Directory connect asks only for the scopes already documented. Broader Graph or Google rights are a defect.
9. **No device code.** Microsoft setup and sign-in use a browser redirect.
10. **Pin published artifacts.** Buttons, templates, tutorials, and installers point at a release tag over HTTPS.
11. **Advanced cannot disable safety.** Advanced setup may change size, region, domain, and retention. It cannot turn off persistence, backups, fail-closed auth, or secret generation.

## 4. First-run wizard

### 4.1 Assets

- `SIGNOPS_SETUP_TOKEN` (one-time)
- First local admin password or generated break-glass token
- Admin token, install key, Microsoft certificate private key
- Persisted wizard config
- Directory data for licensed users

### 4.2 Threats, mitigations, invariants

| Threat | Mitigation | Invariant |
|---|---|---|
| Stranger opens the public URL and becomes admin | Setup token required; high entropy; constant-time compare; rate limit; token not logged | First visitor cannot finish setup without the token |
| Setup token in a query string, access log, or screenshot of the address bar | Token submitted in a POST body only | Token never appears in a URL |
| Token reused after setup | Single use; setup routes return 404 after completion | A used token cannot reopen setup |
| Token leaked from deploy Outputs | Outputs show the token once to the deploying admin; docs say store it in a password manager; rotate by writing a new token in the host secret store | Break-glass needs host secret access, not a public form |
| Weak first-admin password | Minimum length; hashed at rest with a modern password hash; never stored or logged in clear text | Local admin password is not recoverable from the database |
| Break-glass token shown and then lost in the browser history | Show once; copy control; never put it in a query string | Token is not written to localStorage |
| Wizard left half-finished | Incomplete state keeps the console closed | Partial setup cannot serve directory data |
| Setup reopened after go-live | Routes 404; re-enable only with a new token from the host secret store | Public `/setup` is gone after finish |
| Secrets generated in the browser | Generate on the server; store in the platform secret store or `0600` files | Browser never holds the Microsoft private key |
| Config only in process environment | Persist wizard config so cloud admins never open a shell; environment variables remain an Advanced override | Restart does not drop the first admin or public URL |
| Local admin remains the only production login | After finish, prompt to switch to Microsoft or Google IT sign-in; production docs require that switch before real-mail rollout | Local admin is for first run, not the long-term production login |
| SSO misconfigured and console opens | Incomplete `SSO_PROVIDERS` still fails closed (today’s 503 rule) | Bad SSO config does not fall back to an open console |
| CSRF on wizard POST | Same-site cookie or setup-token header; no cookie-only admin session for the token path | A third-party page cannot complete setup |
| Error pages leak internals | Plain-English errors only | No stack traces, tokens, or connection strings |

### 4.3 Required tests

- Fresh deploy: `/setup` asks for the token; `/api/employees` and other management routes stay closed.
- Wrong token, short token, and missing token are rejected. Compare is constant time.
- Token in a query string is ignored or rejected.
- Rate limit trips after repeated failures.
- Successful setup consumes the token. Reuse fails.
- After finish, `/setup` returns 404.
- Health and HTML never contain the setup token, admin token, password hash, or private key.
- Incomplete wizard cannot sync a directory or export signatures.
- Local admin can sign in after finish. After IT sign-in is enabled, the local password path follows the documented break-glass rule.
- Restart keeps wizard config.
- Advanced mode cannot skip the setup token or turn off fail-closed auth.

## 5. Azure template

Easy path: Deploy to Azure, confirm the short form, copy Outputs, open the HTTPS URL.

### 5.1 Threats, mitigations, invariants

| Threat | Mitigation | Invariant |
|---|---|---|
| Look-alike Deploy to Azure button | Button URL uses this repo’s compiled ARM JSON, pinned to a release tag | Docs never point at a third-party template |
| Remote Bicep via the button | Publish compiled ARM JSON. The button method does not deploy remote Bicep | The published artifact is ARM JSON |
| SQLite on Azure Files | PostgreSQL Flexible Server for the database. Azure Files only for non-database files | SQLite is not on a network share |
| Ephemeral Container Apps disk | Mount Azure Files for assets, `install.key`, and generated certs. Min replicas = 1 | Redeploy keeps logos and keys |
| Secrets in template parameters or Outputs besides the one-time setup token | Generate database password and setup token in the deployment; store as Container Apps secrets | Admin never types a database password on Easy setup |
| Public console with only a local password | HTTPS ingress on. Prompt for IT sign-in after first run | Production rollout requires IT sign-in |
| Backups left at platform defaults that disable protection | Template sets Flexible Server backup retention to at least 7 days and turns on Azure Files snapshots or Azure Backup | A new Easy deploy has backups on |
| Over-broad managed identity | Identity can read its own secrets and the data share. No subscription-wide Owner | Runtime identity cannot rewrite the template or other resource groups |
| Custom domain before DNS is ready | Easy setup uses `*.azurecontainerapps.io`. Custom domain is Advanced or later | First run does not depend on customer DNS |

### 5.2 Required tests

- Easy deploy yields an HTTPS URL and a setup token in Outputs.
- Restart and new revision keep database rows and uploaded logos.
- SQLite file is not placed on Azure Files.
- Backup restore of database and assets demonstrated once.
- Template identity cannot list unrelated subscriptions’ secrets.
- Health endpoint returns no secrets.

## 6. AWS template

Easy path: CloudFormation Launch Stack from an S3 template URL, confirm, create, copy Outputs, open the URL.

### 6.1 Threats, mitigations, invariants

| Threat | Mitigation | Invariant |
|---|---|---|
| Template hosted on a mutable GitHub raw URL | Quick-create `templateURL` must be an S3 URL the project controls, pinned to a release object | A branch push cannot silently change a published Launch Stack link |
| App Runner or Express Mode used for a stateful app | Do not use App Runner. Do not use Express Mode alone. CloudFormation creates ECS Fargate, RDS, EFS, and the load balancer | Database and files are not on ephemeral task disk |
| SQLite on EFS | RDS PostgreSQL. EFS only for assets and non-database files | SQLite is not on EFS |
| Quick-create URL carrying `NoEcho` secrets | Generate secrets in the stack; store in Secrets Manager; inject into the task | Launch URL contains no passwords |
| IAM acknowledgement skipped or role too wide | Task role reads its secrets and mounts EFS. No `*` on IAM, S3, or RDS | Compromised task cannot create admin users in the account |
| Load balancer DNS name without a trusted certificate | **Open risk:** whether the default ALB name can present a browser-trusted certificate is UNVERIFIED. Template review must confirm, or Easy docs must say the first URL is for setup only | Production mail use requires a trusted certificate |
| RDS backups left at CLI default of 1 day, or 0 | Template sets retention to at least 7 | Backups cannot be off after Easy deploy |
| EFS backups not enabled on CLI/API create | Template enables AWS Backup for EFS explicitly | Asset share is in a backup plan |
| Public RDS or EFS | Database and file system stay in private subnets; security groups allow only the task and required AWS services | Internet cannot open a database connection |

### 6.2 Required tests

- Launch Stack from the published S3 URL creates the full stack.
- Persistence and backup restore demonstrated once.
- SQLite is not on EFS.
- Task role denied `iam:*` and public RDS access.
- Setup token appears in Outputs once and not in the template body.
- HTTPS behaviour of the first URL is recorded in the template review.

## 7. Google Cloud deploy

Easy path: Open in Cloud Shell, pick a project, follow the Easy tutorial, copy the `run.app` URL and setup code, open the URL. A supported “Run on Google Cloud” button is UNVERIFIED and must not be published unless a later review finds official support.

### 7.1 Threats, mitigations, invariants

| Threat | Mitigation | Invariant |
|---|---|---|
| Tutorial or script from a moving branch | Cloud Shell clones a release tag over HTTPS | Published tutorial is pinned |
| Cloud Run in-memory disk used for data | Cloud SQL for PostgreSQL. Filestore (or a reviewed equivalent) for assets | SQLite is not on Cloud Run disk, GCS FUSE, or Filestore |
| Filestore writable only by root | Set share permissions for the container user | App can write assets without running as root |
| Scale to zero drops signature image fetches | Min instances = 1 | Image URLs stay reachable |
| Cloud SQL backups left off on gcloud/API create | Deploy script enables backups and PITR | New Easy deploy has database backups |
| Filestore backups have no built-in schedule | Deploy schedules backups | Asset share has a backup schedule |
| Runtime service account with Owner or Token Creator on unrelated accounts | Dedicated runtime identity. No project Owner. Token Creator only on `signops-sync` when Google connect is enabled | Runtime identity cannot administer the project |
| Custom domain via Preview mapping | Production custom domain uses the load balancer path Google recommends | Easy first run uses `*.run.app` |
| Marketplace listing implied | SignOps is not in Marketplace. Do not claim a Marketplace Launch button | Docs match what exists |

### 7.2 Required tests

- Easy Cloud Shell path yields an HTTPS `run.app` URL and a setup token.
- Restart and new revision keep database rows and logos.
- SQLite is not on Filestore or GCS FUSE.
- Backup restore demonstrated once.
- Runtime service account cannot create keys or grant itself Owner.
- Tutorial fails closed if billing or required APIs are missing.

## 8. Linux VM installer (VPS)

Easy path: create the VM, paste the installer as the launch script, turn backups on, open the printed URL. No SignOps marketplace image exists today.

### 8.1 Threats, mitigations, invariants

| Threat | Mitigation | Invariant |
|---|---|---|
| Launch script fetched over HTTP or from `main` | HTTPS only; pin to a release tag; document the exact URL | A branch push cannot change a running Easy install’s script source after publish |
| Installer runs as root and leaves world-readable secrets | Create a dedicated service user; secrets `0600`; data directory owned by that user | Other local users cannot read the admin token or private keys |
| SQLite on a network volume | Store `data/` on the VM local disk | Database file is local |
| No backups | Docs and installer require snapshots or provider backups on | Easy VPS path does not finish with backups off |
| Console on HTTP on the public internet | Installer prefers HTTPS. Until a trusted certificate exists, first URL is evaluation-only | Production mail use requires a trusted certificate |
| Setup token printed to a world-readable cloud-init log | Print once to a root-only file and the documented output location; redact from world-readable logs where the platform allows | Unprivileged users cannot read the token from disk |
| SSH left open to the world with password auth | Docs tell the admin to use the provider’s key login and restrict SSH | Installer does not enable password SSH |
| Unattended installer pulls unsigned packages | Pin SignOps image or release; verify checksums | Installer does not `curl \| bash` from an unpinned URL |

### 8.2 Required tests

- Fresh supported VM: installer yields SignOps, local `data/`, printed setup token, scheduled backup.
- Reboot keeps data.
- Secret files are `0600` and owned by the service user.
- Installer refuses HTTP script URLs and unpinned refs.
- Advanced flags can set domain and backup schedule without disabling backups.

## 9. Microsoft 365 connect

First shippable version: wizard generates a PowerShell script. The admin runs it on their own computer with a browser sign-in. Azure Cloud Shell is refused because it falls back to a device code. In-app app registration waits for a later review.

### 9.1 Threats, mitigations, invariants

| Threat | Mitigation | Invariant |
|---|---|---|
| Device-code phishing | Forbidden in setup, scripts, and docs | No device code anywhere in SignOps setup |
| Script requests `Mail.*`, `Directory.ReadWrite`, or `Application.ReadWrite.All` on the running app | Script adds only `User.Read.All` and `GroupMember.Read.All` | Running SignOps app has only the two read permissions |
| Private key uploaded or shown | SignOps generates the certificate on the server; script uploads the public cert only | Private key never leaves the SignOps host |
| Admin consent skipped | Wizard validates a live directory read and fails closed if consent is missing | Sync does not start without consent |
| Script run by a user who cannot consent | Docs say a Global Administrator or Privileged Role Administrator must grant consent | Failure message is plain English |
| SignOps-owned multi-tenant bootstrap app | Not in the first releases. Customer owns the app | No SignOps vendor credential in the customer tenant |
| Later in-app connect keeps a Graph write refresh token | Out of scope until a separate review. If built later: short-lived delegated token, discarded after app creation | Running server does not keep Graph write rights |
| IT sign-in app mixed with directory app | Keep a separate sign-in app with `openid` and `profile` only | Sign-in app has no Graph application permission |

### 9.2 Required tests

- Generated script contains the two read permissions and no mail or write permissions.
- Script uses interactive browser sign-in, not device code.
- Wizard rejects a connection when consent is missing.
- Private key path stays on the server; API never returns the key.
- Docs and UI never mention device code as an option.

## 10. Google Workspace connect

Reuse the existing keyless design. Easy path shows a Cloud Shell command with values filled in. Key files stay in Advanced docs.

### 10.1 Threats, mitigations, invariants

| Threat | Mitigation | Invariant |
|---|---|---|
| Key file on the Easy path | Easy setup is keyless | Easy docs never ask for a JSON key |
| Runtime identity is the default compute service account | Dedicated runtime identity; script warns on default accounts | Default compute account is not the SignOps runtime |
| Token Creator granted to people or the whole project | Token Creator on `signops-sync` only, for the runtime identity only | Extra Token Creator grants are a setup failure |
| Domain-wide delegation broader than `gmail.settings.basic` | Wizard shows that one scope and nothing else | Delegation paste is exactly that scope |
| Wizard hides the power of Token Creator + delegation | Keep the current warning: that grant can reach Gmail settings for every user in the domain | Easy copy still states the risk in one short paragraph |
| `my_customer` used as customer ID | Require the real customer ID | Directory read uses the customer ID |
| Delegation left in place when SignOps is unused | Docs say delete the delegation entry when not in use | Turn-off steps stay in the Google guide |

### 10.2 Required tests

- Easy wizard path never asks for a key file.
- Validation fails if the custom role is missing or the customer ID is wrong.
- Gmail push preview still requires the delegation scope.
- Status and health never print tokens or key material.

## 11. Cross-cutting risks that stay open

These are accepted only as tracked risks. They must be closed or explicitly accepted before the matching phase ships.

1. **AWS first-URL certificate.** Trusted HTTPS on the load balancer DNS name is UNVERIFIED. Close this in the AWS template review.
2. **VPS first URL.** Until DNS and a trusted certificate exist, the first URL may be untrusted HTTPS or locked-down HTTP. Production mail use must wait.
3. **Local admin before IT sign-in.** A shared local password is weaker than per-person IT sign-in. The console must prompt for the switch, and production docs must require it.
4. **Public signature images.** `/assets/` stays public. Uploads remain type-checked and size-capped. The console stays authenticated.
5. **Backups contain secrets and personal data.** Backup stores are production data. Docs must say who can restore.
6. **Deploy Outputs show the setup token.** Anyone who can read the deployment history can read the token until it is used. Use it promptly; rotate if the Outputs were shared.
7. **Google “Run on Google Cloud” button.** UNVERIFIED. Do not publish it as the Google path.
8. **Look-alike buttons.** Pin artifacts. Docs show the official repository URL.
9. **Smallest VPS size.** Whether 0.5 GB RAM is enough is unknown until tested. Do not document an untested size as the Easy default.
10. **Persisted wizard config.** Today’s settings load from the environment at startup. The wizard needs a persisted store or a documented restart. Prefer persisted config. A restart-only design is an open risk for cloud admins.

## 12. Review outcome

Phase 0 review is complete as a pre-build document. Implementation of phases 2–9 must not start until this review is accepted. Each high-risk phase still needs its own pre-build check against the invariants above, and a post-build review with the required tests.

No product behaviour changes in this document.
