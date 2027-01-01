# Shared mailbox auto-sync post-build security & architecture review

> **Phase 6 (v0.6.0) pointer:** admin-token paths described in this review are historical for pre–v0.6.0. See [`docs/PROJECT_PLAN.md`](../PROJECT_PLAN.md) Phase 6 and [`phase6-signin-only-prebuild-review.md`](phase6-signin-only-prebuild-review.md).

Scope: branch `cursor/shared-mailbox-auto-sync-7e0a` against main **dd2b576**. The initial review was at **e872b00**. Later remediations and the incomplete final verdict are recorded below. Covers Graph auto-add of shared mailboxes **(A)** and opt-in Exchange delegate read **(B)**, checked against the §5 invariants in [shared-mailbox-auto-sync-prebuild-review.md](shared-mailbox-auto-sync-prebuild-review.md).

Placeholders are `example.com` / `example.onmicrosoft.com` only.

## Remediation (a9dccd2)

High findings H1–H5 and coupled M1/M2 were fixed on this same PR branch in `a9dccd2`:

| ID | Fix tip |
|---|---|
| H1 | Deactivation guard uses `not effective_seen_ids` (regression: `test_small_org_all_disabled_fails_guard_not_wipe`) |
| H2 | Read-only script fails on incomplete lookups / zero perms; Python requires `ok is True`, empty `errors`, and `delegates: list[str]` |
| H3 | SMTP index unique ids only; skip non-Allow `AccessControlType`; collision fails closed |
| H4 | Grant script requires exact two roles + no other SP role assignments |
| H5 | `db.commit()` before long `fetch_delegates()`; lease re-checked before apply |
| M1 | `$outMailboxes.ToArray()` |
| M2 | Shared flags applied before delegate ID resolution |

## Remediation (O1–O3, M3–M13)

Owner decisions **O1–O3** and Medium items **M3–M13** (plus **O4** on `sync-m365-delegates.ps1`) are implemented on this PR branch:

| ID | Resolution |
|---|---|
| O1 | Exchange may set `is_shared_mailbox` only for a row matched by `source=m365` + `external_id`; email-only `UserMailbox` rows refresh delegates without promotion. Design invariant 3 amended. |
| O2 | First successful Exchange read always previews (`exchange_status=preview`, add/remove counts in the run error and audit), even if confirm is set on that run. Apply requires a later sync with `confirm_exchange_delegates=1`. Delegate removals are capped (`directory_sync_max_delegate_remove_pct`, default 10%, floor 5) unless `allow_delegate_removals` is at least the removal count. |
| O3 | Admin `POST /api/employees/{id}/link-m365` sets `source=m365`, lower-case `external_id`, and `shared_mailbox_flag_source=manual` for CSV shared rows. People UI: **Link to Microsoft 365**. |
| M3 | Graph commit audited before Exchange; Exchange errors stored on `run.error` with `exchange:` prefix; unfinished runs finalized on the next sync. |
| M4 | Shared heuristic requires present `assignedLicenses` as an empty list; disabled users without the key stay in the effective set as non-shared; missing `accountEnabled` is unknown (no badge clear). |
| M5 | `shared_mailbox_flag_source` (`sync` / `manual` / `exchange`); Graph clears the badge only for `sync`; audits name the source. |
| M6 | Exchange matching uses `m365` + `external_id` first; type-based flag correction per O1. |
| M7 | Create endpoint lowercases object ids, takes the directory lease, runs joiner rules, sets `shared_mailbox_flag_source=manual`. |
| M8 | `-WhatIf` continues after a missing shared mailbox (counted). |
| M9 | Grant script: `-ContextScope Process`, browser checks, `finally` disconnects, refuses extra roles on an existing custom role. |
| M10 | Minimal subprocess env; PFX password only in child env; process-group kill on timeout; JWT-shaped stderr redaction. |
| M11 | Directory sync UI: `allow_shared_creates`, `allow_delegate_removals`, `confirm_exchange_delegates`, `exchange_status`, `shared_created`, `skipped_unknown_delegates`. |
| M12 | Skip unchanged delegate lists; scheduler actor on automated applies. |
| M13 | Dockerfile copies `scripts/`; `configuration_issues` includes missing script; unknown-delegate count on runs. |

## Re-review at 9448845: **Fail**

A separate read-only Claude Opus xhigh review of `9448845` against `dd2b576` failed the tip. Two High findings blocked merge:

| ID | Finding |
|---|---|
| N1 / H4 | `scripts/grant-m365-exchange-read.ps1` did not parse, so the grant path never ran. |
| N2 / H1 | In a small org, one remaining shared mailbox kept the effective set non-empty, so the deactivation guard did not stop a wipe of every licensed person. |

The same review also recorded Medium/security follow-ups N3–N11 (unknown `accountEnabled` deactivation, Exchange badge clear, removal counting, mapping-based limit, preview fingerprint, upgrade backfill, link Graph check, manual-script fail-closed lookup, grant role-assignment lookup). Those remediations are on this branch. The final verdict for the current tip is recorded below after the next re-review.

## Remediation after the 9448845 re-review

| ID | Resolution |
|---|---|
| N1 | Grant script throws are single-line; `test_grant_script_parses` parses the file with PowerShell. |
| N2 | Wipe guard treats the snapshot as empty of licensed people when no effectively seen person has `accountEnabled is True`. Regression: `test_small_org_wipe_guard_still_fires_when_shared_mailbox_remains`. |
| N3 | Existing rows with missing/null `accountEnabled` stay effectively seen. |
| N4 | Exchange `UserMailbox` clears `sync` and `exchange` shared badges on an `m365` + `external_id` match. |
| N5 | Delegate removal counts use the projected shared flags, including promotions that drop a delegate. |
| N6 | Removal limit is based on mappings for mailboxes in the Exchange plan; removing every mapping on those mailboxes always needs the override. An unrelated CSV mapping does not hide that wipe. |
| N7 | Preview stores a plan fingerprint of organization, planned delegate ids, current SignOps mappings, and projected shared flags; confirm applies only when the fingerprint still matches. |
| N8 | Upgrade backfill sets existing shared rows to `shared_mailbox_flag_source=manual`. |
| N9 | Link is limited to shared rows, allows relink, and checks Graph when Microsoft 365 is configured. |
| N10 | Manual delegate script stops on lookup errors other than not-found, and on SMTP index collisions. |
| N11 | Grant script stops if role-assignment lookup fails, and allows only View-Only Recipients, the custom role, and the role group. |
| N12 | After Graph has committed, a later Exchange/DB error rolls back the Exchange step, reloads the run, and leaves it successful with `exchange_status=error`. |

## Remediation after ddcdba2

A separate Claude Opus xhigh re-review of `ddcdba2` started and then errored before a verdict. Parent probes of that tip found confirm/wipe/fingerprint holes. Those holes, plus a remaining M12 actor gap, are fixed on this branch:

| ID | Resolution |
|---|---|
| P1 | Confirm is stored only after a successful apply. A blocked removal does not mark the org confirmed, so a later scheduled run still previews. Regression: `test_blocked_confirm_does_not_mark_org_confirmed`. |
| P2 | Wipe and removal-limit counts use mappings on mailboxes in the Exchange plan. Regression: `test_wipe_of_planned_mappings_ignores_unrelated_csv_mapping`. |
| P3 | Preview fingerprint includes current SignOps mappings and projected shared flags. Confirm re-previews if IT edits delegates or Exchange changes a mailbox type. Regressions: `test_confirm_repreviews_when_current_delegates_changed`, `test_confirm_repreviews_when_projected_shared_flag_changes`. |
| P4 | The directory lease is re-checked immediately before apply. Regression: `test_apply_refuses_when_lease_is_lost_before_write`. |
| P5 | `POST /api/employees/{id}/link-m365` no longer re-runs joiner template rules. Regression: `test_link_m365_keeps_existing_template`. |
| P6 | Grant script assigns `Exchange.ManageAsApp` only after Exchange role checks. Regression: `test_grant_script_assigns_manage_as_app_after_role_checks`. |
| P7 | Scheduled Graph and Exchange audits use actor `scheduler`. Regression: `test_scheduled_exchange_and_graph_audits_use_scheduler_actor`. |

## Final re-review verdict: **Pass with non-blocking Lows**

An independent read-only re-review of `8fd7fd5768dd1bc32e0ac6ece274f0c2e4d0e225` recorded **Pass with non-blocking Lows**. Prior Highs H1–H5, N1, and N2 stayed closed. Requested Mediums R1–R3 and Lows R4, R5, R6, and R10 were closed on that tip. R8 was partial (L2). L1 was a residual of R6. This branch then closed L1 and documented L2. Remaining Lows R7, R9, R11, R12, and R13 are non-blocking and tracked in issue #66.

## Remediation of Grok 4.7 xhigh findings (R-section)

Independent review of `971546684510736fc2618d70a18c4b260759727e` failed on three Mediums. Those Mediums and the security-related Lows requested for this tip are closed here. Lows R7, R9, R11, R12, and R13 were recorded by that review and are not claimed closed in this section.

| ID | Resolution |
|---|---|
| R1 | Manual `scripts/sync-m365-delegates.ps1` fails closed when mailboxes were found and `Get-EXORecipientPermission` returns zero rows. It does not PUT an empty delegate list. Clearing lists still needs an explicit SignOps override, matching the worker. Regression: `test_sync_m365_delegates_refuses_empty_unlimited_send_as_dump`. |
| R2 | Manual `Resolve-TrusteeSmtp` uses `Test-RecipientNotFound` (ObjectNotFound / ManagementObjectNotFound only). A throttling error whose message contains “not found” stops the script and writes nothing. Regression: `test_r2_manual_script_throttle_not_found_fails_closed`. |
| R3 | Exchange `UserMailbox` clear skips `shared_mailbox_sync=force` and `exclude`, regardless of `flag_source`. `auto` + `sync`/`exchange` still clears (N4). Regressions: `test_r3_exchange_user_mailbox_skips_clear_when_sync_force`, `test_r3_exchange_user_mailbox_skips_clear_when_sync_exclude`. |
| R4 | Worker and manual scripts resolve trustees by index hit, SMTP shape, or a unique `Get-EXORecipient` result (exactly one recipient). Live `GrantSendOnBehalfTo` and Send As trustees may be display-name-like strings; those are resolved only when the lookup returns one recipient. Ambiguous (0 usable SMTP, or more than one recipient) lookups fail closed. Regressions: `test_r4_worker_resolves_unique_display_name_send_on_behalf`, `test_r4_worker_refuses_ambiguous_display_name_trustee`, `test_r4_worker_resolves_unique_display_name_send_as_trustee`, `test_r4_manual_script_resolves_unique_display_name_trustee`, `test_r4_manual_script_refuses_ambiguous_display_name_trustee`. |
| R5 | `POST /api/employees/{id}/link-m365` rejects a Graph object with empty mail and empty UPN. Regression: `test_r5_link_m365_rejects_empty_graph_mail_and_upn`. |
| R6 | Missing or empty `AccessControlType` is not treated as Allow; the row is skipped. Regressions: `test_r6_worker_skips_missing_access_control_type`, `test_r6_manual_script_skips_missing_access_control_type`. L1 (below) stops the manual script from PUTting an empty list when that skip would wipe a mailbox that already has delegates. |
| R8 | The grant script never passes `-Device` and refuses Cloud Shell, WSL without a browser, and non-interactive hosts. Windows/macOS/Linux with a desktop browser are allowed. After connect it refuses certificate, disconnected, device-code, and other non-interactive Exchange sessions. Graph refuses device-code / non-interactive `TokenCredentialType` values and otherwise proceeds (logs the type). Documented `Get-ConnectionInformation` fields cannot distinguish every interactive flow from device-code (L2); that limit is stated in the script help and setup docs. Regression: `test_r8_grant_script_refuses_device_code_exchange_sign_in`. |
| R10 | `POST /api/employees/shared-mailbox` Graph-verifies the object id when Microsoft 365 is configured (found, mail or UPN present, matches posted email). Regression: `test_r10_create_shared_mailbox_verifies_graph_object`. |

## Remediation after the 8fd7fd5 re-review

| ID | Resolution |
|---|---|
| L1 | Manual `scripts/sync-m365-delegates.ps1` fails closed when permission rows omit `AccessControlType`, that leaves zero usable Allow Send As rows for a mailbox, SignOps still has delegates on that mailbox, and the planned delegate list is empty. It does not PUT an empty list. Regression: `test_l1_manual_script_refuses_missing_access_control_type_wipe`. |
| L2 | Grant script help, setup, and troubleshooting state that documented `Get-ConnectionInformation` output cannot tell device-code sign-in from a browser session. The script never passes `-Device`. No further code change. |
| R7, R9, R11–R13 | Closed on the follow-up branch for issue #66. See the section below. No real tenant data. |

## Remediation of remaining open items (N13 + UI)

| ID | Resolution |
|---|---|
| N13 | Worker `Test-RecipientNotFound` matches only `ErrorCategory.ObjectNotFound` or a FullyQualifiedErrorId containing `ManagementObjectNotFound`. Message-only “not found” (throttling, invalid operation) fails closed into `errors` instead of counting as an unknown trustee. Regressions: `test_n13_recipient_not_found_uses_error_category_not_message`, `test_n13_recipient_not_found_rejects_message_only_errors`. |
| UI | Employees action buttons (`Link to Microsoft 365`, Why, Preview, Delegates) use the console secondary `btn small` style (not ghost). The actions cell wraps at normal widths. Connect shows the Exchange opt-in explainer before Microsoft 365 is connected, muted with “connect Microsoft 365 first.” |

Non-blocking Lows left after the `8fd7fd5` Pass:

| ID | Status |
|---|---|
| Remaining non-blocking Lows | Closed in the issue #66 follow-up: R7, R9, R11, R12, R13, and PR #71 Lows L1–L4 and L6. Independent re-review of `8fd7fd5` was Pass with non-blocking Lows. PR #65 L1 is closed; PR #65 L2 is documented. |

## Remediation of issue #66 and PR #71 remaining Lows

Placeholders only: `example.com` / `example.onmicrosoft.com`.

| ID | Resolution |
|---|---|
| R7 | `tests/test_exchange_m365_readonly.py` and `tests/test_sync_m365_delegates.py` use `example.com` / `example.onmicrosoft.com` fixtures. |
| R9 | Exchange preview audit and `run.error` include mailbox and delegate emails from `preview_exchange_delegate_changes`, truncated at 500 characters with `(+N more)`. Regression: `test_r9_preview_detail_includes_mailbox_and_delegate_emails`. |
| R11 | Helpers split out of `app/providers/exchange_m365_readonly.py` into `exchange_meta.py`, `exchange_fetch.py`, `exchange_plan.py`, and `exchange_apply.py`. Inline imports in `app/directory_sync.py` and the Exchange cert helper are at module top. Public imports stay on `exchange_m365_readonly`. |
| R12 | Grant-script extra-role cases run as pwsh harnesses: extra role-group roles and service-principal assignments outside the role group fail closed. Regressions: `test_r12_grant_role_group_extra_roles_fail_closed`, `test_r12_grant_sp_assignments_outside_role_group_fail_closed`. |
| R13 | Viewer `read_only` and missing-CSRF `csrf` tests for `POST /api/employees/shared-mailbox` and `POST /api/employees/{id}/link-m365` use an SSO session. |
| PR #71 L1 | Runtime stubs record `Get-EXORecipient -Properties` on the worker and the manual script and fail if `UserPrincipalName` is requested. Regressions: `test_l1_worker_runtime_get_exorecipient_properties_omit_upn`, `test_l1_manual_runtime_get_exorecipient_properties_omit_upn`. |
| PR #71 L2 | Manual unique-name regression removes Send As so PUT success proves Send on Behalf resolution alone. |
| PR #71 L3 | Preview asserts `skipped_unknown_delegates` increments when a shared-mailbox trustee is skipped. Regression: `test_l3_preview_counts_skipped_shared_mailbox_trustee`. |
| PR #71 L4 | Grant dehydrated-org, strip, New-RoleGroup, and host allow/refuse paths have pwsh stub tests. |
| PR #71 L6 | Name/GUID/DN `ObjectNotFound` fails the run. A unique `Get-EXORecipient` hit is accepted only when a returned identifier matches the lookup key, closing the tiny-org dump-all edge. SMTP-shaped trustees still skip lookup and can count as unknown in SignOps. A Send As row fails closed only when Identity resolves to a different in-scope mailbox. Live Identity values such as display name or `example.onmicrosoft.com/<alias>` are kept when they match this mailbox or stay unrecognized after a scoped `-Identity` query. |

Intentional residual: SMTP-shaped trustees that are missing from SignOps still increment `skipped_unknown_delegates`. Shared-mailbox trustees stay skipped the same way.

Parent checks on `b687e94` (not a substitute for the required Opus review) re-ran the earlier Exchange probes: first-run preview, total wipe, CSV-mapping wipe, blocked confirm, IT edits between preview and confirm, and projected-flag change all failed closed.

## 1. Result (initial review at e872b00): **Fail**

## 1. Result (initial review at e872b00): **Fail**

Five High findings. Pre-build §5 says a PR that violates any invariant fails review; invariants 4, 9 and 10 are violated, and several others hold only in part (section 4).

| ID | High finding | Affects | Live today? |
|---|---|---|---|
| H1 | Mass-deactivation guard no longer stops a full wipe of a small org | (A), on by default | Yes. Regression from main |
| H2 | Failed Exchange lookups are reported as success, and delegates are deleted | (B) | Hidden by M1 |
| H3 | Send As can be credited to the wrong person | (B) | Hidden by M1 |
| H4 | Grant script accepts a role group that can write to Exchange | (B) setup | Yes |
| H5 | SignOps cannot save anything while Exchange is being read (SQLite) | (B) | Yes, whenever (B) is on |

**M1 hides H2 and H3.** The worker script currently crashes before it can return a successful result, so (B) fails closed on every run. Fixing M1 alone would make H2 and H3 live. Fix all three together.

**How this was checked.** The related test files pass on this tip (411 tests, PowerShell 7.4.6 on the path) and CI is green, so none of these findings is caught by an existing test. Findings marked *Reproduced* were run with throwaway probes outside the repo: the real app on SQLite, and the real scripts against stub Exchange and Graph cmdlets. H2 and H3 used a scratch copy of the worker script with only the M1 line corrected. Findings marked *By inspection* were read, not run. Nothing was run against a live tenant, PostgreSQL, or Windows PowerShell 5.1.

**Already fixed in e872b00.** That commit landed during this review. It corrects PEM certificate loading and puts the delegate apply in a savepoint. The rollback was re-tested and works. It also introduced M2.

---

## 2. High findings (must fix)

### H1. Mass-deactivation guard no longer stops a full wipe of a small org

- **Where:** `app/directory_sync.py`, `apply_snapshot`, line 310: `if pending and (not returned_ids or len(pending) > limit) ...`
- **Failure mode:** The "empty snapshot" half of the guard still tests the raw Graph ids. Main dropped disabled accounts in the provider, so "everyone disabled" arrived as an empty snapshot and failed. This branch returns disabled accounts as people, so `returned_ids` is not empty. The limit is never below 5, so an org with 5 or fewer active synced people is fully deactivated, including by a scheduled run.
- **Reproduced:** 4 synced people, then Graph returns all 4 disabled and unlicensed. Main: run `failed`, 4 still active. This branch: run `success`, 4 deactivated, 0 active.
- **Invariant:** 4.
- **Required fix:** Test `not effective_seen_ids` instead of `not returned_ids`. Add this case as a regression test.

### H2. Failed Exchange lookups are reported as success, and delegates are deleted

- **Where:** `scripts/exchange-readonly-delegates.ps1`, `Resolve-TrusteeSmtp` and the permission loop; `app/providers/exchange_m365_readonly.py`, `fetch_delegates` and `apply_delegate_snapshot`.
- **Failure mode:** The script can drop real permissions and still return `ok: true, errors: []`. Python then replaces the delegate list with the shorter one and records `connected`. Three routes:
  1. Any `Get-EXORecipient` error, including throttling, is caught and returned as an empty string. The trustee is only counted as unknown. If the lookup was for the mailbox itself, the permission is skipped with no count.
  2. `Get-EXORecipientPermission` returns no rows while mailboxes were found. This is accepted as "nobody has Send As".
  3. Python does not validate the result shape. A mailbox entry with no `delegates` key is treated as an empty list, and the string `"false"` passes as `ok`.
- **Reproduced:** A mailbox with one valid delegate. A throttled lookup, zero permission rows, and a missing `delegates` key each ended with no delegates and `exchange_status=connected`.
- **Invariant:** 9 (and threat T9).
- **Required fix:**
  - Treat only a definite "not found" as an unknown trustee. Add every other lookup error to `errors` and exit non-zero.
  - Treat an unresolved mailbox identity as an error.
  - Treat zero permission rows with one or more mailboxes as a failure. Exchange normally lists a `SELF` entry per mailbox; confirm this on a live tenant.
  - In Python, require `ok is True`, `errors == []`, and a list of strings in `delegates` for every mailbox. Otherwise apply nothing.

### H3. Send As can be credited to the wrong person

- **Where:** `scripts/exchange-readonly-delegates.ps1`, the `$smtpByKey` index (lines 146-156) and the permission loop (line 173 on). The same resolver is in `scripts/sync-m365-delegates.ps1`, where it predates this branch.
- **Failure mode:** The index maps display name, name and alias to an address in the same table as real addresses, and the last write wins. Display names are not unique and are free text. The permission loop also ignores `AccessControlType`, so a Deny entry counts as a grant. The wrong person is then authorized in `shared_mailbox_delegates`, and the Outlook add-in serves them that mailbox's signature.
- **Reproduced:**
  - Two mailboxes named "Alex Rivera": the grant went to the second one.
  - Send As granted to `alex@example.com`, and another mailbox with the display name `alex@example.com`: the grant went to the other mailbox.
  - A Deny entry for `alex@example.com`: Alex was authorized.
- **Invariant:** 10 (and threat T10).
- **Required fix:** Index only unique identifiers: object id, GUID, distinguished name, UPN and primary SMTP. Never let another property overwrite an address. If a name matches more than one mailbox, report an error. Skip entries where `AccessControlType` is not `Allow`. Apply the same fix to the manual script.

### H4. Grant script accepts a role group that can write to Exchange

- **Where:** `scripts/grant-m365-exchange-read.ps1`, lines 117-129 and 155.
- **Failure mode:** If the role group already exists, the script only checks that the two expected roles are present. It does not reject extra roles. A group that also holds Mail Recipients gives the SignOps app, and anyone holding its certificate, write access to recipients. The script then prints "It cannot change them." It also does not look for other Exchange roles already assigned to the service principal.
- **Reproduced:** With a group that also held `Mail Recipients` and `Role Management`, the script added the service principal and printed the read-only message.
- **Invariant:** the access control behind 8 (and threat T3).
- **Required fix:** Require the group's roles to be exactly `View-Only Recipients` and the verified custom role. Check `Get-ManagementRoleAssignment` for the service principal and stop if anything else is assigned. Print the read-only statement only after those checks pass.

### H5. SignOps cannot save anything while Exchange is being read (SQLite)

- **Where:** `app/providers/exchange_m365_readonly.py`, `run_exchange_delegate_step`, line 419.
- **Failure mode:** `leases.assert_held_in` runs an `UPDATE` and opens a write transaction. The script then runs for up to 600 seconds inside that transaction. SQLite, the default database, allows one writer, so every other save fails until the script ends. The lease heartbeat cannot renew either. This is rated High because security actions are lost: an admin cannot deactivate a leaver or change delegates, and IT sign-in cannot store a session.
- **Reproduced:** `PATCH /api/employees/{id}` with `active=false` during the Exchange step failed after 5 seconds with `database is locked`, and the person stayed active.
- **Required fix:** Commit straight after the first lease check, so no transaction is open while the script runs. Check the lease again in the same transaction as the apply. Test that another connection can write during the script.

---

## 3. Medium findings

**M1 blocks (B) from working at all.** It is Medium only because it fails closed.

| ID | Area and symbol | Failure mode | Fix |
|---|---|---|---|
| M1 | `scripts/exchange-readonly-delegates.ps1` line 237, `@($outMailboxes)` | PowerShell throws "Argument types do not match" for a list built with `New-Object`. The script fails after reading everything, so the status is always `unavailable`. *Reproduced* on 7.2, 7.4 and 7.5. | Use `$outMailboxes.ToArray()`. Add a test that runs the script with stub cmdlets. Ship with H2 and H3. |
| M2 | `apply_delegate_snapshot` (e872b00) | Delegates are checked before shared flags are set. If an unflagged person is a SharedMailbox in Exchange and a delegate of a later mailbox, the apply raises and **every** delegate update is rolled back, on every run. In the opposite order, a shared mailbox is saved as a delegate (invariant 10). Both *reproduced*. | Work out all shared flags first, then build delegate lists from the final flags. |
| M3 | `run_sync` error handling | An unexpected error in the Exchange step, such as `OSError` starting `pwsh`, marks the saved Graph run `failed` with `exchange_status=off` and skips the drift check. If the process dies in this step, the run stays `success` / `off` with no finish time and no `directory_sync` audit event. Both *reproduced*. | Catch all errors around the Exchange step and store `error`. Write the Graph audit event with the Graph commit. Close unfinished runs on the next sync. |
| M4 | `directory_m365.py` `fetch`, lines 273-318 | Unknown values are treated as known. `assignedLicenses: null` counts as unlicensed and creates a shared mailbox. A missing or null `accountEnabled` counts as enabled, which clears the shared badge. A disabled `force` row with no `assignedLicenses` key is deactivated. *Reproduced.* | Require a real empty list. Carry "unknown" separately from "enabled". Pass `force` rows through when they appear with mail. |
| M5 | `_apply_shared_mailbox_flags` | The badge is cleared for any enabled `auto` row, including one set by IT, with no specific audit event. With (B) on, an enabled shared mailbox is cleared and set again on every sync, and stays cleared if Exchange fails. *Reproduced.* | Record who set the badge and clear only sync-set ones. Audit the change. Do not clear a badge Exchange has confirmed. |
| M6 | `apply_delegate_snapshot` matching | Rows are matched by address only; `external_id` and `source` are ignored. A CSV row that Graph had just reported as a conflict was then flagged shared and its delegates replaced. A leaver wrongly created as shared keeps the badge when Exchange says `UserMailbox`, and still gets delegates (T10). Rooms created by (A) are never corrected. First two *reproduced*. | Match `source=m365` and `external_id`. Use the Exchange type to correct wrong shared flags. |
| M7 | `create_shared_mailbox_employee` | An object id in upper case is stored as typed. The next sync reports a conflict and deactivates the new row (*reproduced*). The endpoint also skips the directory lease and joiner template rules, and there is no unique constraint behind its duplicate check (*by inspection*). | Store the id in lower case. Take the directory lease. Call `rules.assign_joiners`. |
| M8 | `scripts/sync-m365-delegates.ps1` lines 321-330 | `-WhatIf` stops with an error at the first missing shared mailbox, so the preview cannot be used in the case it was added for. *Reproduced.* | `continue` after the what-if message and count the row. |
| M9 | `grant-m365-exchange-read.ps1` sign-in | The Graph sign-in omits `-ContextScope Process`, the `InteractiveBrowser` check, and both disconnects, all of which the easy-connect script handles for Graph. An admin token with `AppRoleAssignment.ReadWrite.All` can remain cached on the PC. An existing role passed as `-CustomRoleName` is stripped without asking. `$IsWindows` is undefined in Windows PowerShell 5.1 and stops the script under strict mode. *By inspection.* | Copy the easy-connect guards. Disconnect in `finally`. Stop if an existing role has unexpected entries. Drop `Directory.Read.All` if it is not needed. |
| M10 | `fetch_delegates`, `_resolve_cert_path`, `scrub_exchange_stderr` | `pwsh` inherits every SignOps secret, including the admin token and database URL (*reproduced*). The PFX password is set for the whole process. A timeout kills only `pwsh`, not its children. A bare token on a stderr line is logged unredacted (*reproduced*). | Pass a minimal environment that includes the PFX password. Start a new process group and kill it on timeout. Redact token-shaped strings. |
| M11 | Mass-create guard and `static/directory.js` | A tenant with more new shared candidates than the limit (5, or 10% of synced people) fails every sync after upgrade. Leavers then stay active (*reproduced*). The page has no `allow_shared_creates` control and does not show `exchange_status` or `shared_created`, although `docs/troubleshooting.md` sends admins there for the status. | Add the override field and both columns. Describe the first-sync step in the upgrade notes. |
| M12 | `services.replace_shared_mailbox_delegates` from the worker | Every matched mailbox is rewritten and audited on every sync, even when nothing changed. Scheduled changes are recorded as `it-admin`. Real changes are hard to find. *Reproduced.* | Skip unchanged lists. Record the scheduler as the actor. |
| M13 | `Dockerfile`, `configuration_issues`, script error text | The image does not contain `scripts/`, so (B) cannot run in an image that only adds `pwsh`, and Connect still reports it as configured (*by inspection*). When Exchange denies the permission read, the script drops the reason, so the status is `unavailable` instead of `missing_permission` (*reproduced*). The unknown-delegate count is never shown or stored. | Copy the worker script into the image. Report a missing script. Pass a safe reason code. Store the count on the run. |

---

## 4. Architecture conformity

| # | Pre-build §5 invariant | Status | Note |
|---|---|---|---|
| 1 | Two Graph roles; easy-connect script unchanged | Holds | `m365_script` and `_assert_safe_script` are identical to main |
| 2 | Missing properties never make a candidate | Partial | Missing keys hold; null licenses do not (M4) |
| 3 | No promotion under `auto`; `exclude` wins | Partial | Holds in the Graph step; Exchange promotes (M6, O1) |
| 4 | Guard uses the effective set; empty snapshot fails | **Violated** | H1. The percentage limit does use the effective set |
| 5 | Mass-create guard | Holds | Usability gap in M11 |
| 6 | No deletes; seen shared rows stay active | Holds | |
| 7 | Flags outside `SYNC_FIELDS`; clear only auto-set badges | Partial | M5 |
| 8 | Worker never writes to Exchange | Holds | Script has no write cmdlets; the granted role can be too broad (H4) |
| 9 | Exchange failure never changes delegates | **Violated** | H2. Failures the script does report are handled correctly |
| 10 | Delegate rules; unknown trustees counted | **Violated** | H3, M2. The count is discarded |
| 11 | No secrets in logs, run errors or Connect | Partial | Run errors and Connect are clean; log redaction has a gap (M10) |
| 12 | List argv, `-File`, pinned script, checks, timeout | Partial | Child processes survive a timeout (M10) |
| 13 | No device code, Cloud Shell or stored admin sign-in | Partial | Host checks exist; sign-in checks are missing (M9) |
| 14 | Add-in returns 403 without a mapping | Holds | Add-in code unchanged; wrong mappings come from H3 |
| 15 | `example.com` placeholders only | Minor | `tests/test_exchange_m365_readonly.py` line 44 uses a tenant name that is not an `example` placeholder |
| 16 | Only the environment variable enables (B) | Holds | The worker never reads AppMeta |
| 17 | Graph stays saved; no partial Exchange apply | Partial | Data is correct since e872b00; the run can still be reported as failed (M3) |
| 18 | No `ConnectionUri` | Holds | |

Also confirmed:

- The new create endpoint requires an admin, rejects unknown fields, and goes through the existing viewer and CSRF checks.
- `shared_mailbox_sync` accepts only the three allowed values, and changes to it are audited.
- The new Connect and People UI uses text nodes and `api()`, with no `innerHTML`.
- The temporary PFX is created with owner-only access and was deleted in every probe run.

---

## 5. Test gaps

Each High finding needs a regression test. These are the missing tests that let the findings through:

1. **The worker script is never run.** Tests only parse it and search its text. Run it with stub cmdlets for success, throttling, zero permissions, access denied, duplicate names and Deny entries (M1, H2, H3).
2. **No end-to-end delegate test.** `test_directory_sync_exchange_step_mocked` replaces the whole Exchange step. Nothing checks that existing delegates survive a failed sync through `run_sync`.
3. **Guard edge case.** The license-strip test uses 20 of 40 people. Add an org with 5 or fewer where everyone is disabled (H1).
4. **Grant script.** Tests only look for a few words. Run it with stub cmdlets: extra roles on the group, leftover entries on the custom role, and a service principal that already has other roles (H4).
5. **Database access during the Exchange step** (H5), and a process death or unexpected error in that step (M3).
6. **Unknown Graph values:** null licenses, and missing or null `accountEnabled` (M4).
7. **Manual script:** `-WhatIf` with a missing shared mailbox (M8). The current create test does not use `-WhatIf`.
8. **Create endpoint:** upper-case object id followed by a sync, and explicit viewer and CSRF cases for this route (M7).
9. **Static ban on `ConnectionUri`** looks for `-ConnectionUri`. The script passes parameters in a hashtable, so a `ConnectionUri =` entry would not be caught. The write-cmdlet ban also misses `Enable-`, `Disable-` and `Update-`.

---

## 6. Open findings

Needs an owner decision:

- **O1. Can Exchange promote an existing `auto` row?** Invariant 3 says never. The design's "Apply vs type" section allows it for `SharedMailbox`, and the code follows the design. Recommendation: allow it only for a row matched by `external_id`, and update the invariant.
- **O2. First run of (B) replaces delegates chosen by IT.** Every matched mailbox is overwritten with no preview and no removal limit. The design accepts full replacement. Recommendation: add a removal limit with an override, like the deactivation guard. It would also limit the damage from any future H2-type bug.
- **O3. Shared mailboxes already added by CSV stay in conflict.** `docs/phase2d-outlook-addin.md` told admins to create these rows. They now conflict on every sync, and the create endpoint returns 409 for them. Recommendation: add an explicit "link to Microsoft 365" action.

Low or not checked:

- **O4.** The fallback in `sync-m365-delegates.ps1` warns when a mailbox cannot be read and then still saves the shorter delegate list. This is already on main. It is the same problem as H2 and should be fixed with it.
- **O5.** `exchange_m365_readonly.py` and `directory_sync.py` are over the 300-line guideline, and several imports sit inside functions without a stated reason.
- **O6.** Confirm on a test tenant before (B) is announced: the real format of `Trustee`, `Identity` and `GrantSendOnBehalfTo`; the `SELF` row assumption in H2; certificate sign-in with the generated PFX; and whether the two roles are enough for the three read cmdlets.
- **O7.** On PostgreSQL, H5 should hold a transaction and the lease row open, not block all writes. This was not tested.

**To re-review:** fix H1 to H5 with M1 and M2, and add the tests in section 5, items 1 to 5. (A) can be reviewed separately from (B). For (A), H1 is the only High finding.
