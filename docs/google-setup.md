# Connect SignOps to Google Workspace

**Start here if SignOps is not running yet:** [Getting started](getting-started.md). Docker Compose is an Advanced option. The Easy path shows the Cloud Shell command in the in-app wizard.

About 10 minutes, done once by a Google Workspace **super admin**. You run one script in
Google Cloud Shell and make one paste in the Google Admin console. No passwords or keys are
shared with anyone, and by default no key file is created at all.

In plain language:

1. **Cloud Shell** is a terminal inside the Google Cloud website.
2. The script creates a SignOps robot account in **your** Google Cloud project.
3. You give that account read-only directory access.
4. If you want Gmail signature push, you paste one permission. That permission is powerful. Read [Protect the signing permission](#protect-the-signing-permission) before you paste it.
5. Do not create a key file unless keyless setup is impossible.

> **Status (2026-10-21):** SignOps reads the keyless credentials described here from slice
> **2g** on (`GOOGLE_AUTH_MODE=keyless`, see [Step 4](#step-4-connect-signops)). Keyless has
> unit tests but has **not yet been run end to end in a real tenant**. The
> [key file option](#key-file-option-only-if-keyless-is-not-possible) remains as a fallback.

## What SignOps gets, and why

SignOps uses one service account in your own Google Cloud project, `signops-sync`. It holds
exactly these permissions and nothing else:

| Permission | Granted where | What SignOps does with it |
|---|---|---|
| Custom admin role **SignOps Directory Read**: Users › Read, Groups › Read, Organizational Units › Read | Admin console, assigned to `signops-sync` for the entire organization | Reads names, titles, departments, phones, groups and OUs to fill in signatures and pick templates. No create, update or delete. |
| Domain-wide delegation for exactly `https://www.googleapis.com/auth/gmail.settings.basic` | Admin console → Domain-wide delegation | Sets the signature on each licensed user's primary Gmail address. SignOps calls nothing else. What the scope itself allows is wider, see [What the Gmail scope allows](#what-the-gmail-scope-allows). |
| **Service Account Token Creator** on `signops-sync` only | Google Cloud, on that one service account | Lets the server SignOps runs on ask Google to sign short-lived (1 hour) tokens for `signops-sync`, instead of storing a private key. Granted to that server's identity only, never to people. **Whoever holds it can get a `gmail.settings.basic` token for any user in your domain**, not only licensed users: domain-wide delegation scopes limit what data can be reached, not which users ([Google](https://knowledge.workspace.google.com/admin/apps/domain-wide-delegation-best-practices)). See [Protect the signing permission](#protect-the-signing-permission). |
| No project roles | Google Cloud | `signops-sync` cannot create, read or change anything in Google Cloud. |

The script also turns on four APIs in the project: Admin SDK API (directory reads), Gmail API
(signatures), IAM API (creating and checking `signops-sync`) and IAM Service Account Credentials
API (keyless signing). If your workload identity pool is in the SignOps project, it also turns
on the Security Token Service API.

### What the Gmail scope allows

Google describes `gmail.settings.basic` as "See, edit, create, or change your email settings and
filters in Gmail" ([Gmail API scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)).
For any mailbox it is used on, it:

- **cannot** read, send or delete messages; those need other scopes
  ([Gmail API scopes](https://developers.google.com/workspace/gmail/api/auth/scopes));
- **cannot** add forwarding addresses or turn on automatic forwarding; those need
  `gmail.settings.sharing`
  ([forwardingAddresses.create](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings.forwardingAddresses/create),
  [updateAutoForwarding](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings/updateAutoForwarding));
- **can** change signatures, and also create filters that act on incoming mail (add or remove
  labels, for example hiding it from the inbox by removing `INBOX`, or forward it)
  ([filters.create](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings.filters/create),
  [Filter](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings.filters)),
  turn the vacation auto-reply on or off
  ([updateVacation](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings/updateVacation))
  and change IMAP and POP settings
  ([updateImap](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings/updateImap)).

Google lets a filter forward only to addresses that are verified, or in your own domain, its
subdomains or domain aliases ([Manage email forwarding](https://developers.google.com/workspace/gmail/api/guides/forwarding_settings)).
Whether a same-domain address must first be added with `gmail.settings.sharing` before a filter
can use it is **not confirmed**; treat in-domain filter forwarding as possible.
So a filter created with this scope can forward to any address the user has already
verified, including external ones; creating a new forwarding address needs
`gmail.settings.sharing`, which SignOps never requests.

SignOps only ever reads the primary send-as address and patches its signature. There is no
narrower Google scope for signatures, so protect who can use this one (next section).

### Protect the signing permission

Token Creator on `signops-sync`, plus the delegation entry, is what lets the SignOps server act on
Gmail settings. Anyone or anything that holds it can do the same for **every user in your
domain**, including admins and people SignOps never manages.

- Keep Token Creator on `signops-sync` to the one runtime identity. Do not grant
  `roles/iam.serviceAccountTokenCreator` (or Owner/Editor) on the SignOps project to people or
  other workloads; the script warns about extra grants it can see. Do not use a default compute
  service account as the runtime identity (the script warns about that too).
- Turn on Cloud Audit Logs **Data Access** logs for IAM in the SignOps project, so every token
  signed for `signops-sync` is logged with the caller. They are off by default
  ([Audit logs for service accounts](https://cloud.google.com/iam/docs/audit-logging/examples-service-accounts)).
  Review them, and the delegation entry in the Admin console, regularly.
- When SignOps is not in use (paused, between pilots, uninstalled), delete the `signops-sync`
  delegation entry. Directory sync keeps working without it; only signature pushes stop.

## Step 1: Pick the identity your SignOps server runs as

Keyless means the SignOps server proves who it is with an identity it already has, and Google
signs tokens for `signops-sync` on its behalf. Pick the row that matches where SignOps runs:

| SignOps runs on | Runtime identity | What you pass to the script |
|---|---|---|
| Google Cloud (Compute Engine, Cloud Run, GKE) | A dedicated service account attached to the VM or service, e.g. `signops-runtime`, with no roles | `serviceAccount:signops-runtime@PROJECT.iam.gserviceaccount.com` |
| Microsoft Azure | The VM's managed identity, through [Workload Identity Federation](https://cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds) | `principal://iam.googleapis.com/projects/NUMBER/locations/global/workloadIdentityPools/POOL/subject/SUBJECT` |
| AWS | The instance's IAM role, through [Workload Identity Federation](https://cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds) | `principalSet://.../attribute.aws_role/ROLE` (per your attribute mapping) |
| Kubernetes or another OIDC provider | Its OIDC identity, through [Workload Identity Federation](https://cloud.google.com/iam/docs/workload-identity-federation-with-kubernetes) | `principal://...` |
| Your own server with none of the above | Use the [key file option](#key-file-option-only-if-keyless-is-not-possible) | |

Keep the runtime identity separate from `signops-sync`, and do not use a default service
account (`PROJECT_NUMBER-compute@developer.gserviceaccount.com` or
`PROJECT_ID@appspot.gserviceaccount.com`): every VM or app running as it could then sign for
SignOps. The script warns if you pass one. It refuses people, groups,
domains and "everyone" as the runtime identity, and it refuses a pool-wide `principalSet`
unless you explicitly allow it.

Create the workload identity pool in a project inside your own organization (the SignOps
project is a good place). New organizations only allow identities from your own organization by
default, which is what you want.

## Step 2: Run the script in Cloud Shell

1. Sign in to <https://console.cloud.google.com> as a super admin and open **Cloud Shell**.
2. Get the script from your SignOps copy (`scripts/google-setup.sh`), then preview the changes:

   ```bash
   bash google-setup.sh --project YOUR-SIGNOPS-PROJECT \
     --runtime-principal 'serviceAccount:signops-runtime@YOUR-SIGNOPS-PROJECT.iam.gserviceaccount.com' \
     --dry-run
   ```

3. Run the same command without `--dry-run`. Add `--create-project --organization ORG_ID` if
   the project does not exist yet. Use a project only for SignOps.

The script is safe to re-run. It skips anything already done, warns if `signops-sync` has any
project role or if other principals can sign for it, and never creates keys, changes
organization policies or prints tokens. If any Google call fails, it stops before making the
changes that depend on it, and it never waits at a hidden gcloud prompt.

## Step 3: Two short steps in the Admin console

The script prints both with your values filled in.

**Custom admin role** (skip if you used `--admin-oauth-client`, see below):

1. Open <https://admin.google.com/ac/roles> → **Create new role**, name it `SignOps Directory Read`.
2. In the privileges list select only **Users › Read**, **Groups › Read** and
   **Organizational Units › Read**. Nothing else.
3. Save, then **Assign service accounts** → paste the `signops-sync` email → assign to the
   entire organization.

**Domain-wide delegation, the one paste:**

1. Open <https://admin.google.com/ac/owl/domainwidedelegation> → **Add new**.
2. **Client ID:** the number the script printed.
3. **OAuth scopes:** `https://www.googleapis.com/auth/gmail.settings.basic` and nothing else.
4. **Authorize.** Changes can take up to 24 hours. If multi-party approval is on, a second super
   admin approves.

Google has no API for adding delegation entries, so this paste stays manual.

*Optional:* `--admin-oauth-client client.json` lets the script create and assign the admin role
through the Admin SDK instead of the console. It needs an OAuth client (Desktop app) that you
create in the SignOps project first, signs you in once for the role-management scope, and
revokes that sign-in when it ends. That sign-in uses Application Default Credentials, so it
**replaces any ADC sign-in already saved in that Cloud Shell, and the revoke removes it**; sign
in again afterwards if you used ADC there for something else. For a single organization the
console steps above are quicker.

## Step 4: Connect SignOps

**Keyless (recommended):**

```bash
GOOGLE_AUTH_MODE=keyless
GOOGLE_SERVICE_ACCOUNT_EMAIL=signops-sync@PROJECT.iam.gserviceaccount.com
GOOGLE_CUSTOMER_ID=C0xxxxxxx
# Only with Workload Identity Federation (Azure, AWS, Kubernetes, other OIDC):
# GOOGLE_APPLICATION_CREDENTIALS=/etc/signops/google-wif.json
```

- **On Google Cloud** leave `GOOGLE_APPLICATION_CREDENTIALS` unset: SignOps asks the metadata
  server for the attached runtime service account's token. Nothing else is needed.
- **With Workload Identity Federation**, point `GOOGLE_APPLICATION_CREDENTIALS` at the
  credential configuration file Google gives you. It holds no private key and does not need to
  be kept secret, but it tells SignOps where to get tokens, so SignOps refuses it unless it is
  owned by root or the SignOps user and not writable by anyone else. It must be a workload
  identity pool configuration that uses Google's STS endpoint and reads its token from a file or
  from the cloud metadata endpoint (169.254.169.254). Configurations that run a program are
  refused unless you set `GOOGLE_WIF_ALLOW_EXECUTABLE=true` (google-auth additionally needs
  `GOOGLE_EXTERNAL_ACCOUNT_ALLOW_EXECUTABLES=1`). A file-sourced token (Kubernetes) must live
  under one of the directories in `GOOGLE_WIF_TOKEN_DIRS` (default `/var/run/secrets,/run/secrets`)
  and is read with the same checks; SignOps' own key files, `.env` and the WIF file itself are
  always refused. The configuration may not contain keys SignOps does not know (for example
  `client_secret`), a symlink, or more than 64 KB. With `service_account_impersonation_url`, the
  impersonated account must be a different service account than `signops-sync`. X.509 certificate sources are not supported
  yet. Service account keys and gcloud user logins are never used in keyless mode.
- SignOps uses one account for both jobs. Directory reads get `signops-sync`'s own token from
  the IAM Credentials API (`generateAccessToken`, the four read-only directory scopes). For each
  mailbox, Gmail push has Google sign a JWT for `signops-sync` (`signJwt`, `sub` = that user,
  only `gmail.settings.basic`) and exchanges it for a token. If Google refuses either call,
  SignOps stops with a setup error naming the Token Creator grant and the IAM Service Account
  Credentials API.

**Customer ID:** set `GOOGLE_CUSTOMER_ID` to your real Workspace customer ID (it starts with `C`,
for example `C0xxxxxxx`), not `my_customer`. SignOps reads the directory as `signops-sync`
itself, and the `my_customer` shortcut only works for a signed-in admin. The script prints the ID
at the end when it can read it; otherwise find it in the Admin console under **Account › Account
settings**.

## Key file option (only if keyless is not possible)

> **Warning:** a key file is a long-lived password for `signops-sync`. Anyone who copies it can
> read your directory and, for **every user in your domain** (not only licensed users), change
> Gmail signatures, filters, the vacation auto-reply and IMAP/POP settings until the key is
> deleted.
> Google recommends avoiding keys for domain-wide delegation. Use this only when the SignOps
> server has no identity Google can trust.

New Google Cloud organizations block key creation by default, with the organization policy
`iam.managed.disableServiceAccountKeyCreation` (older organizations may use
`iam.disableServiceAccountKeyCreation`). Keep it on for the organization and make an exception for
the SignOps project only:

1. An admin with **Organization Policy Administrator** checks which constraint is enforced:

   ```bash
   gcloud org-policies describe iam.managed.disableServiceAccountKeyCreation --project=YOUR-SIGNOPS-PROJECT --effective
   gcloud org-policies describe iam.disableServiceAccountKeyCreation --project=YOUR-SIGNOPS-PROJECT --effective
   ```

2. Override the enforced one **on the project only**. Never change it at the organization level.

   ```yaml
   # key-exception.yaml
   name: projects/YOUR-SIGNOPS-PROJECT/policies/iam.managed.disableServiceAccountKeyCreation
   spec:
     rules:
       - enforce: false
   ```

   ```bash
   gcloud org-policies set-policy key-exception.yaml
   ```

   It can take up to 15 minutes to apply.
3. Create one key, straight onto the SignOps host, readable only by the SignOps service user:

   ```bash
   umask 077
   gcloud iam service-accounts keys create /etc/signops/signops-sync.json \
     --iam-account=signops-sync@YOUR-SIGNOPS-PROJECT.iam.gserviceaccount.com
   ```

4. Remove the exception straight away so no one can create more keys. Delete the one you
   created in step 2 (if you made an exception for both constraints, delete both):

   ```bash
   gcloud org-policies delete iam.managed.disableServiceAccountKeyCreation --project=YOUR-SIGNOPS-PROJECT
   gcloud org-policies delete iam.disableServiceAccountKeyCreation --project=YOUR-SIGNOPS-PROJECT  # legacy constraint
   ```

   Then check that both report enforced again with the `describe ... --effective` commands from
   step 1.

5. Point SignOps at the file: `GOOGLE_AUTH_MODE=key_file` and
   `GOOGLE_SERVICE_ACCOUNT_KEY_FILE=/etc/signops/signops-sync.json`
   (see [`self-hosted-setup.md`](self-hosted-setup.md) section 2.5). Never commit it, email it or
   paste it into a ticket.

**Rotate and delete keys:**

- SignOps recommends rotating at least every 90 days, and at once if the file may have been copied: re-add the
  project exception, create the new key, switch SignOps to it, check a directory sync and a
  Gmail preview, then delete the old key and remove the exception.
- List and delete keys:

  ```bash
  gcloud iam service-accounts keys list --iam-account=signops-sync@YOUR-SIGNOPS-PROJECT.iam.gserviceaccount.com --managed-by=user
  gcloud iam service-accounts keys delete KEY_ID --iam-account=signops-sync@YOUR-SIGNOPS-PROJECT.iam.gserviceaccount.com
  ```

- When you move to keyless, delete every user-managed key on `signops-sync`.

## How to turn it off

- Stop signature changes at once: delete the `signops-sync` client in
  <https://admin.google.com/ac/owl/domainwidedelegation>. Do this whenever SignOps is not in
  use; it also removes the domain-wide Gmail settings access described above.
- Stop directory reads: remove the `SignOps Directory Read` assignment in
  <https://admin.google.com/ac/roles>.
- Cut off the server: remove the Token Creator grant from `signops-sync` (or delete any key).
- Remove everything: delete the SignOps Cloud project.

## Server-side legal notice (Phase 3b, optional)

Gmail signature push covers compose in Gmail. Mail from phones, CRMs, or a deleted signature can
still leave without the legal notice. Slice **3b** closes that gap with Google Admin **Content
compliance** and/or **Append footer**, using the same per-org dedup marker as Microsoft 365
slice 3a.

**SignOps needs zero extra Google Workspace permissions for this.** There is no Admin API to write
footers; SignOps only generates the sanitized HTML, plain-text fallback, and a Markdown runbook.
IT pastes them under Apps → Google Workspace → Gmail → Compliance.

1. Set `SERVER_RULE_ENABLED=true` and restart (same flag as the Microsoft 365 panel).
2. Open **Deploy & rollout** → **Server-side notice** → **Google Workspace** (`/#serverRuleGoogle`).
3. Generate the org marker if it is missing (shared with Microsoft 365).
4. Preview the Append footer HTML and plain text; copy the dedup marker ("Not contains text").
5. Download the Markdown runbook and follow Content compliance (preferred, with Body → Not
   contains text on the marker) or Append footer (OU-scoped alternative).
6. Start on a pilot OU of 10–20 licensed users; allow up to 24 hours for Gmail Compliance changes.

Design: [`phase3-server-side.md`](phase3-server-side.md) section 6b. Runbook detail:
[`self-hosted-setup.md`](self-hosted-setup.md) section 7b.

Background, research and sources for reviewers: [`google-keyless-design.md`](google-keyless-design.md).
