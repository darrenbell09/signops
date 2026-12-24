# SignOps 2c: Assignment rules, screen spec (Studio)

Status: build-ready UX spec for slice 2c. Source of truth for behavior: the 2c design doc (cited as "doc §n"). Where the doc is silent, the call is marked **Studio call**.
Repo read: `darrenbell09/signops` @ `81700dc`. The console lives in `static/` at the repo root (`index.html`, `app.js`, `directory.html`, `directory.js`, `styles.css`), not `app/static`.

## 0. Ground rules

**Terms (use exactly):**

| Say | Never say |
|---|---|
| licensed users (= active synced users, doc §6) | seats, licences, mailboxes (when you mean people) |
| group rule, OU rule, override, org default | policy, assignment policy |
| Review and apply | publish, deploy, save (for rules) |
| draft | unsaved changes |
| pending drift | out of sync |

- Every screen that applies rules repeats one line: **"Applying rules changes the template stored for each user. Mailboxes don't change until you run a push."** (doc §8 last line).

**Reuse only what exists in `static/`. No new design system.**

| Need | Existing pattern (class / element) |
|---|---|
| Tab | `nav.tabs > button.tab[data-tab="rules"]`, panel `section.panel#panel-rules` |
| Page title, intro | `h1`, `p.lede` |
| Section heading | `h2` (as in `directory.html`) |
| Banner / feedback ("toast") | `p.status` / `.status.ok` / `.status.err` (the single `#status` line) plus inline `.status` blocks inside the panel for persistent banners |
| Tables | `div.table-wrap > table`, `th`, `td`; empty text `p.empty` |
| Cards, meta text | `.card-list`, `.card`, `.card .meta` |
| Source badge | `span.badge` ("Google", "M365") |
| Buttons | `.btn`, `.btn.primary`, `.btn.ghost` |
| Forms | `.inline-form`, `.grid-form`, `label > input/select`, `.check`, `.checks` |
| Expandable detail | `details > summary` (as in Gmail preview diff) |
| Count confirm | Gmail push pattern: "Type the number … to confirm" `input[type=number]` + primary button disabled until exact match |
| Rendering directory data | `textContent` only (directory.js rule): names, paths and audit detail come from outside |

**Studio call: the one new primitive.** The console has no drawer, modal or toast. Screens 2 and 4 use a native `<dialog class="drawer">` opened with `showModal()` (free focus trap, Esc to close, `::backdrop`). CSS is ~15 lines using existing tokens only: `var(--panel)` background, `var(--line)` left border, `var(--shadow)`, right-anchored, `width:min(520px,100vw)`, `height:100vh`, `padding:28px`. Footer buttons reuse `.btn`. No toasts: results go to `#status`.

**Permission model (all screens).** Every 2c route is behind `require_admin` (doc §3). There are no roles until 2e, so "permission denied" means a missing, wrong or expired admin token → HTTP 401/403. Handling is the existing one: clear `adminToken`, show `#authForm`, `#status.err` = "Admin token required. Unlock to manage assignment rules." Draft state in memory is kept until reload, so re-unlocking does not lose the draft.

## 1. User jobs

1. Give a team its own signature template by pointing a group (Google or M365) or a Google OU at a template.
2. Decide who wins when a person is in several groups (priority order).
3. See exactly which licensed users change, from what to what, and why, before anything is stored.
4. After a directory sync, catch and apply drift (movers, deleted groups, reactivated users).
5. Answer "why does this person have this template?" and pin or unpin one person.
6. Prove later what changed, when, and under which rule set (audit).

## 2. IA and flow

**Tabs** (Studio call on order: after People, because rules act on people):
`Organization · Legal notice · Template · People · Assignment rules · Assets · Rollout · Preview & export · Audit log`

- **Assignment rules** (new): screens 1, 2 (dialog), 3 (in-panel view).
- **People** (existing): screen 6 columns; row action opens screen 4 (dialog).
- **Audit log** (new tab, **Studio call**, see conflicts): screen 5. The console has no audit UI today; `/api/audit` exists but returns the last 50 events unfiltered.

**Flow**

```
[1 Rules overview] --Add rule / Edit--> [2 Rule dialog] --"Add to draft"--> [1 + Draft banner]
        ^                                                                     |
        |                                                        "Review changes"
        |                                                                     v
        +--"Back to rules (keep draft)"-- [3 Review changes] --Apply (type N)--> [3 Applied]
                                                 |                               |  "Preview Gmail push" -> /directory#gmailPush
                                    409 stale -> "Preview again"                 |  "View in audit log"  -> [5 Audit, filter=Rules, plan=#id]
[Sync runs] -> rule_drift_detected -> [1 + Drift banner] -> "Review drift" -> [3] (same flow, no draft)
[6 People] --"Why?"--> [4 Why this template] --Set/Clear override (inline from→to confirm)--> [6 updated]
```

## 3. Screen 1: Rules overview

**Purpose.** One place to see and reorder every rule, in precedence order, and to start a review.

**Layout (Google or mixed org)**

```
Assignment rules
Which signature template each licensed user gets. First match wins: override > group rule > OU rule > org default.
Applying rules changes the template stored for each user. Mailboxes don't change until you run a push.

┌ .status (drift) ───────────────────────────────────────────────────────────────┐
│ Directory sync on 21 Oct, 14:05: 12 licensed users would change, 1 rule's group │
│ no longer exists.                                          [Review drift]       │
└─────────────────────────────────────────────────────────────────────────────────┘
┌ .status (draft) ───────────────────────────────────────────────────────────────┐
│ Draft: 3 rule changes, not applied.      [Discard draft]  [Review changes ▸]    │
└─────────────────────────────────────────────────────────────────────────────────┘

Group rules                                                         [+ Add group rule]
Highest priority wins when a user is in more than one group.
┌ table-wrap ─────────────────────────────────────────────────────────────────────────────┐
│ #  │    │ Source │ Group                         │ Template   │ Members │ Governs │ Status   │      │
│ 1  │ ⠿ ▲▼│ Google │ Sales leadership             │ Sales      │ 14      │ 14      │ Enabled  │ Edit │
│    │    │        │ sales-leads@acme.com          │            │         │         │          │      │
│ 2  │ ⠿ ▲▼│ M365   │ Legal                        │ Legal      │ 9       │ 9       │ Enabled  │ Edit │
│ 3  │ ⠿ ▲▼│ Google │ Partners (deleted in Google) │ Partner    │ —       │ 0       │ Missing  │ Fix  │
│ 4* │ ⠿ ▲▼│ Google │ Support                      │ Support    │ 22      │ —       │ Draft    │ Edit │
└──────────────────────────────────────────────────────────────────────────────────────────┘

OU rules (Google Workspace)                                    [Filter OUs…]  [Expand all]
Nearest OU with a rule wins. Group rules beat OU rules.
┌ table-wrap ─────────────────────────────────────────────────────────────────────────────┐
│ OU                         │ Users here │ Rule           │ Sub-OUs  │ Effective   │        │
│ All Google users (/)       │ 3          │ Corporate      │ Inherit  │ Corporate   │ Edit   │
│ ▾ /Sales                   │ 40         │ Sales          │ Inherit  │ Sales       │ Edit   │
│   ▸ /Sales/EMEA            │ 18         │ —              │          │ Sales (from /Sales) │ Add rule │
│ ▸ /Engineering             │ 61         │ —              │          │ Corporate (from /)  │ Add rule │
└──────────────────────────────────────────────────────────────────────────────────────────┘

Org default
┌ table-wrap ─────────────────────────────────────────────────────────────────────────────┐
│ Org default  │ Everyone no rule or override matches, incl. CSV users │ Corporate │ Governs 211 │ Change │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

**M365-only org.** The "OU rules" `h2`, helper and table are **not rendered** (no placeholder, no "not available" text). The lede precedence line reads: "First match wins: override > group rule > org default." Group rules show only the M365 badge. The default row helper reads "Everyone no rule or override matches, incl. CSV users".

**Google-only org.** As drawn. Group rows show only Google badges.

**Mixed org (both synced).** As drawn; the OU section header says "(Google Workspace)" and the helper adds: "M365 users never match OU rules."

**Studio call: when the OU section shows.** Render it if the Google provider is configured in `/api/directory/status` **or** the mirror holds any `kind=orgunit` group. Otherwise hide it.

**Components and controls**

| Control | Behavior |
|---|---|
| Drag handle `⠿` | Pointer drag reorders group rules. Priority renumbers 1..n live. Change is draft only. |
| `▲` / `▼` buttons | `.btn.ghost`, `aria-label="Move Sales leadership up"`. Disabled at the ends. After a move, focus stays on the moved row's same button; a visually hidden `aria-live="polite"` region says "Sales leadership moved to priority 2 of 6." Keyboard: Tab to button, Enter/Space. |
| Edit / Fix / Add rule | Opens screen 2 prefilled. "Fix" on a missing rule opens screen 2 with the picker focused and a note (see screen 2). |
| Status column | `Enabled`, `Disabled`, `Missing` (group or OU deleted; `missing` flag), `0 members` (warning), `Draft` (added or edited in this draft), `Will be deleted` (struck-through row, draft). |
| OU tree | Rows built client-side from mirrored OU paths (`name` = full path). Depth 0–1 expanded by default; `▸/▾` toggles; "Expand all". "Filter OUs…" filters by path substring and auto-expands ancestors. Root `/` label is "All Google users (/)". |
| Sub-OUs column | "Inherit" (`include_sub_ous=true`) or "This OU only". |
| Effective column | Template a user placed directly in this OU gets from OU rules + default, ignoring groups and overrides. Computed client-side from the **draft** rule set by nearest-ancestor walk; shows "(from /Sales)" when inherited. |
| Change (default row) | Opens screen 2 in "Org default" mode (template picker only). Draft only. |
| Discard draft | Inline confirm in the banner: "Discard 3 draft changes? [Discard] [Keep editing]". |
| Review changes ▸ | Calls preview with the full draft set → screen 3. |
| Review drift | Calls preview with no body (re-evaluate current rules) → screen 3. |

**Counts (Studio call).** "Members" = live member count; "Governs" = users whose stored assignment currently names this rule (doc §3 `GET /api/rules`). Draft rows show "—" in Governs: projected counts only exist after a preview. Rows are dense: one line plus a muted second line (`.meta`) for group email.

**States**

| State | What shows |
|---|---|
| Loading | Each `table-wrap` shows one row "Loading rules…" in `.empty`. Buttons disabled. |
| Empty (no rules, any org) | Group table replaced by `p.empty`: "No group rules. Everyone gets the org default unless they have an override." OU table still lists OUs with "Add rule" (Google). Default row always present. |
| No directory synced | `p.empty` above group table: "No groups yet. Run a directory sync to list groups and OUs." with `a.btn.ghost[href="/directory"]` "Directory sync". "+ Add group rule" disabled with `title` = same text. |
| Populated | As wireframe. |
| Draft present | Draft banner (`.status`, neutral). `beforeunload` prompt: browser default. Draft rows show Status "Draft". |
| Drift present | Drift banner (`.status`, neutral) above draft banner. If both: "Review changes" includes drift users (preview diffs against stored, doc §3); drift banner text adds "Your draft review will include these." |
| Missing rule(s) | Row Status "Missing", Members "—", Governs "0", label shows `group_label` + " (deleted in Google)" / " (deleted in Microsoft 365)". Row action "Fix". |
| Rule on unsynced source | Status "Source not synced" (e.g. M365 rule after M365 provider removed). |
| Rules changed elsewhere (**Studio call**) | On "Review changes", re-GET `/api/rules`; if `rules_version` differs from the version the draft started from: inline `.status.err`: "Rules were changed by another apply since you started this draft. Reviewing will replace them with your draft." Buttons: "Discard draft and reload" / "Review my draft anyway". |
| Load error | `#status.err`: "Couldn't load assignment rules: {detail}. [Retry]". Tables keep last good data if any. |
| Permission denied | Global pattern (§0). |
| Large lists | 60+ group rules: no paging (order must be visible end to end); table header sticky inside `.table-wrap` (`max-height:60vh; overflow:auto`). OU tree 500+ nodes: collapsed beyond depth 1 plus filter. |

**Copy**

| Element | Copy |
|---|---|
| Title | Assignment rules |
| Lede | Which signature template each licensed user gets. First match wins: override > group rule > OU rule > org default. |
| Push line | Applying rules changes the template stored for each user. Mailboxes don't change until you run a push. |
| Drift banner | Directory sync on {date time}: {N} licensed users would change{, M rules point at groups or OUs that no longer exist}. **[Review drift]** |
| Draft banner | Draft: {n} rule changes, not applied. **[Discard draft] [Review changes]** |
| Group helper | Highest priority wins when a user is in more than one group. |
| OU helper | Nearest OU with a rule wins. Group rules beat OU rules. |
| Default helper | Everyone no rule or override matches, including CSV users. |
| Missing tooltip | This group no longer exists in the directory. The rule matches no one. Its users fall to the next rule after you review and apply. |
| 0 members tooltip | No active licensed users in this group. |

**API / data**

- `GET /api/rules` (doc §3): ordered group rules, OU rules, `missing`, live member count, governs count, org default. **Additions (Studio call):** `rules_version` (hash of current rules + default, same inputs as the fingerprint's first part) and `drift: {changes, orphaned, detected_at} | null` from the latest `rule_drift_detected` event. Reason: computing drift with `POST /api/rules/preview` on page load writes a plan row every visit.
- `GET /api/directory/groups` for the OU tree and picker. **Addition:** `external_id` on `DirectoryGroupOut` (rules key on it, doc §2).
- `GET /api/directory/status` for which providers are configured.
- `GET /api/templates` for names.

## 4. Screen 2: Add/edit rule (dialog drawer)

**Purpose.** Create or change one rule. Output goes into the in-page draft only.

```
┌ dialog.drawer ─────────────────────────────────────────┐
│ Add group rule                                     [✕] │
│                                                        │
│ Source        (•) Google Workspace  ( ) Microsoft 365  │
│ Kind          (•) Group  ( ) Org unit      ← Google only│
│                                                        │
│ Group                                                  │
│ [ Search name or email…                         ]     │
│ ┌ table-wrap (max 8 rows, scroll) ────────────────┐   │
│ │ ( ) Sales leadership  sales-leads@acme.com  14  │   │
│ │ ( ) Sales EMEA        sales-emea@acme.com   18  │   │
│ │ (•) Support           support@acme.com      22  │   │
│ └─────────────────────────────────────────────────┘   │
│                                                        │
│ Template                                               │
│ [ Support                                   ▾ ]       │
│ ┌ card ─ preview ────────────────────────────────┐    │
│ │  (signature render, sample person)             │    │
│ └────────────────────────────────────────────────┘    │
│                                                        │
│ [x] Include sub-OUs        ← OU rules only             │
│ [x] Enabled                                            │
│                                                        │
│ Priority: added at the bottom (6 of 6). Reorder on     │
│ the rules list.                                        │
│ ────────────────────────────────────────────────────── │
│ [Delete rule]                 [Cancel] [Add to draft]  │
└────────────────────────────────────────────────────────┘
```

**Modes**

| Mode | Title | Fields |
|---|---|---|
| New group rule | Add group rule | Source, Kind=Group, picker, template, enabled |
| New OU rule (from tree "Add rule") | Add OU rule | Source fixed Google, Kind fixed Org unit, OU prefilled and read-only, template, include sub-OUs, enabled |
| Edit | Edit rule: {label} | Source, kind, group locked (one rule per group, doc §2 unique key); template, toggles editable |
| Fix missing | Point rule at another group | Picker focused; note `.status`: "{label} no longer exists. Pick a replacement or delete the rule." |
| Org default | Change org default | Template picker only; helper "Applies to everyone no rule or override matches." |

**Controls and rules**

- **Source radios:** only configured/synced sources are enabled. M365-only org: Source fixed "Microsoft 365", Kind row hidden.
- **Kind:** "Org unit" only for Google. Selecting it swaps the picker to OU paths and shows "Include sub-OUs".
- **Picker:** client-side filter over mirrored groups of the chosen source/kind (name, email or path; member count). Groups that already have a rule are listed disabled with "Has a rule" (unique key). Debounce 150 ms. 1,000+ groups: show first 200 matches, footer "Showing 200 of 1,240. Refine your search."
- **Template select:** all templates; default template marked "(org default)". **Preview card:** see API note; fallback shows a text summary from `TemplateOut`: "Logo · Photo · CTA: Book a demo · LinkedIn".
- **Include sub-OUs:** default on (doc §1, §9). Helper: "On: users in child OUs without their own rule get this template. Off: only users placed directly in this OU."
- **Enabled:** helper "Disabled rules are kept but match no one."
- **Delete rule** (edit only, `.btn.ghost` with `--err` text color via existing `.status.err` color var): marks the row "Will be deleted" in the draft. No confirm needed; it's a draft.
- **Add to draft / Update draft:** validates, closes dialog, returns focus to the triggering row button, `#status.ok`: "Added to draft. Nothing changes until you review and apply."
- **Cancel / Esc / ✕:** closes; if fields changed, inline line above footer: "Discard changes to this rule? [Discard] [Keep editing]".

**States**

| State | What shows |
|---|---|
| Loading groups | Picker table row "Loading groups…" |
| No groups for source | `p.empty`: "No {Google Workspace / Microsoft 365} groups synced. Run a directory sync first." + link "Directory sync" |
| No search match | `p.empty`: "No groups match "{q}"." |
| Validation | Inline under field (`.meta` in `--err`): "Pick a group." / "Pick a template." / "This group already has a rule. Edit that rule instead." |
| Empty group picked | Warning `.status` in drawer: "This group has no active licensed users. The rule will match no one until members are added." Add stays enabled (doc §5: warning, not error). |
| Template same as resolved for all members | No warning (preview will show 0 changes). |
| Permission denied | Global pattern; drawer closes, draft kept. |

**API / data:** none written. Reads `GET /api/directory/groups`, `GET /api/templates`. **Thumbnail:** no template preview route exists today. **Studio call:** add `GET /api/templates/{id}/preview` rendering a fixed sample person (no real user data); until it ships, show the text summary.

## 5. Screen 3: Review changes and apply

**Purpose.** Show exactly which licensed users change, from → to, and why; apply only on an exact count.

Rendered inside `#panel-rules` replacing the overview (overview hidden, draft kept). `h1` changes; "◂ Back to rules (keep draft)" `.btn.ghost` at top.

```
Review changes                                              ◂ Back to rules (keep draft)
Plan #418 · previewed 14:32 · expires in 13:41

┌ .status (large change, only if >25% of active users or >50) ────────────────────┐
│ Large change: 812 of 1,904 licensed users (43%) would get a different template. │
└──────────────────────────────────────────────────────────────────────────────────┘
┌ card-list ──────────────────────────────────────────────────────────────────────┐
│ [37 licensed users change]  [1,867 unchanged]  [4 matched 2+ group rules]        │
│ [1 rule points at a missing group]  [1 rule matches 0 users]                     │
└──────────────────────────────────────────────────────────────────────────────────┘
By template                       By source
 Corporate → Sales      22         Google   31
 Corporate → Support    12         M365      6
 Partner   → Corporate   3   (click a row to filter)

[Search name or email…] [From: any ▾] [To: any ▾] [Source: any ▾] [Flag: any ▾]  [Export CSV]
┌ table-wrap ─────────────────────────────────────────────────────────────────────────────┐
│ Name         │ Email            │ From      │ To      │ Reason                   │ Flags              │ Gmail push │
│ Ana Ruiz     │ ana@acme.com     │ Corporate │ Sales   │ Group rule #1 Sales lead │ Matched 2 rules,   │ Eligible   │
│              │                  │ (default) │ (rule)  │                          │ won by priority    │            │
│ Ben Okafor   │ ben@acme.com     │ Partner   │ Corporate│ Org default (rule        │ Directory change   │ M365       │
│              │                  │ (rule)    │ (default)│ "Partners" missing)     │                    │            │
└──────────────────────────────────────────────────────────────────────────────────────────┘
Showing 1–37 of 37                                        [◂ Prev] Page 1 of 1 [Next ▸]

Applying rules changes the template stored for each user. Mailboxes don't change until you run a push.
┌ inline-form ─────────────────────────────────────────────────────────────────────┐
│ Type the number of licensed users that will change to confirm  [    ]            │
│                                                   [Apply 37 changes] (disabled)   │
└──────────────────────────────────────────────────────────────────────────────────┘
```

**Components**

- **Summary cards:** `evaluated`, `changes`, `conflicts` (multi-group), `orphaned_rules`, plus 0-member rules and unsynced-source rules from preview warnings (doc §3).
- **Breakdowns:** two small tables, from→to pairs and by source, sorted by count desc. Click sets the table filter.
- **Table columns:** Name, Email, From (template name + muted source `override|rule|default`), To (same), Reason (`rule id + label`, `override`, `default`), Flags (`multi_group` → "Matched 2 rules, won by priority"; **Studio call** `drift` → "Directory change"), Gmail push (`gmail_eligible` → "Eligible"; M365 users → "M365"; ineligible Google → "Not eligible").
- **Filters:** search (name/email substring), From, To, Source, Flag. Server-side.
- **Paging:** 100 per page, server-side via `GET /api/rules/plans/{id}`. Sort: email asc (**Studio call**).
- **Export CSV:** all items of the plan, all pages, ignoring filters; columns `name,email,source,from_template,from_source,to_template,to_source,reason,flags,gmail_eligible`. Filename `signops-rule-plan-{id}.csv`.
- **Countdown:** mm:ss from `expires_at` (15 min). At 0 → Expired state.
- **Confirm form:** existing Gmail pattern. Button disabled until `Number(input) === changes`. Button label carries the number.

**Studio call: 0 changes.** If the draft changes rules but no user (e.g. reorder with no overlap), the input is replaced by text "No licensed users change. Applying stores the new rule set." and the button reads "Apply rules (0 changes)", sending `{confirm: 0}` (doc §3: N must equal `changes`).

**States**

| State | What shows |
|---|---|
| Previewing | `#status`: "Evaluating rules for {n} licensed users… Nothing is written." Back button enabled. |
| Populated | As wireframe. |
| Drift-only review | Title "Review drift"; subtitle "No rule changes. These licensed users' stored templates no longer match the current rules." |
| 0 changes, no rule change | `p.empty`: "Nothing to apply. Every licensed user already has the template these rules give them." Only "Back to rules". |
| Large list (e.g. 5,000) | Same table, paged 100; summary and breakdowns carry the totals; search/filters server-side; CSV for the full list. Confirm number shown with thousands separator in text, typed without ("Type 5000"). Input accepts "5,000" and "5000" (**Studio call**: strip commas/spaces before compare). |
| Large change | `.status` warning banner above summary (doc §3 threshold). Not an extra toggle. |
| Applying | Button disabled, label "Applying…", `#status`: "Applying {N} changes…" |
| Applied | View swaps to result (below). |
| Stale (409 `stale`) | `.status.err` replaces the confirm form: "The directory or rules changed since this preview (a sync ran, another plan was applied, or an override was edited). Nothing was applied." **[Preview again]** (re-runs preview with the same draft). Table stays visible, dimmed (`opacity:.55`). |
| Expired | `.status.err`: "This preview expired after 15 minutes. Nothing was applied." **[Preview again]** |
| Confirm mismatch (400) | Inline under input: "That number doesn't match. Type {N}." (Client should prevent; this is the server guard.) |
| Already used | `.status.err`: "This preview was already applied or claimed. Nothing more was written." **[Back to rules]** |
| Preview error | `#status.err`: "Couldn't preview: {detail}." e.g. "Rule references an unknown template." **[Back to rules]** |
| Permission denied | Global pattern; plan stays valid until expiry, re-unlock and re-read. |

**Applied result**

```
Rules applied
Plan #418 applied 14:36. 37 licensed users now have a new stored template.
Mailboxes don't change until you run a push.

[Preview Gmail push]   [View in audit log]   [Back to rules]
31 Google users: push from Directory sync › Gmail signature push. Only changed signatures show as updates.
6 Microsoft 365 users: delivered by the Outlook add-in (2d, coming).
```

- "Preview Gmail push" → `/directory#gmailPush` (existing page; target "All Google Workspace users"; doc §3 says unchanged mailboxes show as `unchanged`).
- Hide the Google line if 0 Google users changed; hide the M365 line if 0 M365 users.
- Draft is cleared; overview reloads.

**Copy**

| Element | Copy |
|---|---|
| Title | Review changes / Review drift |
| Subtitle | Plan #{id} · previewed {time} · expires in {mm:ss} |
| Large change | Large change: {N} of {total} licensed users ({p}%) would get a different template. |
| Confirm label | Type the number of licensed users that will change to confirm |
| Button | Apply {N} changes |
| Push line | Applying rules changes the template stored for each user. Mailboxes don't change until you run a push. |
| Success `#status.ok` | Applied plan #{id}: {N} licensed users updated. No mailbox was changed. |

**API / data**

- `POST /api/rules/preview` body: `{group_rules:[{id?, source, group_external_id, template_id, enabled}] (array order = priority), ou_rules:[{id?, group_external_id, template_id, include_sub_ous, enabled}], default_template_id}`; omit body for drift. Returns plan id, `expires_at`, summary counts, warnings, first page of items (doc §3).
- `GET /api/rules/plans/{id}?page=&page_size=100` (doc §3, paginated). **Additions (Studio call):** query `q, from_template_id, to_template_id, source, flag`; response `breakdown_by_pair`, `breakdown_by_source`; item fields `name`, from/to template **names**.
- **Addition (Studio call):** `GET /api/rules/plans/{id}/items.csv` (streams all items; same auth). Without it the client pages through all items, which is slow at 5,000.
- **Addition (Studio call):** `drift` value in item `flags` when the change comes from the current rules (not the draft). The doc's diff already computes both sets.
- `POST /api/rules/plans/{id}/apply` `{confirm: N}`; 409 stale, plus expired / confirm_mismatch / already_used (doc §4 `rules_apply_refused` reasons). **Ask backend:** return the reason as `detail.code` like 2b does, so the UI can pick the copy.

## 6. Screen 4: "Why this template?" (dialog drawer)

**Purpose.** Show one person's resolution path and let IT set or clear an override.

Opened from People row "Why?" and from a Review table row (name link).

```
┌ dialog.drawer ─────────────────────────────────────────┐
│ Why this template?                                 [✕] │
│ Ana Ruiz · ana@acme.com · Google · /Sales/EMEA         │
│                                                        │
│ Stored template: Sales  (assigned by Group rule #1,    │
│ 14 Oct 09:12)                                          │
│                                                        │
│ Resolution, first match wins                           │
│ ┌ table-wrap ────────────────────────────────────────┐ │
│ │ 1 Override        │ none                 │  —      │ │
│ │ 2 Group rule #1   │ Sales leadership     │ Sales ✓ │ │  ← winner, bold
│ │   Group rule #4   │ Support              │ Support │ │  ← matched, lost on priority
│ │ 3 OU rule         │ /Sales (inherited)   │ Sales   │ │
│ │ 4 Org default     │                      │ Corporate│ │
│ └────────────────────────────────────────────────────┘ │
│ Matched 2 group rules; won by priority.                │
│                                                        │
│ Override                                               │
│ [ Choose template ▾ ]                  [Set override]  │
│ ────────────────────────────────────────────────────── │
│                                              [Close]   │
└────────────────────────────────────────────────────────┘
```

**Rows:** the four precedence levels always shown in order. Each level lists every matching rule; the winner is bold with "✓" and `aria-current="true"`; non-matching levels show "none" / "no match". M365 user or M365-only org: the OU row is omitted (not "n/a"). CSV user: group and OU rows omitted, note "CSV users have no groups: only an override or the org default applies."

**Set override flow (inline confirm, Studio call)**

1. Pick template → "Set override".
2. Inline `.status` replaces the button row: "1 licensed user changes: Ana Ruiz, Sales → Partner (override). Stored now; mailbox unchanged until a push. Open rule previews will need to be run again." **[Confirm override] [Cancel]**
3. Confirm → `PUT`; `#status.ok`: "Override set for ana@acme.com." Table refreshes.

**Clear override flow**

- When an override exists, the Override block shows "Pinned to Partner by IT on {date}. [Clear override]".
- Clear → inline: "1 licensed user changes: Ana Ruiz, Partner (override) → Sales (Group rule #1 Sales leadership). [Confirm clear] [Cancel]" (fallback = next match from explain, doc §3 / §8).
- If the fallback equals the current template: "Template stays Sales; assigned-by changes from override to Group rule #1."

**States**

| State | What shows |
|---|---|
| Loading | "Loading…" row in table |
| Populated | As above |
| Pending drift for this person | `.status`: "Rules now resolve this person to Support, but Sales is stored. It changes when drift is reviewed and applied. [Review drift]" |
| Inactive user | Header adds "Inactive"; `.status`: "Inactive users are not evaluated. Their stored template is kept as is." Override controls disabled (**Studio call**). |
| Override on default template (backfill ambiguity, doc §2) | No special state; "Set override" to the default template is allowed so IT can re-pin. |
| Error | `.status.err`: "Couldn't load the explanation: {detail}." [Retry] |
| Override save error | Inline `.status.err`: "Override not saved: {detail}." |
| Permission denied | Global pattern |

**API / data:** `GET /api/employees/{id}/template-explain` (doc §3) needs per level: matched rules in order, winner, stored template + source + `template_assigned_at`, and `fallback_if_override_cleared`. `PUT /api/employees/{id}/template-override {template_id}`, `DELETE …/template-override` (doc §3). Both audited (`template_override_set/cleared`) and both stale any open plan (doc §3 fingerprint).

## 7. Screen 5: Rules filter on the audit log

**Purpose.** Answer "what changed, when, under which plan, for whom".

New tab **Audit log** (`#panel-audit`), **Studio call** (no audit UI exists today).

```
Audit log
Every admin action, newest first. Details never contain signature HTML or tokens.

[Filter: Rules ▾]  [Plan #: ____]  [Search email or detail…]           [Export CSV]
┌ table-wrap ─────────────────────────────────────────────────────────────────────────┐
│ Time           │ Actor    │ Action                       │ Detail                    │
│ 21 Oct 14:36   │ it-admin │ Rules applied                │ plan=418 changes=37 …  ▸ │
│   └ details: Rule diff: +Support (group, #4) · Sales leadership 2→1 · …             │
│              37 user changes  [Show]  → nested table Email | From → To | Reason      │
│ 21 Oct 14:32   │ it-admin │ Rules previewed              │ plan=418 evaluated=1904 …│
│ 21 Oct 14:05   │ system   │ Drift detected after sync    │ changes=12 orphaned=1     │
│ 20 Oct 16:10   │ it-admin │ Override set                 │ ana@acme.com template=7   │
└──────────────────────────────────────────────────────────────────────────────────────┘
                                                              [Load older]
```

**Filter values** (`select`)

| Option | Actions included |
|---|---|
| All | everything |
| Rules (default when opened from screen 3) | `rules_previewed`, `rules_applied`, `rules_apply_refused`, `template_assignment_changed`, `rule_assignment_on_join`, `rule_drift_detected` |
| Overrides | `template_override_set`, `template_override_cleared`, `assign_by_department` |
| Gmail push, Directory sync, Templates, Other | existing actions grouped by prefix |

- **Plan #:** narrows to one plan's events, including its per-user `template_assignment_changed` rows. Prefilled from screen 3 "View in audit log".
- **Grouping (Studio call):** per-user `template_assignment_changed` rows are folded under their `rules_applied` row in a `details` element ("37 user changes · Show"); the nested list pages 100 at a time. With "Plan #" set they're shown flat.
- **Action labels:** human label in the column, raw action in `title` attribute.
- **Detail:** raw `key=value` text via `textContent`, one line, truncated with `▸` expanding to full.
- **Export CSV:** current filter, all pages: `time,actor,action,detail`.

**States**

| State | Copy / behavior |
|---|---|
| Loading | "Loading audit events…" |
| Empty, Rules filter | "No rule activity yet. Rule previews, applies and per-user changes appear here." |
| Empty, search | "No events match "{q}"." |
| Populated | As wireframe; 50 per page, "Load older" |
| Apply refused rows | Detail shown with reason label: "Refused: stale / expired / confirm mismatch / already used" |
| Error | `#status.err`: "Couldn't load the audit log: {detail}." |
| Permission denied | Global pattern (`/api/audit` sits behind the console's admin gate) |

**API / data:** `GET /api/audit` exists but returns the last 50 with no filter. **Additions (Studio call):** `?category=rules|overrides|…&plan_id=&q=&before_id=&limit=50`, plus `GET /api/audit.csv` with the same filters. `plan_id` filtering needs the plan id parsed from `detail` or stored as a column; backend's call.

## 8. Screen 6: People table columns

**Purpose.** See each person's stored template and why, at a glance.

```
Directory
[Search name or email…] [Assigned by: any ▾] [Template: any ▾]          Showing 1–100 of 1,904
┌ table-wrap ─────────────────────────────────────────────────────────────────────────────────┐
│ Name       │ Email          │ Title │ Dept  │ Template  │ Assigned by                 │            │
│ Ana Ruiz   │ ana@acme.com   │ AE    │ Sales │ Sales     │ Rule: Sales leadership       │ Why? Preview│
│ Ben Okafor │ ben@acme.com   │ Counsel│Legal │ Partner   │ Override                     │ Why? Preview│
│ Cy Ng      │ cy@acme.com    │ Eng   │ R&D   │ Corporate │ Default                      │ Why? Preview│
│ Dee Lo     │ dee@acme.com   │ Ops   │ Ops   │ Corporate │ Default · Inactive           │ Why? Preview│
└─────────────────────────────────────────────────────────────────────────────────────────────┘
                                                         [◂ Prev] Page 1 of 20 [Next ▸]
```

- **Template:** stored `template_id` name. Null (pre-backfill edge) → "Org default (Corporate)".
- **Assigned by:** `Override` | `Rule: {group_label}` (OU rules show the path, e.g. "Rule: /Sales") | `Default`. Rule deleted since → "Rule #12 (deleted)". Missing group → "Rule: Partners (missing)". Inactive suffix "· Inactive" in `.meta` color.
- **Why?** opens screen 4. **Preview** keeps today's behavior.
- **Filters (client-side, Studio call):** search name/email, Assigned by (Any / Override / Rule / Default), Template. Paging 100 per page client-side (`/api/employees` already returns everything).
- **Rollout tab copy change (Studio call):** "Assign template to department" becomes "Pin template for a department (sets an override)" and its success line "Pinned {template} as an override for {n} people in {dept}." (doc §1, §4: department bulk-assign is now an override.)

**States**

| State | Copy |
|---|---|
| Empty | existing: "No employees yet. Import a CSV to populate the roster." |
| No match | "No people match these filters." |
| Rules not loaded | Assigned by shows "Rule #{id}" until `/api/rules` loads |
| Error / denied | existing `#status.err` / global pattern |

**API / data:** add `template_source`, `template_rule_id`, `template_assigned_at` to `EmployeeOut` (doc §2 columns). Labels joined client-side with `GET /api/rules` and `GET /api/templates`.

## 9. Accessibility and density checklist

- Tables keep the existing 12×14 px cell padding; second lines use `.meta`. No cards for rows.
- Every icon-only control has an `aria-label`; reorder announces via `aria-live`.
- `dialog` returns focus to its opener on close.
- Disabled buttons carry a `title` saying why ("Type 37 to enable").
- Colour is never the only signal: statuses are words (Missing, Draft, Disabled).

## 10. Open questions for Darren

1. **Movers: review or auto-apply?** (doc §9.2) This spec assumes review: drift banner after each sync, nothing changes until Review and apply. Auto-apply would remove the drift banner and the "Directory change" flag.
2. **Overrides: immediate or drafted?** The doc's `PUT/DELETE …/template-override` writes immediately. This spec keeps that, with an inline "1 licensed user changes: from → to" confirm. Should overrides join the rule draft and go through Review and apply instead?
3. **M365 below groups.** (doc §9.1) Ship department/office attribute rules in 2c, or defer (default)? If shipped, M365 orgs get a section in place of the hidden OU section.
4. **Audit log as its own tab?** No audit UI exists today. This spec adds an "Audit log" tab plus filter/paging params on `/api/audit`. The alternative is a "Recent rule activity" section at the bottom of Assignment rules.
5. **Draft lifetime.** The draft lives in page memory only, matching the token-in-memory rule, so a reload loses it (the browser warns first). Is that acceptable, or should drafts persist (sessionStorage or a server-side draft)?
