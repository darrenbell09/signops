# Troubleshooting

Each item has three parts: what you see, what it means, and what to do.

Start with the page you were on. You do not need `curl` for the common cases.

Start with the host you chose in [Getting started](getting-started.md). Docker Compose is an [Advanced](advanced.md) option.

## The setup code is not accepted

**What you see.** Setup says the code is not valid, or asks you to enter the setup code first.

**What it means.** SignOps needs the one-time setup code from the deploy output. Knowing the web address is not enough.

**What to do.** Copy the setup code from Azure Outputs, CloudFormation Outputs, Cloud Shell, or the VM installer output. On a VPS, open browser SSH and run `sudo cat /root/signops-setup-code`. Paste it with no extra spaces. If setup already finished, `/setup` is closed.

## Microsoft 365 has not approved SignOps

**What you see.** Setup or **Directory → Connect** says Microsoft 365 has not approved SignOps yet.

**What it means.** The two read-only permissions are not consented.

**What to do.** Sign in as a Global Administrator or Privileged Role Administrator and accept the two read-only permissions (`User.Read.All` and `GroupMember.Read.All`). Stay on the Connect page and validate again. Overview shows Connected only after validate succeeds.

## Directory connect goes in circles

**What you see.** Overview or Setup says **Connect directory**, but you land on a page with Sync disabled and no way to enter Tenant ID / Client ID — or Prepare keeps asking you to start over.

**What it means.** Older builds linked Connect to Directory sync without a connect form. On a serverless host with SQLite under `/tmp`, the Microsoft certificate and database also disappear between requests, so Prepare can never finish.

**What to do.**

1. Open **Setup → Connect directory** (`/#connect`). Choose a provider, prepare the Microsoft script (or Google Cloud Shell command), save the IDs, then **Validate**. Do not return to Overview until validate succeeds.
2. If Connect says the host is ephemeral or serverless: set `DATABASE_URL` to PostgreSQL (or SQLite on a mounted volume), mount persistent storage for the Microsoft certificate, and set `M365_TENANT_ID`, `M365_CLIENT_ID`, and `M365_CLIENT_CERT_PATH` (or the Google keyless variables). See [self-hosted-setup.md](self-hosted-setup.md).
3. CSV import on **Employees** still works without a directory connection.

## SignOps will not start

**What you see.** `docker compose up -d` fails, or the browser cannot open `http://127.0.0.1:8742`.

**What it means.** Docker is not running, the download failed, or SignOps cannot write its data folder.

**What to do.**

1. Start Docker Desktop. Wait until it says it is running.
2. In the `signops` folder, run `docker compose up -d` again.
3. If the error mentions `data` or permission, make that folder writable. On Mac or Linux: `mkdir -p data/assets && sudo chown -R 10001:10001 data`.
4. If it still fails, copy the error text and check [Advanced setup](advanced.md).

## The console says a token is required (503)

**What you see.** The page or API answers 503 and mentions `SIGNOPS_ADMIN_TOKEN`.

**What it means.** SignOps refuses to open until an admin token or IT sign-in is set. There is no open local mode.

**What to do.**

1. Run the setup script again if you never created `.env`: `.\scripts\setup.ps1 --defaults` on Windows, or `./scripts/setup.sh --defaults` on Mac or Linux.
2. Restart SignOps: `docker compose up -d`.
3. Paste the token from the setup output.

## The token is too short (503)

**What you see.** 503 and “too short”.

**What it means.** The admin token must be at least 24 characters.

**What to do.** Run the setup script again and let it generate a new token. Restart SignOps. Save the new token.

## The console says the token is wrong (401)

**What you see.** 401, or the unlock screen stays up.

**What it means.** The token you pasted does not match the one SignOps loaded.

**What to do.**

1. Copy the token again from your password manager. Do not add spaces.
2. If you changed the token, restart SignOps, then reload the page.
3. Paste the token again.

## IT sign-in is on, and the token is refused

**What you see.** 401 `token_refused` or `signin_required`.

**What it means.** IT sign-in is turned on. People should use Microsoft or Google. The shared token is off unless break-glass is enabled.

**What to do.** Sign in with your IT account. If sign-in itself is broken, an admin can set `SSO_ALLOW_ADMIN_TOKEN=true`, restart, and use the token while fixing sign-in.

## Microsoft or Google sign-in loops or fails

**What you see.** Sign-in returns to the login page, or the Microsoft / Google page shows a redirect error.

**What it means.** The return address, tenant, or allowed person does not match SignOps settings.

**What to do.**

1. `PUBLIC_BASE_URL` must be exactly the address you type, including `https://`, with no path.
2. The Microsoft return address must be `{PUBLIC_BASE_URL}/auth/callback/entra`. Google must be `{PUBLIC_BASE_URL}/auth/callback/google`.
3. The Microsoft tenant must be your tenant ID, not `common`.
4. The person must be listed as an admin, or assigned a SignOps role.
5. Google sign-in must use a domain in `SSO_GOOGLE_HOSTED_DOMAINS`.

Details: [self-hosted-setup.md](self-hosted-setup.md) section 6.

## Too many sign-in tries (429)

**What you see.** 429 when starting sign-in.

**What it means.** SignOps blocked repeated attempts from one address.

**What to do.** Wait 10 minutes and try again.

## “Invalid host header” (400)

**What you see.** 400 Invalid host header.

**What it means.** You opened SignOps with a name it was not told to accept.

**What to do.** Set `PUBLIC_BASE_URL` to the address people actually use. If a proxy uses another name, add that exact name to `ALLOWED_HOSTS`. Restart. Never use `*`.

## Signature images are broken for recipients

**What you see.** The logo or photo does not load in email.

**What it means.** The image address is local, not HTTPS, or not reachable without signing in.

**What to do.** Set `PUBLIC_BASE_URL` to the public HTTPS address and restart. Recipients must be able to open image links without a SignOps login.

## Outlook add-in does not appear

**What you see.** Users do not see the SignOps add-in.

**What it means.** The add-in is off, not deployed, or not yet assigned to that person.

**What to do.**

1. Confirm `OUTLOOK_ADDIN_ENABLED=true` and restart.
2. Download the manifest while signed in to the console.
3. Upload it in Microsoft 365 admin center → Settings → Integrated apps.
4. Assign the pilot group. Wait. Deployment can take hours.

Full add-in help: [phase2d-outlook-addin.md](phase2d-outlook-addin.md#10-troubleshooting).

## Outlook adds two signatures

**What you see.** The user’s own Outlook signature and the SignOps signature both appear.

**What it means.** The add-in does not delete the user’s Outlook signature. That way an outage still leaves a signature.

**What to do.** Ask users to clear their default Outlook signature, or remove it with Outlook policy, before rollout.

## Logo looks wrong

**What you see.** The logo is too big, blurry, missing, or gone in dark mode.

**What it means.** SignOps fits the logo inside 180×60 px. Dark logos on a transparent background can disappear on a dark message pane. Text and icons can remap in clients that honor dark-mode CSS; logos cannot.

**What to do.**

1. Upload a PNG, JPEG, GIF, or WebP file. SVG is refused. Max 2 MB.
2. Use a wide image, for example 360×120 px.
3. If the logo vanishes in dark mode, add a thin light outline or a solid light background.
4. Set the organization website as an `https://` address if the logo should be clickable.
5. In the Visual Designer, use the Dark preview and the Dark mode colors section to check text and icons. See the [dark-mode client table in the README](../README.md#dark-mode-in-email-clients).

## Directory sync stops and nobody changes

**What you see.** Sync fails. The people list stays as it was.

**What it means.** SignOps refused a run that would deactivate too many people, or it could not read the directory.

**What to do.** Check the Microsoft or Google permissions. If the removals are real, run sync again and allow deactivations. See [self-hosted-setup.md](self-hosted-setup.md) section 4.

## Database errors

**What you see.** SignOps will not start, or you see “database is locked”.

**What it means.** The process cannot write the database file, or SQLite is busy.

**What to do.** Give the SignOps account write access to `data/`. Retry the action. For heavier use, see PostgreSQL in [Advanced setup](advanced.md).

## Visual Designer is blank

**What you see.** Open Visual Designer does nothing, or the pane stays empty.

**What it means.** The designer files are missing, or a proxy blocks `/static/designer/`.

**What to do.** In a checkout, run `bash static/designer/build.sh` to check the files. If you use a proxy, allow `/static/designer/`.

## Social icons are text links or broken images

**What you see.** Social icons in email show up as text links or broken images.

**What it means.** `PUBLIC_BASE_URL` is not a public `https://` address, or outside visitors cannot reach `/static/designer/social/`.

**What to do.** Set `PUBLIC_BASE_URL` to your public `https://` address. Let recipients open `/static/designer/social/` without signing in.

## Design not saved because of a link

**What you see.** The Visual Designer says **Design not saved** and points to a link.

**What it means.** Visual designs accept only `https://` links or a link field such as `{{website_url}}`.

**What to do.** Correct the link in the inspector and save again.

## Deliverability warnings on preview

**What you see.** Yellow warnings on template preview.

**What it means.** These are advice only. They never block save.

**What to do.** Read the warnings. Fix what matters for your mail filters. Save again.

## Shared mailboxes never appear after Microsoft 365 sync

**What you see.** Directory sync imports licensed users but no shared addresses (for example `board@example.com`).

**What it means.** Graph heuristic auto-create only treats **disabled** Entra members with **empty `assignedLicenses`** and mail as shared-mailbox candidates. Rooms, equipment, and enabled users are skipped. Existing licensed rows are never auto-promoted to shared.

**What to do.** Confirm the object in Entra matches the heuristic (design
[shared-mailbox-auto-sync.md](designs/shared-mailbox-auto-sync.md)). On **People**, set `shared_mailbox_sync` to `force` or `exclude` as needed. `force` keeps the shared badge even if Exchange later reports a user mailbox. Use **Delegates** or `scripts/sync-m365-delegates.ps1` for Send As mapping. For many new candidates in one run, raise `allow_shared_creates` on manual sync like deactivation overrides. If the manual script reports an empty Send As dump, or permission rows without `AccessControlType` that would clear a mailbox that already has delegates, re-run after Exchange read access is healthy; it will not clear those delegates from that dump.

## Directory sync reports a conflict for a CSV shared mailbox

**What you see.** A shared mailbox you created from CSV keeps showing as a sync conflict, or M365 sync will not adopt the row.

**What it means.** Graph and Exchange matching require `source=m365` and a lower-case Entra object id on the employee. CSV-only rows are not linked to directory objects until you attach one.

**What to do.** On **People**, use **Link to Microsoft 365** on that shared row and paste the Entra object id (same id as in the Microsoft 365 admin portal). When Microsoft 365 is connected, SignOps checks that the object exists, that Graph returned mail or a user principal name, and that it matches the row. You can link the same shared row again if the first id was wrong. Or recreate the row with `POST /api/employees/shared-mailbox` so SignOps stores `source=m365` and `external_id` from the start; when Microsoft 365 is connected, create uses the same Graph check.

## Exchange delegate sync waiting for confirmation (preview)

**What you see.** `exchange_status` is `preview` after a successful M365 directory sync.

**What it means.** The first read-only Exchange pass listed delegate changes but did not apply them. Checking confirm on that same first run still only previews. This limits accidental mass removal on the first (B) run.

**What to do.** On a preview run, use **Review delegates** to open the live add/remove list, then **Confirm** (same `confirm_exchange_delegates=1` path as the Sync now checkbox). Confirm applies only if the planned delegate set, current SignOps mappings, and projected shared flags still match that preview; otherwise SignOps previews again. After the org is confirmed, a dialog Confirm still requires the reviewed fingerprint to match the plan being applied (HTTP 409 and a fresh preview otherwise). Scheduled runs after the first confirm keep applying later Exchange reads under the removal-limit guard. You can still re-run M365 directory sync with **Confirm Exchange delegate changes after reviewing a preview**. A blocked removal does not mark the org confirmed, so a later scheduled run still previews a new plan. Large delegate removals also need **Allow Exchange delegate removals above the limit**. The limit is based on mappings for mailboxes in the Exchange plan (default 10%, floor 5). Removing every mapping on those mailboxes always needs the override.

## Exchange delegate sync stuck on missing permission or unavailable

**What you see.** Directory sync succeeds but `exchange_status` is `missing_permission` or `unavailable`, or Connect shows Exchange delegates as not connected.

**What it means.** `M365_EXCHANGE_DELEGATE_SYNC=1` is set but Exchange app-only auth or host tools are not ready. This step never clears existing delegates when it fails.

**What to do.**

1. Use **certificate** auth for M365 (`M365_CLIENT_CERT_PATH`); client secret alone cannot run Exchange sync.
2. Set `M365_EXCHANGE_ORGANIZATION` to the primary `example.onmicrosoft.com` domain (not a vanity domain or tenant GUID).
3. Run `scripts/grant-m365-exchange-read.ps1` on Windows, macOS, or Linux with a desktop browser and confirm `Exchange.ManageAsApp` plus the custom read-only role group (see [phase2-permissions.md](phase2-permissions.md)). The script never passes `-Device`. It refuses Cloud Shell, WSL without a browser, and non-interactive hosts. Documented Exchange connection info cannot prove every interactive flow versus device code; host checks, credential-type refusals for device/non-interactive sign-in, and the missing `-Device` switch keep device code out. If the script reports a dehydrated organization, that is a one-time irreversible `Enable-OrganizationCustomization` prerequisite (pass `-EnableOrganizationCustomization` or confirm). After a successful grant, wait a few minutes for permissions to propagate before expecting SignOps Exchange reads to succeed.
4. Install `pwsh` and `ExchangeOnlineManagement` on the sync host. Restart SignOps after env changes.
5. Re-run M365 directory sync and check the latest run’s `exchange_status` on **Directory → Sync**.

## After you change a setting

SignOps reads settings at startup. Restart it after any change: `docker compose up -d`.

## Health check (optional)

This address is public and never returns secrets:

`http://127.0.0.1:8742/api/health`

`admin_token_configured` should be `true` after setup.
