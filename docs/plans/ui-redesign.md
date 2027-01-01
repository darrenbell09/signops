# SignOps admin UI redesign plan

> **Phase 6 (v0.6.0) pointer:** console auth is IT sign-in only; setup tokens and shared admin tokens were removed. See [`docs/PROJECT_PLAN.md`](../PROJECT_PLAN.md) Phase 6 and [`docs/security/phase6-signin-only-prebuild-review.md`](../security/phase6-signin-only-prebuild-review.md).

This plan covers the redesign of the SignOps admin console (`static/`). Information architecture, flows, screens and the button inventory come from the Studio redesign brief. The visual direction comes from the approved `signops-designer` prototype (PR #1 in that repository) and replaces the brief's styling.

Copy rules for every PR: say "licensed users"; do not name competing products; keep personal and employer names out of docs and UI copy.

## 1. Goals and limits

Replace the nine top tabs and the single boxed form layout with one console: a top bar, a grouped left sidebar and a fluid workspace.

Visual direction:

- Near-monochrome neutrals with one restrained deep-teal accent. The brand mark (`static/logo.svg`) is unchanged.
- Hairline low-alpha borders, very soft layered shadows, generous whitespace and fewer visible boxes.
- 13–14px UI type, tight heading tracking, tabular numerals.
- Squared tabs and badges. No pill shapes. Badge text is `#11181C`.
- Frosted floating menus and toolbars, a ⌘K command palette, a sliding tab indicator and spring micro-interactions that stop under `prefers-reduced-motion`.
- Self-hosted IBM Plex fonts and the existing strict CSP. No inline scripts and no remote UI assets. Icons are drawn for SignOps; no third-party assets are copied.

Out of scope for this track:

- Auth, CSRF, session and permission logic.
- The easy-setup wizard backend in open PRs #26, #27, #30, #31 and #32.
- Replacing the current designer bundle (`static/builder`) before `signops-designer` PR #1 is merged.
- Any backend change. R1–R9 touch only `static/`, `tests/` and docs.

## 2. Design tokens

`signops-designer` has not published a tokens file yet. Until it does, SignOps uses an equivalent layer with the same names and values as the prototype's demo stylesheet.

| Token | Value | Use |
|---|---|---|
| `--bg`, `--bg-tint` | `#F7F7F8`, `#F4F4F5` | Page and subtle fills |
| `--surface`, `--surface2` | `#FFFFFF`, `#FAFAFA` | Surfaces |
| `--ink`, `--muted` | `#11181C`, `#52525B` | Text |
| `--line` | `rgba(17,24,28,.08)` | Hairlines |
| `--accent`, `--accent-hover`, `--accent-soft` | `#0F766E`, `#115E59`, `#F4F7F6` | The one accent |
| `--ok`, `--warn`, `--err` (+ `-soft`) | `#166534`, `#B45309`, `#BE123C` | Status |
| `--space-1`…`--space-6` | 4–32px | Spacing |
| `--text-xs`…`--text-xl` | 12, 13, 14, 16, 24px | Type scale |
| `--elev-0`…`--elev-3` | hairline plus soft shadow | Elevation |
| `--ease`, `--spring` | 140ms and 220ms curves | Motion |

The tokens live in one marked block at the top of `static/styles.css`, mirrored in `static/tokens.json`. They stay inside `styles.css` because `@import` is forbidden there and the in-review `/setup` page links only that file. A test keeps the CSS block and the JSON identical. Adopting the published tokens means replacing that block and the JSON. Older variable names (`--surface-2`, `--shadow`) remain aliases.

## 3. Information architecture

| Group | Destinations |
|---|---|
| Monitor | Dashboard (default), Setup |
| Design & Target | Signatures, Assignment rules, Employees |
| Deliver & Govern | Deploy & rollout, Settings & brand |
| Bottom of the sidebar | Audit log |

| New home | Replaces | Notes |
|---|---|---|
| Dashboard | (was Organization) | Coverage, drift, delivery channels, recent activity, setup checklist |
| Setup | (new) | Guided Easy and Advanced setup over existing APIs |
| Signatures | Template, Preview & export | Card list, editor and preview as sub-tabs |
| Assignment rules | Assignment rules | Draft, review and apply flow unchanged |
| Employees | People, `/directory` sync | Inspection drawer; link to directory sync |
| Deploy & rollout | Rollout, `/directory` push and notice | Links to Gmail push and server-side notice |
| Settings & brand | Organization, Assets, Legal notice | Sub-tabs |

Existing panel ids (`panel-org`, `panel-template`, …) are kept, so current code that calls `activateTab()` keeps working. Each destination has a hash link (`/#rules`) that only selects a known panel.

`/directory` stays a separate page. Folding it into the console would mean rewriting its own token and CSRF handling, which this track must not change. It gets the same shell and sidebar, and console links open the right section.

Prototype destinations and controls with no SignOps backend (Campaigns, Analytics, Meeting Themes, folders, import, reordering) are left out.

## 4. Screen inventory

| ID | Screen | What it shows | PR |
|---|---|---|---|
| S1 | Shell | Top bar with logo and organization name, session toggle, sidebar | R1 |
| S2 | Locked state | Inline unlock form; panels stay hidden until data loads | R1 |
| S3 | Command palette | ⌘K / Ctrl+K jump to screens, signatures and licensed users | R2 |
| S4 | Feedback | Success toasts, persistent error banners, confirm dialog | R2 |
| S5 | Dashboard | Metrics, drift banner, channels, checklist, recent activity | R3 |
| S6 | Setup, Easy | Mode chooser, progress rail, Back / Continue / Skip | R4 |
| S7 | Setup, Advanced | The same flow with extra steps | R4 |
| S8 | Signatures list | Search, filters, preview cards, Edit Signature, Edit Rules, More | R5 |
| S9 | Signature editor and preview | Existing Classic form and Preview & export | R5 |
| S10 | Settings & brand | Organization, Brand kits, Internal domains, Assets, Legal notices, Sign-in & hosting | R6 |
| S11 | Employees | Table and inspection drawer with the stored signature | R7 |
| S12 | Assignment rules | Existing flow with a floating draft toolbar | R7 |
| S13 | Deploy & rollout | Channels first; department pins behind a confirm dialog | R7 |
| S14 | Directory page | Shared shell, section navigation | R7 |
| S15 | Audit log | Existing filters, restyled | R1 |
| S16 | Designer | Current bundle restyled; layout gallery with a blank template | R8 |

## 5. PR sequence

Each PR is stacked on the one before it.

| PR | Branch theme | Scope |
|---|---|---|
| R0 | `ui-redesign-phase0` | This plan and the pre-build review |
| R1 | `ui-shell` | Tokens, top bar, sidebar, sub-tabs, locked state, base components |
| R2 | `ui-palette` | Command palette, sliding indicator, motion, toasts, confirm dialog |
| R3 | `ui-dashboard` | Dashboard and checklist from live data |
| R4 | `ui-setup` | Guided Easy and Advanced setup |
| R5 | `ui-signatures` | Signatures list |
| R6 | `ui-settings` | Settings sub-tabs and read-only sign-in and hosting |
| R7 | `ui-operate` | Employees, rules, deploy and the directory page |
| R8 | `ui-designer` | Current designer restyle, gallery, blank template, social icons |
| R9 | `ui-review` | Independent post-build review and fixes |
| R10 | `ui-tokens-designer` | Published `--so-*` tokens and the swap pre-build review |
| R11 | `ui-designer-swap` | Vendor `signops-designer`, schema-2 compiler, social PNGs, drop EmailBuilder |
| R12 | later | Designer work the package does not cover: saved version history and test send |

Every PR updates `README.md` and the status table below, adds tests, and attaches before and after screenshots to the PR. No new environment settings were added. R11 documents in `.env.example` how `PUBLIC_BASE_URL` affects images in sent signatures.

### 5.1 Mapping from the brief

| Brief PRs | Handling |
|---|---|
| 1–5 | R1, R3, R6, R7 |
| 6 (deploy chooser docs) | Owned by #26 |
| 7 (wizard shell) | R4 builds an in-console guided setup on real APIs instead of stubbed endpoints |
| 8–14 (setup code, admin, secrets, lockdown, advanced backend, connect) | Owned by #27, #30, #31, #32 |
| 15 (CSV in wizard) | R4 reuses the existing CSV import; pre-import validation is deferred |
| 16 (IT sign-in prompt) | Checklist item and Settings status only; snoozing needs server state |
| D1–D10 | R11 covers most through `signops-designer`; R12 covers the rest |

### 5.2 Integration points with open PRs

| PR | Integration point |
|---|---|
| #26 | README edits here avoid the hunks #26 changes. |
| #27 | `static/setup.html` links `/static/styles.css`, so it inherits the tokens. R4 adds scoped styles for its `main.shell` layout. After #27 merges, the Setup checklist can read `/api/setup/status` and the mode chooser can call `/api/setup/mode`. |
| #30 | The "Add licensed users" step links to `/directory`. After #30 merges, that step is where the `/api/connect/*` flow belongs. |
| #31, #32 | Settings › Sign-in & hosting can show host details once those PRs expose them. |

## 6. Button inventory

The full 42-row wizard inventory and the designer inventory stay in the brief. Buttons that depend on unmerged backends arrive with those backends. This track ships:

| Screen | Buttons |
|---|---|
| Shell | Jump to, Locked / Unlocked, Sign out |
| Dashboard | Review drift, Open setup, checklist actions, Hide checklist (only when complete), View audit log |
| Setup | Start Easy setup, Start Advanced setup, Switch to Advanced setup / Back to Easy setup, Back, Continue, Skip for now, Save and continue, Choose CSV…, Import CSV, Download sample CSV, Finish setup |
| Signatures | New Signature, Start blank, Edit Signature, Edit Rules, More (Classic settings, View licensed users, Duplicate) |
| Settings | Save organization brand, Add brand kit, Delete (confirmed), Upload image, Publish new legal version |
| Employees | Inspect, Why?, Preview, Directory sync |
| Deploy | Download manifest, Open Gmail push, Pin template for a department (confirmed) |
| Dialogs | Cancel and an explicit action verb |

Disabled buttons in new screens show the reason as visible text.

## 7. Designer

Interim (R8): restyle `static/builder` with the tokens, make its layout gallery reachable, add a blank visual template, and repair the bundled social icons.

Swap (R11), after the published tokens land in R10:

1. A pinned, precompiled build of `signops-designer` lives in `static/designer/`. `static/designer-host.js` mounts it with `mountDesigner(root, options)`.
2. The server validates schema 2 (`app/visual_v2_parse.py`, `app/visual_v2_fields.py`) and compiles it (`app/visual_v2_compile.py`, `app/visual_v2_blocks.py`). Visual templates are compiled from the document on every render, and client HTML is ignored.
3. Classic and Raw HTML modes stay. `app/visual_v2_migrate.py` maps SignOps v1 documents to schema 2 on read; the API returns schema 2 and the next save stores it.

Acceptance criteria, met in R11:

- A blank template is offered in the gallery, on the list and in empty states.
- All eleven social platforms have self-hosted PNGs under `/static/designer/social/`, and sent signatures use absolute `https://` URLs to them. LinkedIn, X and website can follow each person's profile; the others take a fixed `https://` link.
- Visual mode has no raw HTML block, previews stay sandboxed, deliverability stays advisory and CSP is unchanged.

The package supplies the gallery, drag and drop, field chips, undo, narrow and dark previews, brand styling and reply layouts. Saved version history and test send need backend work and their own security review (R12).

## 8. Pre-build security and architecture review

### 8.1 Trust boundaries

| Surface | Current control |
|---|---|
| `/`, `/directory`, `/static/*` | Public. The HTML and JS hold no secrets or tenant data. |
| `/api/*` | Admin bearer token or IT sign-in session. Fails closed with 503 when neither is configured (`app/auth.py`). |
| IT sign-in | OIDC with an HttpOnly session cookie. Unsafe methods need `X-CSRF-Token` (`app/sso.py`). |
| Admin token in the browser | Held in module memory only. |
| Stored HTML | Shown only through `sandboxFrame()`: an iframe with `sandbox=""` and `srcdoc`. |
| CSP | `script-src 'self'`, `font-src 'self'`, `frame-ancestors 'none'` (`app/security_headers.py`). |

### 8.2 Threat model

| ID | Threat | Required control |
|---|---|---|
| T1 | XSS through signature, template or legal previews | Only `sandboxFrame()`. New modules join the HTML-sink ban. Tests cover escaping of merged values. |
| T2 | XSS through names in the palette, dashboard and lists | `el()` and `textContent` only. |
| T3 | CSP weakening | No change to `app/security_headers.py`. No inline scripts, handlers or remote assets. Icons are local files. |
| T4 | CSRF or a second request path | New modules call `api()` from `common.js` and never `fetch()` directly. |
| T5 | Session or token leakage | No `localStorage` or `sessionStorage`. Tokens never reach the DOM. |
| T6 | Auth bypass or fail-open | No new routes and no edits to auth code. Hiding panels is cosmetic; the API enforces access. |
| T7 | Data shown after locking | The palette and new screens expose tenant data only while the session is unlocked. Late responses are dropped after a lock. |
| T8 | Unintended actions from the palette or a hash link | Navigation only. Hash values must match a known panel. |
| T9 | Accidental destructive action | Confirm dialog that defaults to Cancel and states the impact. The server still authorizes. |
| T10 | Clickjacking | `frame-ancestors 'none'` and `X-Frame-Options: DENY` stay. |
| T11 | Designer swap imports unsafe HTML or remote assets | Covered by section 12; R11 must keep the controls. |

### 8.3 Architecture

The console stays vanilla ES modules served by FastAPI. New screens go in small modules that receive state and callbacks from `app.js`. `app.js` keeps ownership of state and auth. The designer is a precompiled bundle with no framework. R11 is the only PR that changes backend code, limited to visual templates (section 12).

### 8.4 Verdict

Proceed. The track is frontend-only and acceptable if T1–T10 hold in every PR. High findings from the post-build review (R9) must be fixed before the phase is reported ready.

## 9. Status

| PR | Status |
|---|---|
| R0 Plan and pre-build review | In review |
| R1 Tokens and shell | In review |
| R2 Command palette and feedback | In review |
| R3 Dashboard | In review |
| R4 Guided setup | In review |
| R5 Signatures list | In review |
| R6 Settings | In review |
| R7 Employees, rules, deploy, directory | In review |
| R8 Designer restyle | In review |
| R9 Post-build review | In review |
| R10 Published tokens and swap pre-build review | In review |
| R11 Designer package swap | In review |
| R12 Version history and test send | Not started |

## 10. Build notes

- **R1:** `static/shell.js` owns navigation. Tokens are in `static/styles.css` and `static/tokens.json`. The audit panel now also loads when it is the first screen after sign-in.
- **R2:** `static/palette.js` (navigation only, empty while locked), `static/confirm.js`, toast behaviour in `setStatus`, and `static/console.css` for new components.
- **R3:** `static/dashboard.js` renders from state already loaded plus `/api/audit`. Checklist items in `static/overview.js` are derived from live data. Hiding a finished checklist lasts for the page session.
- **R4:** `static/guide.js` and `static/setup-steps.js`. Steps call the same org, asset and CSV actions as the rest of the console. `main.shell` rules in `styles.css` restyle the `/setup` page from #27 without editing it.
- **R5:** `static/signatures.js` is the Signatures landing screen. Previews reuse `fillPreview()` (sandboxed). Duplicate posts a non-default copy to `/api/templates`. Start blank opens the designer on an empty visual document.
- **R6:** Brand kits and Internal domains are their own sub-tabs; each form patches only its own fields. `static/access.js` shows read-only sign-in and hosting status from `/auth/config`, `/api/providers` and state already loaded. Host details from #31 and #32 can be added to `accessSections()`.
- **R7:** `static/inspector.js` adds an employee drawer with the sandboxed stored signature; the brand kit picker moved into it. The rules draft banner is a floating toolbar and its flow is unchanged. Deploy lists channels first and confirms department pins. `static/directory-nav.js` adds section tabs to `/directory` without touching its auth code.
- **R8:** The designer bundle uses the console tokens. Layouts opens the gallery, with Blank template first and a confirm before replacing blocks. Social icons were redrawn. Visual saves no longer send client HTML, which the server had been rejecting.
- **R9:** Fixes from the independent post-build review. See section 11.
- **R10:** Adopted the published `signops-designer` tokens (`--so-*`) with console aliases. Pre-build review for the package swap is in section 12.
- **R11:** Vendored `signops-designer` at `static/designer/` (pin `e604329`). Python parses schema 2, migrates SignOps v1 on read, and compiles Outlook-safe HTML with absolute social PNG URLs. `@usewaypoint/email-builder` and `static/builder` are removed.
- **R11 migration:** v1 defaults, `external_only` flags and the v1 reply layout carry over. v1 CTA links that were `mailto:`, `tel:` or a non-link field are left out, because schema 2 links are https only. Existing visual templates pick up the new output on their next render.

## 11. Post-build security and architecture review

An independent reviewer checked R1–R8 against T1–T11. The first verdict was Fail: T1–T6, T8 and T10 passed, and T7 and T9 were partial. An earlier draft of this section reported a re-review Pass that had not run. A fresh independent re-review of the R9 fixes (commit `f487089`) returned **Pass**, with no High or security findings. Contact selection, detach-to-raw (merge fields, no sample data), and lock/unlock save targeting were probed and hold. CSP is unchanged.

| Severity | Finding | Outcome |
| --- | --- | --- |
| High | Selecting a Contact block crashed the designer | Fixed; an error boundary now contains designer failures |
| High | Detaching to raw HTML stored preview HTML with sample data | Fixed; detaching uses the server-compiled body with merge fields |
| High | After a relock, the designer could overwrite another template (pre-existing) | Fixed; the designer holds its own template id |
| Medium | Some starter layouts had no legal notice block | Fixed; each has one, and designs without one show a warning |
| Medium | New screens could render after locking | Fixed; rendering requires an unlocked session |
| Medium | Inspector preview was stale after a brand kit change | Fixed |
| Medium | Footer-only notice channels counted as delivery | Fixed |
| Medium | Visual saves kept a stale compact reply | Fixed; the server recompiles it |
| Medium | The preview stayed blank after adding content to a blank template (found while testing R9) | Fixed; the preview frame is no longer hidden |
| Low | Unsaved designer edits were lost silently | Fixed with a confirm and a reload warning |
| Low | Layouts skipped the raw-to-visual confirmation | Fixed |
| Low | Duplicating a detached template lost its visual snapshot | Fixed |
| Low | Saving one organization form cleared edits in the other | Fixed |
| Low | Local logos could be blocked by CSP in the designer | Fixed with a same-origin path |
| Low | Older panels keep their contents after locking | Accepted for now: unsaved drafts are kept on purpose. The organization name in the header resets |
| Low | The designer canvas differs from the server output | Partly fixed; full parity is required of R11 |

Also fixed in R9 (from review notes): restore now prefers the current design, the detach dialog says when saved raw HTML will be replaced, and new CTA blocks reuse a call to action already set on the template. If the second request of a detached duplicate fails, a visual copy remains in the list.

## 12. Pre-build security and architecture review (designer package swap)

`signops-designer` is published on its `main` branch (commit `e604329`). R11 vendors that package and replaces the React EmailBuilder bundle. This review is required before that work because sent signature HTML changes.

### 12.1 Trust boundaries

| Surface | Required control |
|---|---|
| Designer JS/CSS | Served only from `/static/designer/` on this origin. CSP stays `script-src 'self'` and `font-src 'self'`. |
| Stored `visual_json` | Untrusted input. Server parses fail-closed; unknown types and versions are refused. |
| Client `renderHtml()` / canvas HTML | Preview and editor only. Never persisted as `html_body`. Visual saves send JSON; the server compiles. |
| Sent HTML | Built by the Python compiler. Saves sanitize the tokenized body. Each render compiles again, merges escaped token values and then runs `sanitize_signature`. |
| Social icon PNGs | Hosted by SignOps under `/static/designer/social/`. Sent HTML uses absolute `https:` URLs derived from `PUBLIC_BASE_URL`. |
| Legal notices | Still injected as sanitized `LegalNotice.body_html` with the hidden dedup marker. Designer legal text is placement, not a second HTML source. |

### 12.2 Threats added or changed by the swap

| ID | Threat | Required control |
|---|---|---|
| T11a | Client HTML (with sample data or relative image URLs) is stored and sent | Visual save payload keeps `html_body: null`, and the server ignores any `html_body` or `compact_html` sent for a visual template. Detach uses the server-compiled body. Tests assert merge fields and refuse sample names. |
| T11b | `javascript:` / `data:` / `http:` links or images reach a mailbox | Server validation accepts only `https://` links with a fixed host, or one whole link field (`website_url`, `linkedin_url`, `x_url`, `cta_url`). Images are `https://`, `{{logo_url}}`, `{{photo_url}}` or a same-org `/assets/{org}/{file}` path, which the compiler makes absolute. `sanitize_signature` is the last gate. R11 tightened this from the pre-build wording, which also allowed `mailto:` and `tel:`. |
| T11c | Token values break out of attributes or text | Every merged value is HTML-escaped. URL tokens also pass the https filter. Unknown `{{tokens}}` are refused on save. |
| T11d | Schema confusion (SignOps v1 vs designer v1 vs schema 2) | Detect SignOps documents by `version` + `root`/`blocks`. Migrate to schema 2 on read. Designer `loadDocument` never sees raw SignOps JSON. |
| T11e | Custom `data:` photo/logo uploads bypass asset checks | Uploads go through `/api/assets` and become same-org `/assets/…` https URLs. External `https://` images without merge fields are also allowed. Data URLs are dropped by the send sanitizer. |
| T11f | Cross-org asset references in the new tree | `app/visual_assets.py` walks every block and refuses asset paths and ids from another organization. |
| T11g | Outlook / client breakage from non-table HTML | Python compiler emits 480px table-based HTML with inline styles. Tests check the structure and save every gallery layout. |
| T11h | `@usewaypoint/email-builder` / `insane` remain reachable | Delete `static/builder` and the Dependabot dependency in the same PR. |

### 12.3 Architecture decisions

1. **Vendor a pinned build** of `designer.js`, `designer.css` and social PNGs under `static/designer/`. The production image has no Node. Record the upstream commit SHA and add a rebuild-and-diff CI job. SignOps-specific changes are kept in `static/designer/adapter/` and applied at build time. Upstream is public, so whenever a change touches the designer, `designer-bundle` fetches the pinned commit anonymously, rebuilds it and compares the output. Other pull requests report the required `rebuild-and-diff` check without rebuilding.
2. **Python owns the send path.** Port schema-2 parse, SignOps-v1→v2 migration, and a token-preserving compiler. Do not call Node at request time. The browser may use `renderSignature` for the canvas only.
3. **Keep Classic and Raw HTML** in SignOps chrome. `mountDesigner` replaces the visual editor only.
4. **Drop `@usewaypoint/email-builder`** and its transitive `insane` dependency with the swap.

### 12.4 Verdict

Proceed with R11 under the controls above. High findings from the post-build review of R11 must be fixed before the phase is reported ready.

### 12.5 Post-build review (R11)

Independent reviewers checked the swap. The first review failed, and a second independent review of commit `4f590ac` also failed. Neither found XSS or CSP weakening. An earlier draft of this section reported a passing re-review that had not happened; this section replaces it.

| Finding | Severity | Resolution |
|---|---|---|
| Gmail bulk push used the classic renderer only (pre-existing) | High | `desired_signature` uses `render_employee`. |
| CI still referenced `static/builder` | High | Tests and workflows point at `static/designer`. |
| Most gallery layouts dropped the legal notice | High | Every non-blank layout gets a Legal block; designs without one show a warning. |
| `external_only` and the reply legal notice were lost after opening a migrated template | High | The server is the only migrator, and the designer keeps the flag and offers a toggle. |
| A failed save showed "Saved" | High | The designer waits for the server and shows "Not saved" on failure. |
| The Raw HTML editor, detach and restore were missing | High | `static/designer-host.js` provides them, with confirmations. |
| Designer shortcuts acted while the designer was hidden | Medium | Shortcuts apply only inside the visible designer. |
| Client `compact_html` could be sent for visual templates (pre-existing) | Medium | Visual bodies always come from the compiler. |
| Sent legal notices used the legacy dedup marker (pre-existing) | Medium | One resolver for the notice and marker; visual templates compile on every render. |
| `/assets/…` images failed to save, and the cross-org check was wrong and bypassable | Medium | Exact `/assets/{org}/{file}` paths, owned assets only, made absolute at compile. |
| Blank and preset layouts produced an empty reply | Medium | An empty reply layout falls back to the full layout. |
| The legal block showed editable text that was never sent | Medium | The block is read-only and shows the active notice. |
| Many designer controls had no effect on sent HTML | Medium | The compiler honours the controls shown; the rest are hidden. |
| Uploads produced `data:` URLs | Medium | Uploads go through `/api/assets`. |
| Extra social profile fields had no data | Medium | Those networks take a fixed `https://` link. |
| The save sanitizer stripped collapse markers | Medium | Markers survive in template bodies only. |
| CI never rebuilt the bundle | Medium | Every file is hashed, and CI rebuilds the pinned commit and compares the output. |
| Low findings: collapse leftovers, lost edits, oversized images and dividers, `<div>` wrappers, 500s on malformed input, tokens in URL hosts, misleading canvas data, non-https `PUBLIC_BASE_URL`, migration block cap, build script and license hygiene, stale docs | Low | Fixed. Local `http://127.0.0.1` installs still compile icons against that host, which `.env.example` documents. |

A third independent review, of commit `1f9c98a`, returned **Pass with notes**. It confirmed that all six High findings are fixed and found no new High, XSS or CSP issue.

| Finding | Severity | Resolution |
|---|---|---|
| CI skipped the rebuild while upstream was private | Medium | Fixed after the review. Upstream is public and `designer-bundle` rebuilds and compares whenever the designer changes. |
| A saved design could grow past the size limit and fail later | Low | Fixed; the normalized size is checked. |
| Unusual v1 ids and malformed v1 children | Low | Fixed. |
| Migrated column layouts had an empty reply; row-level `external_only` was easy to lose | Low | Fixed; replies include blocks from columns and the flag sits on each block. |
| Remaining ways around the cross-org check | Low | Fixed; no merge fields inside image URLs and hosts are normalized. |
| Preview could show a notice that is not sent; small canvas gaps; docs drift | Low | Fixed. |
| Migrated `mailto:` and `tel:` buttons lose their link without a warning in the UI | Low | Open; disclosed in the README. |
| Many badge icons can reach the 10,000-character limit; migrated logos have no height cap | Low | Open. Badge markup was trimmed. |
