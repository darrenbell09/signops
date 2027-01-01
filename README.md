# <img src="static/logo.svg" alt="" width="36" height="36" align="absmiddle" /> SignOps

IT-controlled, vendor-agnostic email signatures for organizations of any size.

Employees do not design signatures. IT owns templates, brand kit, legal notices, shared images, and rollout. Directory, asset storage, and deploy targets are **ports**: CSV/local/export out of the box, with Microsoft 365, Google Workspace and Gmail adapters built in, and SharePoint, S3 and others able to plug in without rewriting the control plane.

## Documentation

| Guide | Read it for |
|---|---|
| [Getting started](docs/getting-started.md) | Choose where to run SignOps. Plain-English first steps |
| [Setup hub](docs/setup.md) | Links for first run, directory connect, and Advanced setup |
| [Advanced setup](docs/advanced.md) | Docker Compose, Python, `.env`, PostgreSQL, production HTTPS, IT sign-in |
| [How SignOps works](docs/architecture.md) | Architecture, stack, repo layout, and the end-to-end flow from IT setup to a delivered signature |
| [Troubleshooting](docs/troubleshooting.md) | What you see, what it means, and what to do |
| [Self-hosted setup](docs/self-hosted-setup.md) | Directory sync, Gmail signature push, IT sign-in and the server-side legal notice, in detail |
| [Outlook add-in](docs/phase2d-outlook-addin.md) | Add-in design, client support, settings and setup |
| [Google Workspace setup](docs/google-setup.md) | Keyless Google connection |
| [Project plan](docs/PROJECT_PLAN.md) | Phases, status and decisions |
| [UI redesign plan](docs/plans/ui-redesign.md) | Admin console redesign: IA, PR sequence, screen inventory, pre-build security review |

## Features

- Locked signature templates (links, CTA, logo/photo toggles) with a clickable logo capped at 180×60 px; optional **Visual Signature Designer** (IT-only, vendored `signops-designer` package at `static/designer/`) plus Classic and Raw HTML modes; advisory **Deliverability Check** on template preview (local warnings only — never blocks save; includes a dark-mode warning when an uploaded PNG logo is dark on a transparent background); **email dark-mode colors** on visual signatures (`color-scheme` meta + `@media (prefers-color-scheme: dark)` / Outlook.com `[data-ogsc]` rules, mid-contrast light baseline, designer text/link/icon overrides); optional compact signature on Outlook replies/forwards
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

## Admin console

- Sidebar navigation groups Signatures, Assignment rules, Employees, Deploy & rollout, Settings & brand and Audit log. Design tokens come from `signops-designer` v6 (`static/tokens/`, mirrored in `static/tokens.json` / `styles.css`): Logo A green, Inter + JetBrains Mono, soft radii. Basecoat is compiled into `static/basecoat.css`.
- Press ⌘K or Ctrl+K to jump to any screen, signature or licensed user.
- The console opens on Overview: live signature preview, licensed-user coverage with expandable not-covered groups, drift/provider stats, activity, and a setup checklist.
- Setup offers an Easy or Advanced guided path through brand, licensed users, signatures and delivery.
- Signatures opens on a searchable card list with previews, New signature, Start blank and Duplicate.
- Settings & brand has sub-tabs for Organization, Brand kits, Internal domains, Assets, Legal notices and a read-only Sign-in & hosting view.
- Employees has an inspection drawer, the rules draft bar floats, department pins ask for confirmation, and directory **Connect** lives at `/#connect` under Setup. Directory sync, Gmail push, and the server-side notice use the same console shell (`/#sync`, `/#gmailPush`, `/#serverRule`, `/#serverRuleGoogle`). Old `/directory` bookmarks redirect there.
- The Visual Signature Designer is a pinned build of `signops-designer` in `static/designer/`, which replaces EmailBuilder.js. The server validates each design, accepts only `https://` links and builds the table-based HTML that is sent. Older designs migrate automatically; their `mailto:` and `tel:` button links are left out.
- Social icons in sent signatures are PNGs served by SignOps from `/static/designer/social/`. Set `PUBLIC_BASE_URL` to a public `https://` address so recipients can load them. Brand icons bake a white rounded tile into the PNG so they stay readable when a client paints a dark pane and strips CSS; mono icon sets still swap to light variants when the client keeps `<style>`.
- In the designer you can preview light and dark appearances, edit dark-mode text/link/icon colors (empty fields auto-derive from the brand), preview the exact sent HTML for any person, turn on the reply layout and switch to Raw HTML. **Preview sent email** also shows deliverability advice.
<!-- end console -->

## Dark mode in email clients

Visual signatures keep mid-contrast **inline** colors as the light-mode baseline (clients that strip `<style>` still look right in light mode). The compiler also emits `color-scheme` / `supported-color-schemes` meta tags and a small allowlisted `<style>` block with `@media (prefers-color-scheme: dark)` plus Outlook.com `[data-ogsc]` / `[data-ogsb]` remaps. Pure `#000` / `#fff` are avoided so forced inversion stays readable.

| Client / surface | What recipients see |
|---|---|
| Apple Mail (macOS / iOS), Outlook for Mac, Outlook for iOS | Honors `prefers-color-scheme`: text, links and mono icon variants remap in dark mode; brand icons keep their tiled PNGs |
| Outlook.com / some New Outlook | Often applies `[data-ogsc]` / `[data-ogsb]` for text/links; brand social tiles stay visible even when icon-swap CSS is ignored |
| Gmail (web and apps) | Usually strips `<style>` and may force-invert colors; mid-contrast inline baseline is what survives |
| Classic Outlook for Windows | Typically stays on the light inline baseline (no `prefers-color-scheme` for signatures) |
| Clients that strip all CSS | Light-mode inline styles only |

Logos sit on a plate that stays transparent in light mode and turns light in clients that honor the dark-mode CSS, so a dark PNG on a transparent background stays visible there. Clients that strip `<style>` or force-invert may still hide a dark transparent logo — the Deliverability Check warns on preview. Prefer a light outline or a solid light background for logos that must stay visible everywhere.


## Screenshots

**Template Studio:** locked signature templates with Classic toggles, optional Visual Designer, or Raw HTML, plus a live Full / Compact reply preview. End users cannot edit the layout. Compact replies are off by default so existing orgs keep the full signature everywhere.

![SignOps Template Studio with live preview](docs/images/template-studio.png)

**Preview & export:** render IT-owned HTML for any licensed user, or bulk export packages for IT-led rollout.

![SignOps Preview and Export](docs/images/preview-export.png)

**Rollout:** pin templates by department and deliver signatures centrally through the Outlook add-in, Gmail bulk push, or the server-side legal notice, with no end-user action.

![SignOps Centralized IT Rollout](docs/images/rollout.png)

## Quick start: choose where to run SignOps

| Choice | Easy setup | Guide |
|---|---|---|
| Azure (start here for Microsoft 365) | 4 steps | [docs/getting-started-azure.md](docs/getting-started-azure.md) |
| AWS | 5 steps | [docs/getting-started-aws.md](docs/getting-started-aws.md) |
| Google Cloud | 6 steps | [docs/getting-started-google-cloud.md](docs/getting-started-google-cloud.md) |
| A VPS, for example AWS Lightsail | 7 steps | [docs/getting-started-vps.md](docs/getting-started-vps.md) |

After deploy, open the HTTPS address, enter the setup code, and finish the in-app wizard.

Docker Compose, Python, manual `.env`, PostgreSQL, and production HTTPS: [docs/advanced.md](docs/advanced.md).

There is no open console. Management routes stay closed until setup finishes, or until an admin token (at least 24 characters) or IT sign-in is configured.

**Sign out** ends an email/password or IT sign-in session on the server and returns to sign-in. If the server can't confirm that, the page stays open and says so. The lock toggle appears only for the admin token, which it clears from the tab's memory.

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

Connect Microsoft 365 or Google Workspace at `/#connect` (Overview checklist **Connect directory**
opens that page under Setup): choose a provider, prepare the script or Cloud Shell command, save
the IDs, validate, then Sync on `/#sync`. Directory sync uses the same authenticated admin
session as the rest of the console (IT sign-in or first-admin email and password) and still accepts
the admin token when the server allows it. You also need your own Entra app registration and/or
Google service account; see [docs/self-hosted-setup.md](docs/self-hosted-setup.md). Read-only: no
directory writes, no mailbox access. Serverless hosts with temporary SQLite need a durable
`DATABASE_URL` and certificate storage first —
[troubleshooting](docs/troubleshooting.md#directory-connect-goes-in-circles).

**Shared mailboxes (Microsoft 365).** Directory sync can auto-create disabled, unlicensed Entra members
with mail as shared mailbox employees (Graph-only heuristic; see
[docs/designs/shared-mailbox-auto-sync.md](docs/designs/shared-mailbox-auto-sync.md)). Optional
**Exchange delegate sync** (`M365_EXCHANGE_DELEGATE_SYNC=1`) refreshes mailbox delegates (user and
shared) for Send As / Send on Behalf after each successful M365 sync using read-only Exchange Online
PowerShell — it never writes to Exchange. The first successful read is a preview: Directory sync
records mailbox and delegate emails (truncated if needed) and waits for confirm. Grant access with
`scripts/grant-m365-exchange-read.ps1` on Windows, macOS, or Linux with a desktop browser
(permissions can take a few minutes to propagate); set `M365_EXCHANGE_ORGANIZATION` to your primary
`example.onmicrosoft.com` domain.
Manual IT path: `scripts/sync-m365-delegates.ps1` (can create missing shared rows via
`POST /api/employees/shared-mailbox`).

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
- Least privilege throughout: directory sync is read-only Graph, the Gmail push uses one settings scope, the Outlook add-in holds no Microsoft Graph permission, and SignOps never **writes** to Exchange (optional delegate sync is read-only `Exchange.ManageAsApp` + narrow Exchange RBAC)

## Pro & MSP Waitlist

The single-organization self-hosted core is free forever under Apache 2.0. If you are interested in upcoming commercial features — **MSP multi-tenant management**, **scheduled campaign banners**, **advanced governance** (domain allowlists, two-person approval, real-time change alerts, SAML SSO), or a **managed hosted option** — [join the Pro / MSP waitlist](https://github.com/darrenbell09/signops/issues/new?template=pro_msp_waitlist.yml) so we know what to prioritize first.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Licensed under [Apache 2.0](LICENSE).
