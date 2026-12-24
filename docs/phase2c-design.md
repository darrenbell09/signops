# SignOps slice 2c: Group/OU → template assignment rules

Status: **approved design, implemented on `feature/assignment-rules`** (off `main` at `81700dc`).
Inputs: the first draft, the design review (blockers B1–B3, items S1–S10), Darren's decisions, and
the console UX spec (`docs/phase2c-ux.md`). Where the console UX spec and this doc differ, section 10 says why.

## 0. Rules vs templates (S6)

- A **template** decides *what* a signature looks like (layout, CTA, legal notice). Templates are edited on the
  Template tab. Editing a template changes every person on it the next time a signature is rendered or pushed.
- A **rule** decides *who* gets which template. Rules never change how a template looks.
- The resolved template is **stored** on each person (`employees.template_id`). Renderers (preview, export,
  Gmail push, the future 2d Outlook add-in) only read that stored value, so nothing changes because a group
  changed in the directory; it changes when IT reviews and applies a plan.

## 1. Darren's decisions (2026-10-21, final)

| Question | Decision |
|---|---|
| Movers / directory drift | **Wait for IT review.** A sync never moves existing users; it records drift and the console shows a banner. |
| Overrides | **One-user plan:** preview → confirm (count 1) → apply, audited. Gmail push stays separate. |
| M365 department/office attribute rules | **Deferred.** M365 parity is group rules plus overrides; the department bulk-assign stays. |
| Audit | Its own console tab (console UX spec screen 6). |
| Draft rule sets | **Client-side only** (no server drafts). |
| The console UX `rules_version` check and backend additions | **Adopted.** |

## 2. Rule model

**Precedence (first match wins):**

1. **User override** (`template_source='override'`). Explicit, rare, always wins.
2. **Legacy pin** (`'legacy'`, S8). Users who were on the old org default at upgrade (see §4). Rules do not
   move them until IT runs the separate "release legacy pins" plan.
3. **Group rule** (Google or M365). Nested members are already flattened by both providers.
4. **OU rule** (Google only). Nearest OU with an enabled rule wins, walking up the path.
5. **Org default** (`is_default` template).

Groups beat OUs because that is how Google Workspace resolves settings: "A user's group settings always
override their organizational unit's settings", and among groups "a user then gets the setting of the highest
priority group they belong to" ([Google Workspace Admin Help, configuration groups](https://support.google.com/a/answer/9224126)).

**Group rules:** a unique `priority` per org (1 = highest). Ties are impossible; candidates are sorted by
`(priority, id)` (S3). A user in more than one ruled group is flagged `multi_group` ("Matched N rules, won by
priority"). A rule only matches users of its own `source`. A disabled rule is skipped.

**OU rules (S3):** OU paths are walked **segment by segment on exact paths**:
`/Sales/EMEA/UK` → `/Sales/EMEA` → `/Sales` → `/`. No lowercasing and no string-prefix matching, so `/SalesOps`
never matches a rule on `/Sales`, and `/sales` is a different OU from `/Sales` (Google paths are exact).

- A rule with `enabled=false`, or `include_sub_ous=false` on an ancestor, is skipped and the walk continues.
- An ancestor path that is not in the mirror is skipped (it cannot carry a rule).
- A Google user in **0 OUs** (`no_ou`) or **more than 1** (`multi_ou`, a corrupt mirror) is flagged and gets no
  OU rule; they still get group rules or the default.
- A rule on `/` is "all Google users". M365 and CSV users never match OU rules.

**Who is evaluated:** active employees only. Inactive users keep their stored template untouched; if they come
back, any difference shows up as drift.

## 3. Schema (S10)

Only **nullable** columns, or columns with a **constant** server default, are added to existing tables. No
`ondelete` is added to existing tables (SQLite foreign keys are not enforced; integrity lives in app code).

- `employees.template_source` String(10), server default `'default'`: `override | legacy | rule | default`.
- `employees.template_rule_id` Integer, nullable, no FK (rules can be deleted; the audit keeps the history).
- `employees.template_assigned_at` DateTime, nullable.
- `audit_events.plan_id` Integer, nullable, indexed.
- New `app_meta` (key, value, created_at): one-off migration markers.
- New `template_rules`: kind (`group|orgunit`), source, `group_external_id` (stable id: Google group id,
  `orgUnitId` or `/`, Entra object id), last known label/email, `template_id`, `priority` (group rules; NULL for
  OU rules), `include_sub_ous`, `enabled`, timestamps, `updated_by`. Unique on (org, source, kind, external id)
  and on (org, kind, priority).
- New `rule_plans`: kind (`rules|drift|override|release_legacy`), scope employee (overrides), status
  (`previewed → applying → applied | expired | stale`), proposed rule set JSON, previous rule set JSON (filled on
  apply, S7), base fingerprint, counts (`evaluated`, `changes`, `reassignments`, `conflicts`,
  `orphaned_rules`, `legacy_pinned`), warnings, `created_at`, `expires_at` (15 min), `applied_at`.
- New `rule_plan_items`: one row per affected user: `item_kind` (`change` = template changes, counted in the
  confirm number; `reassign` = same template, different source or rule, applied but not counted),
  from/to template and source, from rule id, to rule key, reason, flags, `gmail_eligible`. HTML is never stored.

## 4. Migration (B1, S9)

`init_db()` = pre-migration backup → `create_all` → `migrate()`.

**Atomicity.** `migrate()` opens one connection and issues an explicit `BEGIN IMMEDIATE`. Probe result: with
pysqlite's legacy transaction handling, an `ALTER TABLE` inside `engine.begin()` **autocommits** and survives a
later failure; with an explicit `BEGIN IMMEDIATE` it rolls back. Inside that one transaction:

1. add missing columns (nullable or constant-default only; others are logged and skipped as before 2c);
2. if the marker `migration:2c_assignment_rules` is **absent** in `app_meta`: run the backfill, then insert the
   marker;
3. `COMMIT` (or `ROLLBACK` of everything, ALTERs included, on any error).

Two processes starting together serialize on `BEGIN IMMEDIATE`; the marker is read inside the transaction, so
the backfill runs exactly once.

**Backfill: classify by what renders today** (`services.build_render_context`):

| Stored `template_id` today | Renders today | Becomes |
|---|---|---|
| NULL, dangling (no such template) or another org's template | the org default | `default`, `template_id` = org default id (NULL if the org has none) |
| the org default's id | the org default | `legacy` (S8): a joiner default or a hand pin we cannot tell apart; kept pinned |
| another template of the same org | that template | `override` |

So a rules preview right after the upgrade returns **0 changes** (tested, including with no default template).
`build_render_context` now also ignores a cross-org `template_id`, matching the backfill.

**Known behaviour: older non-default templates become `override`.** A user who, at upgrade, is on a
same-org template that is *not* the current org default (for example an old default that was later replaced,
or a template set by hand or by assign-department) is classified `override`, not `legacy`. The backfill cannot
tell a deliberate hand pin from a leftover old default, and `override` is the choice that keeps everyone's
signature unchanged. Consequence: **"release legacy pins" never covers these users**; rules do not move them.
IT clears them one by one with the override plan (`template-override/preview` with `template_id: null`), which
previews the template the rules would give. Accepted for 2c (review notes on PR #14 review, nit on #4).

**Startup fill (S-a).** After migrating, every start pins any employee whose `template_id` is NULL (left by
pre-2c code after a downgrade and re-upgrade) to the org default they render now
(`template_default_filled`, audited). Nobody's signature changes, and a later default flip cannot move them.

**Backup (S9).** Before migrating a SQLite file DB that already has an organization and no 2c marker, SignOps
writes `<db>.pre-2c-<UTC timestamp>.bak` next to the DB with the sqlite3 backup API (a consistent snapshot),
mode `0600`, and logs its path. Fresh installs and later starts write nothing. Documented in
`docs/self-hosted-setup.md`.

**Backup cap (S-d): keep the newest 3.** A start whose migration fails changes nothing (one transaction), so
the next start backs up again. To stop a crash loop from filling the disk with full copies, after each new
backup SignOps deletes all but the **newest three** `<db>.pre-2c-<stamp>[-n].bak` files for that database.
We chose a cap over reusing the first backup: every copy is a true pre-2c snapshot, and the newest also holds
anything old code wrote between attempts (for example after a rollback to the previous build). Only regular
files with exactly that name pattern for this database are removed; symlinks, other databases' backups and
hand-named copies are never touched, and a failed delete is logged, never fatal.

## 5. Preview and apply

**Preview** (`POST /api/rules/preview`) takes the full proposed rule set (array order = group priority) and an
optional new default. No body = **drift review** of the current rules. Writes only the plan and items.

Validation (S4): the template must exist **in this org** (`unknown_template`), source must be `google|m365`
and OU rules Google-only (`unknown_source`), no duplicate group/OU (`duplicate_rule`), non-empty id
(`invalid_group`). The body must carry **both** `group_rules` and `ou_rules` as lists (S-c, `invalid`): a
missing key is an error, never "no rules", so `{}` cannot stage "delete every rule" (two empty lists still
can, deliberately). `enabled` and `include_sub_ous` must be JSON booleans (`"false"`, `0` or `null` →
`invalid`). The default must be a template of this org: `default_template_id: null` (or omitting it when
the org has no default) is refused with `default_required` whenever the org has any template (S-b), since a
plan to "no default" leaves users rendering nothing. Warnings, not errors: `missing_group` (the group/OU is not in the mirror), `zero_members`,
`source_not_synced`, `no_default_template`, `large_change` (>25% of active users or >50 users), `legacy_pins`.

**Apply (B2)** (`POST /api/rules/plans/{id}/apply {confirm}`), in this order:

1. **Confirm first.** `confirm` must equal the plan's `changes` (template changes only). Mismatch → 400
   `confirm_mismatch`, audited. A plan that changes only rules or reasons applies with `confirm: 0` (S2).
2. **Sync lock**: try `directory_sync._sync_lock` without blocking; held → 409 `sync_running`.
3. `BEGIN IMMEDIATE` (busy timeout 2 s) and the claim `UPDATE … SET status='applying' WHERE status='previewed'
   AND expires_at > now`, **not committed**. Not claimed → 409 `expired` or `already_used`, audited.
4. **Recompute** the fingerprint and re-run the resolver over the live data; require an **exact** match with the
   stored items (employee, kind, to template, to source, to rule). Any difference → plan marked `stale`,
   `rules_apply_refused reason=stale` audited, 409 `stale`.
5. Write rules, assignments and per-user audit rows, mark the plan `applied`, store the previous rule set JSON,
   **one commit**. "database is locked" anywhere → rollback, 409 `db_locked`.

Because the write lock is taken before the fingerprint, no other writer can commit between check and write
(tested with a writer injected after the fingerprint step: it gets "database is locked").

**Fingerprint** = SHA-256 over: memberships (source, group external id, employee id), OUs (id, path),
employees (id, active, source, template_id, template_source, template_rule_id), the rule set (canonical
JSON), and the default template id. Any input that can change the resolver's answer or the stored state is in it.

**Rule writes (S2)**: upsert on the unique key (source, kind, external id). Group priorities move in two
phases: every existing group rule first gets a temporary negative priority (`-id`), flush, then removed rules
are deleted and the final priorities written. A naive swap raises `IntegrityError` on (org, kind, priority);
tested both ways.

**Reason-only changes (S2)**: when a user keeps the same template but the deciding rule or source changes (for
example a group rule replaced by an OU rule with the same template), the item is a `reassign`: applied and
audited (`template_assignment_reason_changed`), shown in the preview, but **not** in the confirm count, since
no mailbox changes.

**Push stays separate (S5)**: applying never calls Gmail or Graph. For **Google** users the wording is "nothing
changes in their mailbox until a Gmail push". **M365** users are tagged `m365` in the preview: their signature
is delivered by export today and by the Outlook add-in in 2d.

**Other plan kinds**:

- `drift`: preview with no body; current rules vs stored assignments.
- `override` (one user): `POST /api/employees/{id}/template-override/preview {template_id | null}`; `null`
  clears the override and previews the template the person falls back to. Refused for inactive users
  (`inactive`) and when there is nothing to clear (`no_override`). Applied with the same apply endpoint.
- `release_legacy` (S8): `POST /api/rules/release-legacy/preview` moves `legacy` users to what the rules give.

## 6. Writers that bypass review (B3)

- `PATCH /api/employees/{id}` no longer accepts `template_id` (422, `extra="forbid"`); overrides go through
  the override plan. Changes to `active` and other fields are audited (`employee_active_changed`), and
  `active` is in the fingerprint, so an open plan goes stale.
- `template_id` is never NULL while a default exists: creating or flipping a default fills only NULL rows
  (`template_default_filled`, audited). **S-a:** the fill runs **before** the flip, with the **old** default
  (the one those rows render today), on every path that changes the default: `POST /api/templates` with
  `is_default`, `PATCH /api/templates/{id}` setting or clearing `is_default`, and a rules plan that changes
  `default_template_id` (which only matters for inactive users, who are not in plans). It runs again after
  the flip only for an org that had no default (those rows rendered nothing). It also runs once at startup.
  Every "the org default" lookup (render fallback, CSV import, sync joiners) is ordered by id, so two rows
  flagged default can never pick different templates.
- `POST /api/employees/assign-department` stays immediate (it is an explicit bulk pin) but now sets
  `template_source='override'` and writes one `template_override_set … via=department:<name>` audit event per
  user, plus the summary. Its writes change the fingerprint, so open plans go stale.
- A default flip via `PATCH /api/templates/{id}` or `POST /api/templates` with `is_default` **does not move
  anyone** (tested); users on `default` show as drift until IT applies a plan. The org default can also be
  changed through a rules plan (`default_template_id`), which moves users in the same reviewed step.

## 7. Directory sync (S1, S7)

- **Joiners (S1)**: people *created* by this sync get their rule-resolved template in the **same
  transaction**, after `_sync_groups` has flushed group and OU membership. Rows adopted from a CSV import
  (same email) are not joiners. Wording: joiners have no SignOps-assigned template yet, and their mailbox is
  not touched until a Gmail push (a hand-set Gmail signature, if any, is replaced only by that push).
  Audited per joiner (`rule_assignment_on_join`).
- **Movers, deleted groups, reactivations**: never moved by a sync. After a successful sync,
  `rule_drift_detected` records the drift counts. **A drift computation failure never fails the sync** (S7):
  it is logged and audited as `rule_drift_failed`.
- A deleted group or OU leaves its rule in place, flagged `missing`; its users show as drift to the next level.

## 8. API (all behind `require_admin`)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/rules` | `rules_version` (16-char hash of rules + default), default, group rules (priority order) and OU rules with `missing`, active `member_count`, `governs`; `drift: {changes, reassignments, orphaned, detected_at} \| null` computed live (no plan row written); `legacy_pinned`, `governs_default` |
| POST | `/api/rules/preview` | body optional (none = drift) |
| POST | `/api/rules/release-legacy/preview` | S8 |
| GET | `/api/rules/plans/{id}` | `page`, `page_size`, filters `q`, `from_template_id`, `to_template_id`, `source`, `flag`; breakdowns by from→to and by source |
| GET | `/api/rules/plans/{id}/items.csv` | spreadsheet-formula cells neutralised |
| POST | `/api/rules/plans/{id}/apply` | `{confirm}` |
| GET | `/api/employees/{id}/template-explain` | every level, resolved, stored, drift, fallback if the override is cleared |
| POST | `/api/employees/{id}/template-override/preview` | `{template_id \| null}` |
| GET | `/api/templates/{id}/preview` | renders the template for a sample person (no real data) |
| GET | `/api/audit`, `/api/audit.csv` | filters `category` (rules, overrides, gmail, directory, templates, other, all), `plan_id`, `q`; keyset paging `before_id`, `limit` ≤ 200 |

Errors carry `detail: {code, message}` so the console can map them to copy.

## 9. Audit (S7)

Actor is `"it-admin"` for everything until 2e (IT sign-in), including drift events. Details are
`key=value` text with no HTML or secrets; per-plan events carry `plan_id`.

`rules_previewed`, `rules_applied` (rule versions before/after and a compact rule diff; the full previous rule
set is stored as JSON on the plan), `rules_apply_refused` (`confirm_mismatch | expired | already_used |
stale`), `template_assignment_changed`, `template_assignment_reason_changed`, `template_override_set`,
`template_override_cleared`, `rule_assignment_on_join`, `rule_drift_detected`, `rule_drift_failed`,
`template_default_filled`, `employee_update`, `employee_active_changed`, `assign_by_department`.

## 10. Differences from the console UX spec, and why

- **Overrides** are a preview/apply plan (`POST …/template-override/preview`), not `PUT/DELETE`, per Darren's
  decision (preview, confirm, audit).
- **Drift** in `GET /api/rules` is computed live (detected time from the latest `rule_drift_detected`
  event), so it is correct after a manual edit too; it still writes no plan row.
- **Drift event actor** is `it-admin` (review S7), not `system`.
- **Reason-only changes** appear in the preview as "reassign" rows and are not part of the confirm count.

## 11. Least privilege

No new scopes or permissions. Everything comes from data 2a already mirrors (`admin.directory.*.readonly`,
`User.Read.All`, `GroupMember.Read.All`). Entra administrative units and the Google Licensing API were
rejected because each needs a new permission.

## 12. Tests

- `tests/test_rules_resolver.py`: precedence, priorities and ties, disabled rules, exact OU walking
  (`/Sales` vs `/SalesOps`, case), `include_sub_ous`, missing ancestors, `no_ou`/`multi_ou`, M365/CSV, overrides,
  change vs reassign.
- `tests/test_rules_api.py`: auth, preview writes nothing, validation, apply confirm/single use/expiry,
  staleness (membership, override, deactivation, another apply, default flip), sync lock and `db_locked` 409s,
  the concurrent-commit probe, the priority-swap `IntegrityError` probe, confirm 0, reason-only, drift,
  overrides, B3 writers, legacy release, explain, paging/filters/CSV, audit filters, only changed users'
  Gmail signatures change, randomized preview/apply convergence, 300-user scale.
- `tests/test_rules_sync.py`: joiners, movers as drift, deleted groups, suspended users, CSV adoption, a drift
  failure not failing the sync.
- `tests/test_rules_migration.py`: null/dangling/cross-org/default/non-default fixtures, zero-default,
  0 changes after upgrade, identical rendering, marker runs once, ALTER rollback on failure, the pysqlite
  autocommit probe, backup once and `0600`.
- `tests/test_rules_followups.py` (PR #14 review follow-ups): S-a default flips via PATCH/POST templates,
  clearing the default and a rules plan all keep NULL rows on the old default; startup fill; the ordered
  default lookup. S-b `default_required`. S-c both rule lists required, strict booleans, two empty lists
  still allowed. S-d five failed starts leave the newest three backups and never touch other files.
