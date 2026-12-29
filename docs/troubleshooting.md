# SignOps troubleshooting

Common problems and how to fix them. Setup details are in [setup.md](setup.md) and
[self-hosted-setup.md](self-hosted-setup.md); add-in specifics are in
[phase2d-outlook-addin.md](phase2d-outlook-addin.md#10-troubleshooting).

Start with the health endpoint. It is public and never returns secrets:

```bash
curl http://127.0.0.1:8742/api/health
```

It reports `admin_required`, `admin_token_configured`, `sso_enabled`,
`admin_token_accepted` and `outlook_addin` (`"off"`, `"on"` or `"misconfigured"`).

## 1. Admin access: 503, 401 or a locked console

| What you see | Likely cause | Fix |
|---|---|---|
| Console or API answers **503** with "SIGNOPS_ADMIN_TOKEN is required" | No admin token and no IT sign-in configured. There is no unauthenticated local mode. | Set `SIGNOPS_ADMIN_TOKEN` to a random value of at least 24 characters and restart. See [setup.md section 2.1](setup.md#21-configure-with-the-setup-wizard-recommended) or [section 2.2](setup.md#22-manual-admin-token-optional). |
| **503** with "SIGNOPS_ADMIN_TOKEN is too short" | The token has fewer than 24 characters. | Generate a longer one: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| **503** on every protected route, naming a variable | IT sign-in (`SSO_PROVIDERS`) is on but incomplete or invalid. The server log has `IT sign-in is misconfigured`. | Fix the named variable (for example `PUBLIC_BASE_URL`, `SSO_ENTRA_TENANT_ID`, `SSO_GOOGLE_HOSTED_DOMAINS`) and restart. If `SSO_ALLOW_ADMIN_TOKEN=true`, the admin token still works while you fix it. |
| **401** "Admin token required" | Wrong or missing token, or the header isn't `Authorization: Bearer <token>`. | Re-enter the token in the console. If you changed the token, restart SignOps and reload the page (the console keeps the token only in the tab's memory). |
| **401** `token_refused` | IT sign-in is on and the admin token is disabled. | Sign in with your IT account, or set `SSO_ALLOW_ADMIN_TOKEN=true` for break-glass or automation. |
| **401** `signin_required` | IT sign-in is on and the request has no session. | Sign in with Microsoft or Google. |
| Sign-in fails or loops back to the login page | Redirect URI mismatch, wrong tenant, or the person isn't allowed. | The IdP redirect URI must be exactly `{PUBLIC_BASE_URL}/auth/callback/entra` or `{PUBLIC_BASE_URL}/auth/callback/google`. `SSO_ENTRA_TENANT_ID` must be your tenant GUID (not `common`). The person must be in `SSO_ADMIN_EMAILS`, added in the console, or assigned a SignOps app role. Google sign-ins must be from a domain in `SSO_GOOGLE_HOSTED_DOMAINS`. |
| Sign-in refused for an email that used to work | The email is pinned to an earlier account that was deleted and recreated. | An admin resets the pin: `DELETE /api/admins/{email}/pin`. |
| **429** when starting sign-in | Too many sign-in attempts from one address (30 per 10 minutes). | Wait and try again. |
| `/docs` returns 404 | API docs are off by default. | Set `ENABLE_API_DOCS=true`; they still need admin access. |

SignOps reads `.env` from the directory you start it in, and reads settings at startup. After
changing a setting, restart it.

## 2. Host header, `ALLOWED_HOSTS` and `PUBLIC_BASE_URL`

| What you see | Likely cause | Fix |
|---|---|---|
| **400** "Invalid host header" | The request's `Host` isn't allowed. Allowed by default: `localhost`, `127.0.0.1`, `::1` and the host of `PUBLIC_BASE_URL`. | Set `PUBLIC_BASE_URL` to the address people actually use, or add the proxy hostname to `ALLOWED_HOSTS` (comma-separated). Use exact hostnames; never `*`. Restart. |
| Images in signatures point at `127.0.0.1` or the wrong host, so recipients see broken images | `PUBLIC_BASE_URL` is still the local default or wrong. | Set `PUBLIC_BASE_URL=https://<public host>` and restart. Image URLs must be reachable by recipients without signing in. |
| Sign-in redirect error from Entra ID or Google | `PUBLIC_BASE_URL` doesn't match the registered redirect URI. | Make `PUBLIC_BASE_URL` exactly the scheme and host IT opens, no path, and register `{PUBLIC_BASE_URL}/auth/callback/...`. |
| `outlook_addin: "misconfigured"` or add-in URLs return 404 | The add-in needs `PUBLIC_BASE_URL` to be an https origin and both add-in GUIDs valid. | See section 3. |
| Sign-in rate limits or audit entries show the proxy's address | uvicorn doesn't trust the proxy. | Run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy IP>`. Never `*`. |

## 3. Outlook add-in

| What you see | Likely cause | Fix |
|---|---|---|
| Add-in routes return **404**; health shows `outlook_addin: "off"` | `OUTLOOK_ADDIN_ENABLED` isn't `true`. | Set it and restart. |
| Health shows `outlook_addin: "misconfigured"` | `OUTLOOK_ADDIN_CLIENT_ID` or `OUTLOOK_ADDIN_TENANT_ID` isn't a GUID, or `PUBLIC_BASE_URL` isn't `https://`. | Fix the settings and restart. The tenant must be your tenant GUID, never `common`. |
| Manifest download returns 404 or asks for sign-in | `/addin/outlook/manifest.xml` is admin only, and 404 when the add-in is off. | Sign in to the console (or use the admin token) and check the add-in is on. |
| Add-in doesn't appear in Outlook | Central deployment hasn't reached clients yet, or the user isn't in the assigned group. | Deployment is through Integrated apps and can take hours. Check the pilot group assignment. |
| Users are blocked from the add-in after an update | A manifest change on an admin-deployed event-based add-in needs the admin to accept it again. | Download the new manifest and update it in Integrated apps. |
| Nothing is inserted | Add-in off, person not found, From address isn't the user's own (or an IT-authorized shared/delegated mailbox), or an unsupported client. | Check health, that the person is in SignOps and active, that the From address is the user's own address or an authorized shared/delegated mailbox ([phase2d §3.6](phase2d-outlook-addin.md#36-shared-and-delegated-mailboxes-fail-closed)), and the client version in [phase2d §2](phase2d-outlook-addin.md#2-client-support-matrix). |
| **401** from `/api/addin/outlook/signature` | Token problem. The response and log carry a reason code: `wrong_tenant`, `wrong_audience`, `wrong_client`, `missing_scope`, `token_expired`, `guest_account`, `wrong_token_version`. | For `wrong_token_version`, set `accessTokenAcceptedVersion` to 2 in the add-in app registration. Check the client ID and tenant ID settings match the add-in app. |
| **404** `no_signature` | The person isn't in SignOps, is inactive, or two active people share the email. | Run directory sync or import the person; check they're active. |
| **404** `render_failed` | The signature failed sanitizing, so nothing is sent and the user keeps their own Outlook signature. | Check the template, links (https only) and images in the console preview. |
| **503** `jwks_unavailable` | SignOps can't fetch Microsoft's signing keys. | Check outbound HTTPS from the SignOps host to `login.microsoftonline.com`. |
| Slow insertion, or compose finishes before the signature appears | The handler gives up after its timeouts (token 10 s, fetch 8 s, guard 20 s) and inserts nothing, leaving the user's existing signature. | Check latency and reachability between Outlook clients and the SignOps host. A template change can take up to `OUTLOOK_ADDIN_CACHE_SECONDS` (default 300) to reach Outlook. |
| Add-in loads an old script, or classic Outlook refuses it | Cached files, or the well-known allow list isn't reachable. | Hard-reload Outlook on the web. Check `https://<host>/.well-known/microsoft-officeaddins-allowed.json` is reachable over HTTPS and lists the `launchevent.js` URL. |
| Browser console: `Your add-in should call "Office.onReady()"...` | The served script predates the fix. | Update SignOps, then hard-reload Outlook. |

CORS: the signature endpoint is bearer-only and answers with `Access-Control-Allow-Origin: *`;
classic Outlook on Windows also checks the well-known file. A reverse proxy in front of SignOps
must pass `/addin/outlook/*`, `/.well-known/microsoft-officeaddins-allowed.json` and
`/api/addin/outlook/signature` through, including the `Authorization` header and `OPTIONS`
preflight requests.

## 4. Database: SQLite and PostgreSQL

| What you see | Likely cause | Fix |
|---|---|---|
| Startup fails with a database error on SQLite | The process can't write to `data/` or the database file. | Give the SignOps service account write access to `data/` and the file. |
| `database is locked` on SQLite under load | SQLite allows one writer at a time. | Retry the action. For several workers or heavier use, consider PostgreSQL. |
| Startup fails connecting to PostgreSQL | Wrong `DATABASE_URL`, database or role missing, network or TLS problem. | Check the URL (`postgres://` and `postgresql://` are both accepted), that the database exists and the role can connect. psycopg is already installed from `requirements.txt`. |
| Migration fails at startup | Schema change couldn't be applied. | Migrations run in one transaction; nothing is changed. Fix the cause and start again. For SQLite, restore the `.pre-2c-*.bak` copy if needed (see [self-hosted-setup.md](self-hosted-setup.md#upgrading-to-slice-2c-assignment-rules-automatic-database-backup)). |
| Directory sync fails and nothing changes | The mass-deactivation guard stopped a run that would deactivate too many people, or the fetch failed. | Check the directory permissions and scope. If the removals are real, re-run with "Allow deactivations". See [self-hosted-setup.md section 4](self-hosted-setup.md#4-how-sync-behaves). |

## 5. Templates, brand kits and Visual Designer

| What you see | Likely cause | Fix |
|---|---|---|
| **Open Visual Designer** does nothing, or the builder pane stays blank | The committed bundle under `static/builder/dist/` is missing or a reverse proxy blocks `/static/builder/`. | Confirm `static/builder/dist/builder.js` (and related assets) are present in the image or checkout. Rebuild with `npm ci && npm run build` in `static/builder/` only if you changed the designer sources. Check the browser network tab for 404s under `/static/builder/`. |
| Deliverability warnings on preview | Advisory checks only (HTML size, link count, shorteners, visible-URL mismatch, off-domain images, images without compact reply, dark transparent PNG logos). | Review the listed warnings. They never block save; fix what matters for your mail filters, then save again. |
| Brand kit not applied to a signature | Wrong precedence or domain match. | Precedence is employee kit → exact sender email domain → template kit → Organization. Domains are exact lowercase punycode matches (never suffix). After a brand change, re-push Gmail signatures; Outlook picks up changes within `OUTLOOK_ADDIN_CACHE_SECONDS`. |
| Internal recipients still get the full external signature | Outlook add-in only; domains or mode not set; unsupported client event. | Set **internal domains** and **internal signature mode** on Organization. Gmail is unchanged (per-mailbox). Live client support depends on `OnMessageRecipientsChanged` (manifest `1.0.3.0`). See [phase2d-outlook-addin.md](phase2d-outlook-addin.md). |
| Compose Postgres profile uses a weak password | `POSTGRES_PASSWORD` still at the compose default `changeme`. | Set `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` in `.env` to match `DATABASE_URL` before `docker compose --profile postgres up -d`. See [`.env.example`](../.env.example). |

## 6. Logos and duplicate signatures

| What you see | Likely cause | Fix |
|---|---|---|
| Logo is too big, clipped or stretched | The logo is fitted inside 180×60 px. Classic Outlook relies on explicit width and height, which SignOps writes from the uploaded file's pixel size. | Upload the logo as a file rather than registering a URL, so SignOps knows its size. Use a wide, high-resolution image (for example 360×120 px) for sharp display. Check the console preview and a test message in classic Outlook. |
| Logo missing or broken for recipients | The image URL isn't publicly reachable, isn't https, or isn't PNG, JPEG, GIF or WebP. | Host images where recipients can load them without signing in, over https. SVG and other formats are refused. Uploads are capped at 2 MB. |
| Logo disappears in dark mode | A dark (for example black) logo on a transparent background blends into a dark message pane. Outlook and other clients invert or darken the background; the logo pixels stay dark. | Re-upload a PNG with a thin light or white outline, or place the logo on a solid light background. Template preview shows an advisory Deliverability Check warning for uploaded 8-bit PNG logos up to 512×512 px that look like this. SignOps does not fetch registered remote image URLs, so test those logos in a dark-mode client yourself. The warning never blocks save. |
| Logo isn't clickable | The logo links to the organization's website only when one is set and is a valid https URL. | Set the website on the **Organization** tab as an https URL. |
| Two signatures in Outlook | The user's own client signature is added as well as the SignOps one. The add-in doesn't disable the client signature, so an outage never leaves a message without one. | Ask users to clear their default Outlook signature, or remove it through your Outlook policy, before rollout. |
| Legal notice appears twice | The signature already contains the notice and the Exchange rule added it again because the message didn't carry the marker the rule excepts. | Make sure signatures were re-rendered and delivered after the per-org marker was generated. Keep **Also skip the legacy marker** on until every signature carries the new marker. After rotating the marker, regenerate the scripts, run `30-update-rule.ps1` and deliver the signatures again. See [self-hosted-setup.md section 7](self-hosted-setup.md#7-server-side-legal-notice-for-microsoft-365-phase-3-slice-3a-optional). |
| Marker text visible after the legal notice | An older build let the hidden marker inherit the legal font. | Update SignOps and deliver the signatures again. |
| Signature change not visible in Outlook yet | Server cache and client caching. | Wait up to `OUTLOOK_ADDIN_CACHE_SECONDS` (default 300), then compose a new message. |
