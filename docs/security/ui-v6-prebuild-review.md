# UI v6 pre-build security & architecture review

Scope: Overview Dashboard + signature designer (SignOps console + pinned `signops-designer`). Applies to the whole UI v6 phase. Auth, CSRF, session, and fail-closed admin gate stay unchanged.

## Trust boundaries

| Surface | Control |
|---|---|
| `/`, `/directory`, `/static/*` | Public. HTML/JS hold no secrets or tenant data until unlock. |
| `/api/*` | Admin bearer token or IT sign-in session. Fails closed with 503 when neither is configured (`app/auth.py`). |
| IT sign-in | OIDC HttpOnly session cookie. Unsafe methods need `X-CSRF-Token` (`app/sso.py`). |
| Admin token in the browser | Module memory only — never `localStorage` / `sessionStorage` / DOM. |
| Signature / template / legal HTML | Shown only through `sandboxFrame()`: iframe `sandbox=""` + `srcdoc`. |
| CSP | `script-src 'self'`, `font-src 'self'`, `frame-ancestors 'none'` (`app/security_headers.py`). `style-src` allows `'unsafe-inline'` for email-safe preview CSS; still no remote stylesheets. |
| Designer bundle | Pinned, self-hosted `static/designer/*`. No CDN. Rebuild verified by `designer-bundle.yml`. |
| Basecoat | Compiled offline into `static/basecoat.css`; JS under `static/vendor/basecoat/`. No CDN. |

## Threat model

| ID | Threat | Required control |
|---|---|---|
| T1 | XSS via signature / template / legal preview HTML | Only `sandboxFrame()`. Ban HTML sinks in console modules. Server compiles visual designs; client HTML is ignored for visual mode. |
| T2 | XSS via names in dashboard, Not-covered rows, picker, lists | `el()` / `textContent` only. No `innerHTML` for tenant strings. |
| T3 | XSS / script injection in designer Visual or HTML mode | Visual: model → server compile. HTML mode: existing sanitizer / server validation. Designer chrome uses classes and CSS variables; no inline event handlers. Host page keeps strict CSP. |
| T4 | CSP weakening (inline scripts, remote fonts/scripts) | Do not change `app/security_headers.py` console CSP. Self-host Inter, JetBrains Mono, Basecoat, designer. Zero external requests in the admin console. |
| T5 | CSRF on new mutating actions (sync, publish, restore, send test) | All mutations go through `api()` in `common.js` (CSRF header for cookie sessions). No new `fetch()` paths. |
| T6 | Auth bypass / fail-open | No new public API routes for admin data. Hiding UI is cosmetic; API enforces access. |
| T7 | Token / session leakage | No storage of tokens in durable browser storage. Lock clears tenant UI and drops late responses. |
| T8 | Drag-drop / inline edit injecting markup into the live DOM | Designer treats drops as structured model ops. Canvas text editing commits through the model, not raw HTML into the host page. Preview HTML stays sandboxed. |
| T9 | Deliverability / dark-logo advice used as an XSS sink | Advisory copy and fix actions use text nodes / trusted routes only. |
| T10 | Gallery / version history loading untrusted JSON as HTML | Parse through schema validation; render via the same canvas/preview path. Restore/Duplicate only call authenticated APIs when they exist; otherwise disable with honest copy. |
| T11 | Clickjacking | Keep `frame-ancestors 'none'` and `X-Frame-Options: DENY`. |
| T12 | Prototype-only actions faking success | Wire to real endpoints or hide/disable with visible reason. Never toast success without a server ack. |
| T13 | Class-name collision with Basecoat (e.g. `sidebar`) | Console nav uses `console-nav` only — never Basecoat layout class names for our chrome. |
| T14 | Toast with actions that disappear before dismissal | Persistent until dismissed when an action is present (Basecoat gotcha). |

## Architecture decisions

1. **Tokens:** `signops-designer/tokens/` is the source of truth. SignOps keeps copies under `static/tokens/` and `static/tokens.json`. CI must fail if they diverge from the pinned designer commit.
2. **Designer:** Extend `signops-designer` (not EmailBuilder). SignOps only pin-bumps and hosts. Matching PRs in both repos.
3. **Basecoat:** Build-time Tailwind CLI compile of selected components into one committed CSS file. No Node at runtime.
4. **One tenant / one IdP:** Dashboard copy and layout must not show M365-vs-Google splits or trend charts.
5. **Fail-closed:** Pre-existing auth and CSRF behavior is out of scope for weakening. New endpoints (if any later) inherit the same gate.

## Test expectations for the phase

- Console scripts: no HTML sinks; no direct `fetch`.
- Asset responses carry the strict CSP.
- Logo A (`static/logo.svg`) byte-identical to the approved mark.
- Playwright / manual: 0 CSP violations and 0 external requests on Overview and designer screens (light and dark where relevant).
- Not-covered rows: keyboard operable with `aria-expanded`.
- Pin rebuild: `static/designer/build.sh` / `designer-bundle.yml` green after each designer pin bump.

## Out of scope for this review

- Changing CSP to remove `style-src 'unsafe-inline'` (email preview still needs it under the current model).
- Device-code auth (forbidden).
- Competitor product names or reference-gallery assets (forbidden in the repo).
