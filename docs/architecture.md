# How SignOps is built and how it works

This page explains the architecture and stack, and follows a signature from IT setup to the
message a recipient reads. For installation, see [setup.md](setup.md). For problems, see
[troubleshooting.md](troubleshooting.md).

## 1. Architecture and stack

SignOps is a single self-hosted web application. IT runs it on infrastructure they control; there
is no SignOps-hosted service in this repository.

| Layer | Technology | Where |
|---|---|---|
| Web framework | FastAPI (Python 3.11+), served by uvicorn | `app/main.py` and the routers it includes |
| IT studio UI | Static HTML, CSS and vanilla JavaScript pages served by FastAPI (no runtime build). The optional Visual Signature Designer is a committed, pinned `signops-designer` build under `static/designer/` (Node is build-time / CI only) | `static/` (`index.html`, `directory.html`, `*.js`); `static/designer/` |
| Data | SQLAlchemy 2. SQLite by default (`data/signops.db`); optional PostgreSQL through `DATABASE_URL` (psycopg 3) | `app/db.py`, `app/models.py` |
| Rendering | Table-based, email-safe HTML plus plain text, built in Python (Classic, Visual, and Raw HTML modes); visual dark-mode meta/CSS through the sanitizer allowlist; advisory deliverability checks on preview | `app/render.py`, `app/signature_html.py`, `app/dark_mode.py`, `app/visual*.py`, `app/deliverability.py` |
| Admin auth | Fail-closed OpenID Connect IT sign-in (Microsoft Entra ID or Google); first-run setup code + recovery CLI | `app/auth.py`, `app/sso.py`, `app/setup_wizard.py`, `app/recover_signin.py` |
| Directory | CSV import; read-only Microsoft Graph sync; read-only Google Admin SDK sync | `app/providers/directory_*.py`, `app/directory_sync.py` |
| Assets | Local image storage; registered https image URLs | `app/providers/assets_*.py`, `app/images.py` |
| Delivery | HTML export; Gmail signature push (Gmail API `sendAs`); Outlook add-in; Exchange Online mail flow rule scripts; Google Workspace Content compliance / Append footer runbook | `app/providers/deploy_*.py`, `app/gmail_push.py`, `app/outlook_addin.py`, `app/server_rule.py`, `app/google_server_rule.py` |
| Outlook add-in | Office.js event-based add-in with nested app authentication (MSAL.js), bundled with esbuild | `addin/outlook/` |
| Tests | `pytest` for the Python app (some server-rule tests use PowerShell 7); Node's built-in test runner for the add-in | `tests/`, `addin/outlook/test/` |
| CI | GitHub Actions: `tests` (Python 3.11–3.13), `addin-bundle`, `designer-bundle` (rebuilds the pinned Visual Designer and compares), `docker` (GHCR publish) | `.github/workflows/` |

### Ports and adapters

Directory, asset storage and deploy targets are **ports**. The core (templates, rules, rendering,
legal notices, audit) never depends on a particular vendor, and each adapter normalizes its
source into the same internal shape.

| Port | Adapters |
|---|---|
| Directory | CSV; Microsoft 365 (Graph, `User.Read.All` + `GroupMember.Read.All`, application); Google Workspace (Admin SDK, read-only) |
| Assets | Local filesystem; registered https image URLs |
| Deploy | HTML export; Gmail signature push; Outlook add-in; Exchange Online legal-notice rule (scripts generated for IT to run); Google Workspace Content compliance / Append footer runbook (IT pastes in Admin console) |

### Repo layout

```
app/                  FastAPI app: models, auth, rendering, visual, deliverability, sync, push, add-in, server rule
app/providers/        Directory / asset / deploy adapters
addin/outlook/        Outlook add-in source, committed bundle, build script and tests
static/               IT studio console (HTML/JS/CSS) and sample CSV
static/designer/      Visual Signature Designer (pinned signops-designer build, Apache 2.0)
scripts/              Setup wizard, Google helpers, Exchange delegate sync
tests/                pytest suite
docs/                 Setup, architecture, troubleshooting and design documents
.env.example          Every SignOps setting (and Compose POSTGRES_* for the postgres profile), with comments
```

## 2. How it works, end to end

```
 IT admin                       SignOps                                   Delivery
 ---------                      -------                                   --------
 templates, brand kit,   --->   store + version                    --->   HTML export (IT-led install)
 legal notice, assets           resolve per person:                       Gmail signature push
 roster: CSV import or          override > legacy pin >                   Outlook add-in (on compose)
 directory sync (M365/Google)   group rule > OU rule >                    Exchange Online rule
 assignment rules               org default                               (server-side legal notice)
                                render + sanitize + hidden marker
```

1. **IT sets up the organization.** In the console (`/`), IT fills in **Organization** (name,
   colours, website, logo), optionally adds **brand kits** for subsidiaries or email domains
   inside the same tenant and configures Outlook **internal domains** / internal signature mode,
   publishes a **Legal notice**, designs a locked **Template** (Classic toggles, Visual Designer,
   or Raw HTML — with an advisory Deliverability Check on preview), and uploads logos and images
   under **Assets**. Employees never edit signatures.
2. **IT builds the roster.** People come from a CSV import (**People** tab, see
   [`static/sample-employees.csv`](../static/sample-employees.csv)) or from read-only directory
   sync with Microsoft 365 or Google Workspace (`/#sync`). Sync also mirrors groups and OUs.
   People removed or disabled in the directory are deactivated, not deleted.
3. **Assignment rules choose the template.** On **Assignment rules**, IT maps groups and OUs to
   templates and can pin or override individuals. Precedence, first match wins: override >
   legacy pin > group rule > OU rule > org default. Sync records "drift" for IT to review; it
   never silently moves existing people to another template. See
   [phase2c-design.md](phase2c-design.md).
4. **SignOps renders each signature.** The renderer combines the person's resolved template,
   their directory fields, the resolved brand kit, the logo and the active legal notice into
   email-safe HTML and plain text. Only https links and images are rendered. Scripts are
   stripped. Visual signatures may keep a small allowlisted dark-mode `<style>` block and
   `color-scheme` meta tags; any other style or meta is removed.
   - **Brand kit precedence (fail closed):** (1) the employee's assigned kit when it belongs to
     this organization; (2) exact lowercase punycode match of the effective sender's email
     domain against a same-org kit's domain list (never suffix matching); (3) the resolved
     template's kit when it belongs to this organization; (4) Organization fields as the
     implicit fallback. Organizations with zero kits render byte-identically to the single
     organization brand. A kit only overrides fields it sets (`NULL` font stack or logo inherits
     from Organization; empty website means no website). Dangling or cross-org kit ids count as
     unset. Outlook uses the authorized `from_email` when present (preferred username on another
     domain, or shared/delegated mailbox From:), otherwise the mailbox employee's email; Gmail
     push, export, and previews use the employee's email. Full, compact reply/forward, and
     internal `compact`/`none` signatures share the same resolved brand context.
   - **Logo:** fitted inside 180×60 px without stretching or upscaling. For uploaded logos the
     pixel size is read from the file and written as explicit `width`/`height` attributes, which
     classic Outlook (Word rendering) needs. When the size is unknown (for example a registered
     URL logo), the image gets `height="60"`. If the resolved brand has a website, the logo links
     to it.
   - **Dedup marker:** the legal notice carries a hidden marker as extractable body text, in a
     zero-size table (`mso-hide:all`, `font-size:0`), so recipients don't see it but the
     Exchange rule can match it. New installs render the legacy `SIGNOPS-LEGAL` marker until IT
     generates the per-org marker (`SIGNOPSLEGAL` plus 16 random characters) in the server-side
     notice panel.
5. **Delivery channels.**
   - **HTML export** (**Preview & export** tab, **Rollout** tab): IT downloads signatures and
     installs them by hand.
   - **Gmail signature push:** IT previews the per-user diff and confirms the exact number of
     updates; SignOps writes each person's Gmail signature through the Gmail API with the single
     scope `gmail.settings.basic`. See
     [self-hosted-setup.md](self-hosted-setup.md#3-gmail-signature-push-phase-2b).
   - **Outlook add-in (on compose):** when a user starts a new message, reply or forward,
     Outlook runs the add-in, which signs in silently with nested app authentication, fetches
     that user's own rendered signature from `GET /api/addin/outlook/signature`, and inserts it
     with `setSignatureAsync`. It holds no Microsoft Graph permission. Off by default. See
     [phase2d-outlook-addin.md](phase2d-outlook-addin.md).
   - **Server-side legal notice (Microsoft 365):** SignOps generates PowerShell scripts for one
     Exchange Online mail flow rule that appends the legal notice to outgoing mail, covering mail
     sent from phones, CRMs or other clients. The rule skips mail that already contains the
     marker, so replies don't stack notices. IT runs the scripts; SignOps never connects to
     Exchange. See [self-hosted-setup.md](self-hosted-setup.md#7-server-side-legal-notice-for-microsoft-365-phase-3-slice-3a-optional).
   - **Server-side legal notice (Google Workspace):** SignOps generates sanitized Append footer
     HTML/plain text with the same per-org hidden dedup marker, plus a downloadable Content
     compliance Markdown runbook. IT pastes them in Google Admin; SignOps needs no extra Google
     permissions. See
     [self-hosted-setup.md §7b](self-hosted-setup.md#7b-google-workspace-content-compliance--append-footer-phase-3-slice-3b-optional).
6. **Audit.** Admin actions (imports, syncs, rule changes, pushes, marker rotation, console user
   changes) are recorded in the **Audit log**. With IT sign-in, each entry names the person.

## 3. Security model in brief

- Every management route requires a signed-in IT session after setup (Microsoft or Google OIDC).
  Without either, protected routes answer 503. There is no unauthenticated mode.
- Requests whose `Host` header isn't `localhost`, `127.0.0.1`, `::1`, the host of
  `PUBLIC_BASE_URL` or an entry in `ALLOWED_HOSTS` are refused with 400 (DNS-rebinding
  protection).
- Uploaded images are typed by their bytes (PNG, JPEG, GIF, WebP only) and served with
  `nosniff` and a sandboxing Content-Security-Policy.
- Directory sync is read-only. The Gmail push uses one settings scope. The Outlook add-in and IT
  sign-in need no Graph permission. SignOps never connects to Exchange.
- Secrets are passed as environment variables or file paths, never logged or returned.
