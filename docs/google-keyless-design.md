# Google Workspace: keyless setup design and research (2026-10-21)

Requirement (Darren, 2026-10-21): "make sure this process is as simple as possible for customers
while also being secure". Customers self-host; hosted multi-tenant comes later.

Customer guide: [`google-setup.md`](google-setup.md). Script: [`../scripts/google-setup.sh`](../scripts/google-setup.sh).

Only official Google sources are cited. Anything not confirmed by one is marked **UNVERIFIED**.

## What we learned setting up the test tenant

- Worked as planned: Cloud project; Admin SDK API and Gmail API; service account `signops-sync`
  with no project roles; custom admin role "SignOps Directory Read" with only Users Read, Groups
  Read and Organizational Units Read (the current Admin console shows console and API privileges
  in one list) assigned to the service account for the entire organization; a domain-wide
  delegation (DWD) entry for the service account's client ID with exactly
  `https://www.googleapis.com/auth/gmail.settings.basic`.
- Friction: new organizations enforce `iam.managed.disableServiceAccountKeyCreation`, so a key
  needs an Organization Policy Administrator to override the policy on the project. That is
  slow for customers and weakens a good default.

## Decision

1. **Recommended path is keyless.** The SignOps server's own identity (attached service account
   on Google Cloud, or Workload Identity Federation elsewhere) holds
   `roles/iam.serviceAccountTokenCreator` on `signops-sync` only. SignOps builds the JWT
   assertion and has Google sign it with IAM Credentials `signJwt`, then exchanges it at the
   OAuth token endpoint. No private key exists outside Google.
2. **One service account** (`signops-sync`) holds both the directory role and the Gmail DWD
   entry. With keys, two accounts limited the blast radius of one leaked key. Keyless, the same
   runtime identity would hold Token Creator on both accounts, so a second account adds setup
   without reducing what a compromised server can do. The existing two-account option in
   `self-hosted-setup.md` stays valid for key-file installs.
3. **One script, one paste.** `scripts/google-setup.sh` does all the Cloud steps. The DWD entry is
   pasted in the Admin console because Google has no API for it. The admin role is created in
   the console by default (2 minutes), or through the Admin SDK if the admin supplies an OAuth
   client.
4. **Key file stays as a fallback**, with a project-only policy exception that is removed right
   after the key is created, and rotation and deletion steps.
5. **Code support is a separate slice (2g)**, not this PR. See "Code plan" for why. Implemented
   in 2g; see "As built in 2g" below for where the code differs from the plan.

## Research findings

### 1a. Keyless domain-wide delegation: verified

| Finding | Source |
|---|---|
| Google says keys are not needed for DWD: authenticate as the service account with an attached service account or Workload Identity Federation, build a JWT with `sub` = the user, sign it with `signJwt`, and pass it to the OAuth token endpoint. | [IAM: Best practices for managing service account keys, "Avoid using service account keys for domain-wide delegation"](https://cloud.google.com/iam/docs/best-practices-for-managing-service-account-keys) |
| Workspace's own guidance: avoid service account keys for DWD and use `signJwt`; host DWD service accounts in dedicated projects; grant only essential scopes. | [Domain-wide delegation best practices](https://knowledge.workspace.google.com/admin/apps/domain-wide-delegation-best-practices) |
| `signJwt` endpoint: `POST https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/SA:signJwt` with `{"payload": "<claims JSON>"}`; for Google APIs `exp` must be at most 1 hour ahead; needs the IAM and Service Account Credentials APIs enabled; caller needs Token Creator on the target; caller and target usually cannot be the same account ("self-impersonation"). | [Create short-lived credentials for a service account](https://cloud.google.com/iam/docs/create-short-lived-credentials-direct) |
| The Service Account Credentials API does not add `exp` automatically; the caller must set it. | [Migrating to the Service Account Credentials API](https://cloud.google.com/iam/docs/migrating-to-credentials-api) |
| The JWT-bearer grant at `https://oauth2.googleapis.com/token` and the DWD admin steps. | [Using OAuth 2.0 for Server to Server Applications](https://developers.google.com/identity/protocols/oauth2/service-account) |
| `roles/iam.serviceAccountTokenCreator` contains `iam.serviceAccounts.signJwt` (plus `getAccessToken`, `getOpenIdToken`, `signBlob`, `implicitDelegation`). `roles/iam.workloadIdentityUser` contains only `getAccessToken` and `getOpenIdToken`, so it is **not** enough for DWD. | [Roles for service account authentication](https://cloud.google.com/iam/docs/service-account-permissions) |
| Directory reads (role assigned to the service account, no DWD) need only an access token for the service account itself: `generateAccessToken` with the four `admin.directory.*.readonly` scopes. Same Token Creator grant. | [Create short-lived credentials for a service account](https://cloud.google.com/iam/docs/create-short-lived-credentials-direct) |

**Libraries (google-auth for Python, docs version 2.62.0):**

- `google.auth.impersonated_credentials.Credentials(source_credentials, target_principal, target_scopes, subject=...)`
  supports DWD directly. Its source shows that with `subject` set it builds the claims
  (`iss` = target service account, `sub`, `scope`, `aud` = `https://oauth2.googleapis.com/token`,
  `iat`, `exp` = +3600), calls `signJwt` with the source credentials, then does the JWT-bearer
  grant. DWD is refused outside the `googleapis.com` universe.
  [Module docs](https://googleapis.dev/python/google-auth/latest/reference/google.auth.impersonated_credentials.html),
  [source](https://googleapis.dev/python/google-auth/latest/_modules/google/auth/impersonated_credentials.html).
  **Pitfall seen in that source:** `_make_copy()` (used by `with_scopes()` and
  `with_quota_project()`) does not copy `subject`, so a copied credential silently loses the
  impersonated user. Build a new credential per user instead of copying.
  The first google-auth version with `subject` is **UNVERIFIED**; pin a current version.
- `google.oauth2.service_account.Credentials(signer, service_account_email, token_uri, scopes, subject=...)`
  accepts any `google.auth.crypt.Signer`, and `google.auth.iam.Signer(request, credentials, service_account_email)`
  signs through IAM `signBlob`.
  [service_account](https://googleapis.dev/python/google-auth/latest/reference/google.oauth2.service_account.html),
  [iam](https://googleapis.dev/python/google-auth/latest/reference/google.auth.iam.html).
  Combining the two for DWD is plausible from the documented constructors but no Google page
  shows it: **UNVERIFIED**. It also uses `signBlob` rather than the `signJwt` Google recommends,
  so we do not plan to use it.

**Runtime identities:**

| Where SignOps runs | Identity | Status |
|---|---|---|
| Google Cloud | Attached service account (a separate `signops-runtime`, not `signops-sync`, to avoid self-impersonation), via Application Default Credentials / metadata server | Verified pattern ([best practices](https://cloud.google.com/iam/docs/best-practices-for-managing-service-account-keys), [short-lived credentials](https://cloud.google.com/iam/docs/create-short-lived-credentials-direct)) |
| Azure VM (managed identity), AWS | Workload Identity Federation; the credential configuration file "doesn't contain a private key and doesn't need to be kept confidential" | Verified ([WIF with AWS or Azure VMs](https://cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds)) |
| Kubernetes, other OIDC | Workload Identity Federation | Verified as a WIF option ([WIF overview](https://cloud.google.com/iam/docs/workload-identity-federation)) |
| On-premises with certificates | WIF with X.509 certificates is listed in Google's WIF guides | **UNVERIFIED** for SignOps (not researched in depth; google-auth support not checked) |
| Nothing above | Key file | Fallback |

- WIF offers direct resource access (grant roles to the federated principal) or service account
  impersonation ([WIF overview](https://cloud.google.com/iam/docs/workload-identity-federation)).
  Our design grants Token Creator on `signops-sync` directly to the federated `principal://` or
  `principalSet://` and calls `signJwt` with the federated token. Google's standard WIF
  impersonation already calls the same IAM Credentials API (`generateAccessToken`) with a
  federated token, but no page we found states `signJwt` with a federated token explicitly:
  **UNVERIFIED until tested in a tenant.** If it fails, the documented fallback is a two-hop chain
  (federated principal → `signops-runtime` via WIF impersonation → Token Creator on
  `signops-sync`).
- Default domain-restricted sharing in new organizations allows service accounts and workload
  identity pools in projects of the same organization, so these grants work as long as the pool
  and runtime service account live in the customer's organization
  ([Domain-restricted sharing](https://cloud.google.com/organization-policy/restrict-domains)).

**Key creation policy:** organizations created on or after 2024-05-03 enforce key creation and
upload blocks by default ([Secure-by-default organizations](https://cloud.google.com/resource-manager/docs/secure-by-default-organizations),
[key best practices](https://cloud.google.com/iam/docs/best-practices-for-managing-service-account-keys)).
Both `constraints/iam.managed.disableServiceAccountKeyCreation` and the legacy
`constraints/iam.disableServiceAccountKeyCreation` exist
([constraints list](https://cloud.google.com/organization-policy/reference/org-policy-constraints)).
Google recommends keeping the block at the organization root and exempting only projects that
cannot use an alternative. Setting `orgpolicy.policy.set` is not in Owner or Editor. A project
policy with `rules: [{enforce: false}]` overrides a boolean constraint and can take up to 15
minutes ([Create organization policies](https://cloud.google.com/organization-policy/create-organization-policies)).
The exact YAML for the *managed* constraint has not been run by us: **UNVERIFIED in a tenant**
(tonight's override was done in the console).

### 1b. What can be scripted from Cloud Shell

| Step | Scriptable? | How / source |
|---|---|---|
| Create project | Yes | `gcloud projects create` (opt-in `--create-project`) |
| Enable Admin SDK, Gmail, IAM and IAM Credentials APIs | Yes | `gcloud services enable`; the IAM and IAM Credentials APIs are both needed for `signJwt` ([short-lived credentials](https://cloud.google.com/iam/docs/create-short-lived-credentials-direct)). The IAM API is not on by default in new projects ([Services enabled by default](https://cloud.google.com/service-usage/docs/enabled-service#default)), and `gcloud iam service-accounts` needs it. The script runs gcloud with `CLOUDSDK_CORE_DISABLE_PROMPTS=1` so a missing API fails instead of waiting at a hidden "enable and retry?" prompt |
| Create `signops-sync` with no roles | Yes | `gcloud iam service-accounts create` |
| Token Creator on `signops-sync` for the runtime principal only | Yes | `gcloud iam service-accounts add-iam-policy-binding SA --member=... --role=roles/iam.serviceAccountTokenCreator` ([short-lived credentials](https://cloud.google.com/iam/docs/create-short-lived-credentials-direct)) |
| Create the custom admin role and assign it to the service account | Yes via Admin SDK, but not with Cloud Shell's default credentials | `roles.insert` and `roleAssignments.insert` require `https://www.googleapis.com/auth/admin.directory.rolemanagement` ([roles.insert](https://developers.google.com/workspace/admin/directory/reference/rest/v1/roles/insert), [roleAssignments.insert](https://developers.google.com/workspace/admin/directory/reference/rest/v1/roleAssignments/insert)); `assignedTo` is the service account's IAM `uniqueId`, `scopeType` `CUSTOMER` ([Manage roles](https://developers.google.com/workspace/admin/directory/v1/guides/manage-roles), [RoleAssignment](https://developers.google.com/workspace/admin/directory/reference/rest/v1/roleAssignments)). gcloud's default scopes are only openid, userinfo.email, cloud-platform and sqlservice.login; scopes outside Google Cloud need your own OAuth client via `--client-id-file` ([gcloud auth application-default login](https://cloud.google.com/sdk/gcloud/reference/auth/application-default/login)). So the script automates it only with `--admin-oauth-client`; otherwise it prints the console steps. Running that flow in Cloud Shell end to end: **UNVERIFIED**. Required OAuth client type (Desktop app): **UNVERIFIED**. |
| Privilege names | Looked up at run time | Names `USERS_RETRIEVE`, `GROUPS_RETRIEVE`, `ORGANIZATION_UNITS_RETRIEVE` come from non-Google documentation: **UNVERIFIED**. The script reads them from `privileges.list` ([privileges.list](https://developers.google.com/workspace/admin/directory/reference/rest/v1/privileges/list)) and stops if any is missing; it also refuses to reuse an existing role whose privileges are not exactly these three. |
| Add the DWD client entry | **No** | Google documents only the Admin console flow (super admin; multi-party approval may apply; up to 24 hours) ([Control API access with domain-wide delegation](https://knowledge.workspace.google.com/admin/apps/control-api-access-with-domain-wide-delegation)). No public API was found; this is a documented absence, not a statement from Google that none exists. The script prints the client ID, the one scope and the deep link `https://admin.google.com/ac/owl/domainwidedelegation` (link taken from that help page). |
| Read the Workspace customer ID for `GOOGLE_CUSTOMER_ID` | Yes, read-only, best effort | The script finds the Cloud organization that owns the project (`gcloud projects get-ancestors`) and reads `gcloud organizations describe ORG --format='value(owner.directoryCustomerId)'`. Google documents the organization's owner as "The G Suite / Workspace customer id used in the Directory API" ([Organization resource, v3](https://docs.cloud.google.com/resource-manager/reference/rest/v3/organizations); in v1 it is `owner.directoryCustomerId`). That gcloud returns this field under that name, and that the value matches Admin console › Account › Account settings › Customer ID, is **UNVERIFIED on a real tenant**. The script therefore prints where the value came from and asks the admin to confirm it against the Admin console; if it can't read a well-formed ID, it prints only the Admin console path. |

## Code plan (slice 2g, follow-up PR)

Not in this PR because it adds a new auth dependency and a credential-file trust boundary, touches
both Google adapters, and should get its own code review.

- Settings: `GOOGLE_AUTH_MODE=key_file|keyless` (default `key_file` while a key file is set, so
  current installs do not change) and `GOOGLE_SERVICE_ACCOUNT_EMAIL`. Names are proposals until 2g.
- Get the runtime access token with google-auth `google.auth.default()` (metadata server on Google
  Cloud, WIF credential file elsewhere), scope `cloud-platform`.
- Keep the existing httpx code for everything else: SignOps builds the claims itself (as today),
  calls `signJwt` on the fixed IAM Credentials host, and exchanges the result at the fixed token
  URL. This keeps the current retry, deadline, error-code and "no secrets in logs" behavior and
  the existing mocked-HTTP tests. Directory reads use `generateAccessToken` (no `sub`).
- Validate the WIF credential file before use, as google-auth warns that it does not validate
  external credential configurations: type `external_account`, Google STS token URL only, no
  executable sources unless explicitly enabled, file writable only by root/the SignOps user.
- Errors: 403 from `signJwt` → `config_error` naming Token Creator and the IAM Credentials API;
  existing `dwd_not_authorized` mapping unchanged.
- Tests: claims (`iss`, `sub` only for Gmail, exact scopes, `aud`, `exp` ≤ 1 hour), no key file
  read in keyless mode, fixed endpoints, failure mapping, nothing secret in logs or responses.

### As built in 2g

- Settings as proposed: `GOOGLE_AUTH_MODE=keyless|key_file` and `GOOGLE_SERVICE_ACCOUNT_EMAIL`,
  plus `GOOGLE_APPLICATION_CREDENTIALS` (WIF file) and `GOOGLE_WIF_ALLOW_EXECUTABLE`. Unset mode
  means `key_file` only when a key file is set; keyless is never inferred, not even from
  `GOOGLE_SERVICE_ACCOUNT_EMAIL`. An unknown mode fails closed.
- **Deviation: no `google.auth.default()`.** It would also accept gcloud's user login file
  (`~/.config/gcloud/application_default_credentials.json`) and any credential type in
  `GOOGLE_APPLICATION_CREDENTIALS`, including service account keys. SignOps takes the runtime
  identity from exactly two places: a validated `external_account` file in
  `GOOGLE_APPLICATION_CREDENTIALS`, or the metadata server (`compute_engine.Credentials`) when
  it is unset. The WIF credentials are built with the matching google-auth class from the
  validated dict, not `load_credentials_from_file`: for external accounts that function also
  refreshes and calls Cloud Resource Manager to find a project ID at load time.
- WIF validation, beyond the plan: audience must be a workload identity pool (workforce pools
  refused); `universe_domain` must be googleapis.com; `credential_source` URLs (`url`,
  `region_url`, `imdsv2_session_token_url`) only on the cloud metadata address 169.254.169.254
  (or AWS's IPv6 `fd00:ec2::254`); AWS `regional_cred_verification_url` must be the
  `sts.{region}.amazonaws.com` template; `service_account_impersonation_url` (the two-hop
  fallback) must be an IAM Credentials `generateAccessToken` URL; X.509 certificate sources are
  refused for now. File: regular file, owned by root or the SignOps user, not group/other
  writable (it may be world readable, as Google says it holds no secret).
- Review hardening (code review, PR #11): the WIF file is opened once with `O_NOFOLLOW|O_NONBLOCK`,
  checked with `fstat` on that handle (regular file, owner, not group/other writable) and read
  up to 64 KB from the same handle; only known keys are accepted at the top level and in
  `credential_source`/`format`/`executable`/`service_account_impersonation`; the audience must
  match `^//iam\.googleapis\.com/projects/\d+/locations/global/workloadIdentityPools/[a-z0-9-]{4,32}/providers/[a-z0-9-]{4,32}$`
  (pool and provider IDs per Google's 4-32 character format, stricter than `[^/]+`); the
  impersonation target must be a strict service account address other than
  `GOOGLE_SERVICE_ACCOUNT_EMAIL`; `credential_source.file` must resolve inside
  `GOOGLE_WIF_TOKEN_DIRS` and never to SignOps' key files, `.env` or the WIF file, and SignOps
  reads it itself at every refresh (custom subject token supplier) with the same safe open. The
  path is resolved before the check because Kubernetes projected tokens are symlinks into a
  `..data` directory; `O_NOFOLLOW` then applies to the resolved file. JWT `iat` is 30 s in the
  past and `exp` = `iat` + 3600; the Gmail `sub` must be a valid address (never empty); an
  `expireTime` without a zone is read as UTC.
- Follow-ups after #11: after opening the token file, SignOps checks the real path of the open
  descriptor (`/proc/self/fd/N`) against `GOOGLE_WIF_TOKEN_DIRS` and the protected files again,
  so a directory swapped for a symlink between resolving and opening is refused (macOS uses
  `fcntl(F_GETPATH)`; elsewhere SignOps resolves the path again and accepts it only if it names
  the opened inode, then checks that location, which catches a swap left in place but not one
  undone before the check). Pool and provider IDs
  starting with `gcp-` are refused: "The prefix `gcp-` is reserved and can't be used in a pool
  or provider ID" ([Manage workload identity pools and providers](https://docs.cloud.google.com/iam/docs/manage-workload-identity-pools-providers)).
- Keyless uses one account (`GOOGLE_SERVICE_ACCOUNT_EMAIL`) for directory and push, per
  decision 2; `GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE` is ignored (with a status warning).
- With `GOOGLE_ADMIN_SUBJECT` set, keyless directory reads use `signJwt` with that admin as
  `sub` (DWD), since `generateAccessToken` cannot impersonate a user.
- Not done in 2g: refusing Gmail tokens for users outside the synced in-scope list, and the
  custom IAM role with only `signJwt` + `getAccessToken` (both still open below).
- google-auth 2.62.0 and requests 2.34.2 pinned (requests is google-auth's HTTP transport for
  the runtime token only; all IAM Credentials, token and API calls stay on httpx).

## Open risks

- **Domain-wide reach of the signing permission.** Token Creator on `signops-sync` (or a key for
  it) lets the holder mint a `gmail.settings.basic` token for **any user in the domain**, not
  only licensed SignOps users: "OAuth scopes don't restrict which users the service account can
  impersonate" ([DWD best practices](https://knowledge.workspace.google.com/admin/apps/domain-wide-delegation-best-practices)).
  That scope also covers filters (including forwarding to verified or in-domain addresses), the
  vacation responder and IMAP/POP, not just signatures
  ([Gmail API scopes](https://developers.google.com/workspace/gmail/api/auth/scopes),
  [filters.create](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings.filters/create),
  [updateVacation](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings/updateVacation),
  [updateImap](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings/updateImap)).
  It cannot read or send mail, add forwarding addresses or turn on auto-forwarding
  (`gmail.settings.sharing`). Mitigations, in the customer guide: Token Creator for the single
  runtime identity only (script refuses people, groups and pool-wide sets, and warns about
  default compute service accounts and other grants it can see); turn on IAM Data Access audit
  logs so every token signed for `signops-sync` is logged with its caller (off by default,
  [audit logs for service accounts](https://cloud.google.com/iam/docs/audit-logging/examples-service-accounts));
  delete the DWD entry whenever Gmail push is not in use. A 2g option worth evaluating: SignOps
  refuses to request a Gmail token for users outside its synced, in-scope list (defense in depth
  against a SignOps bug, not against a stolen runtime identity).

- Keyless is implemented (2g) and unit tested with mocked IAM Credentials, STS and token
  endpoints, but not yet tested end to end in a tenant (especially `signJwt` with a federated
  token). The test tenant currently uses the key-file path.
- Token Creator also allows `getAccessToken`, `getOpenIdToken`, `signBlob` and `implicitDelegation`. A custom IAM
  role with only `iam.serviceAccounts.signJwt` and `iam.serviceAccounts.getAccessToken` would be
  tighter; consider it in 2g.
- Anyone who can change IAM on the SignOps project could grant themselves Token Creator. Keep the
  project dedicated to SignOps with few owners; the script warns about extra grants it can see.
- The script's strict role check may reject a role created in the console if the console adds
  extra privilege names for the same three selections (UNVERIFIED); it stops rather than assign a
  broader role.
