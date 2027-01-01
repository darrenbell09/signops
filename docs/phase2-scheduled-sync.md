# Phase 2: scheduled directory sync and the multi-worker lock

Status: merged (#32). Closes two rows of the "Open follow-ups" table in
[`PROJECT_PLAN.md`](PROJECT_PLAN.md): **Multi-worker lock** and **Scheduled directory sync**.
PROJECT_PLAN had no design for either, so this is the smallest safe design.

## Goals

- A directory sync, a rules apply and a Gmail push are each safe when SignOps runs several
  uvicorn/gunicorn workers or processes on one SQLite file, and after a worker crashes or the
  container restarts.
- Directory sync can run on a schedule. It is **off by default**, never widens what a manual
  sync may do, and leaves rule drift for IT to review.
- No new permissions: no new provider scope, role or API. The schedule calls the same
  read-only fetch that the manual sync uses.

## 1. Lease lock (`app/leases.py`, table `app_leases`)

Before this change, the locks were `threading.Lock`s, which only work inside one process.

One row per lock name:

| column | meaning |
|---|---|
| `name` | `directory` (sync and rules apply) or `gmail_push` |
| `owner` | `host:pid:thread`, for logs and audit |
| `token` | random per acquire; renew and release must match it |
| `acquired_at`, `renewed_at`, `expires_at` | wall-clock epoch seconds (see "Wall clock" below) |
| `generation` | goes up on every acquire (fencing counter) |

- **Atomic across processes.** Each acquire, renew and release is one read-then-write inside
  `BEGIN IMMEDIATE` on its own connection (busy timeout 10 s). SQLite then allows only one
  writer, so two workers can never both see "free" and both take the lease.
- **Survives crashes.** The holder renews every TTL/3 from a heartbeat thread. A worker that
  dies stops renewing, and the next acquirer takes the lease over after at most one TTL
  (`LOCK_LEASE_TTL_SECONDS`, default 120, clamped to 30–3600). `took_over_from` records it.
- **A stale holder can't do harm.**
  - Renew and release need the token, and the heartbeat never revives an expired lease. A
    paused or slow ex-holder therefore can't extend or free the new holder's lease.
  - Directory sync also runs a **fencing check** (`assert_held_in`) inside its own write
    transaction, after its writes are flushed and right before COMMIT. Once a SQLite
    transaction has written, it holds the database write lock, so no takeover can commit
    between the check and our COMMIT.
  - The fencing check **renews the lease on the sync's own connection**, matching on the
    token only (`UPDATE … SET expires_at = now + TTL WHERE name = … AND token = …`, exactly
    one row). It does not require `expires_at > now`, and it ignores the heartbeat's "lost"
    flag. The heartbeat can't renew while the sync holds the write lock, so a write phase
    longer than about 2/3 of the TTL would otherwise fail itself. A takeover always changes
    the token, so a matching token means nobody took over, and the renewal commits or rolls
    back with the sync's own work. A holder that was paused past its TTL but not taken over
    still saves.
  - If another worker took the lease over, the sync rolls back and the run fails with "lost
    the directory lock (it expired or another worker took it over); nothing was saved".
- **Gmail push stops cleanly if it loses its lease.** Between per-mailbox writes the push
  checks whether the heartbeat flagged the `gmail_push` lease as lost. Right before each
  mailbox write it also checks synchronously, by token, that it still holds the lease, so a
  worker resumed after a pause doesn't write once more before the heartbeat notices. A mailbox
  skipped this way is `not_attempted` with code `lease_lost`, and the run stops even if it was
  the last mailbox. The push starts no new mailbox, records the ones already in flight, and
  ends the run `stopped` with error code `lease_lost` (remaining mailboxes `not_attempted`).
  It writes a `gmail_push_lease_lost` audit event next to the usual `gmail_push` run summary.
  - A fatal mailbox error (for example `dwd_not_authorized`) wins over a lost lease: the run
    keeps the fatal code, so the API still answers `403` with setup guidance. The lost lease
    is still audited.
- **Abandoned runs are closed.** Only a holder of the directory lease creates `running` sync
  rows. So the next holder marks any `running` row as failed ("abandoned: …") and writes a
  `directory_sync_abandoned` audit event (actor `system`).
- **Locked database.** A database that stays write-locked past the busy timeout is reported
  as busy, never as "lock acquired":
  - rules apply answers `409 db_locked`;
  - sync answers `409`.
- **Fast path kept.** The in-process `threading.Lock`s stay in front as a cheap first check.
- **Scope.** A lease spans the processes on one host that share the SQLite file. It is not a
  distributed lock across hosts. SignOps ships on one SQLite file per deployment.
- **Wall clock.** Lease times are wall-clock epoch seconds (`time.time()`), so every process
  compares them the same way. A large clock step on the host (manual change, a VM resume, a
  bad NTP jump) shifts every lease by that amount: a step forward can make a live lease look
  expired, so another worker may take it over (the fencing check then stops the old holder's
  sync from saving). A step back keeps a crashed holder's lease alive longer. Keep the host
  clock NTP-synced.

Users of the leases:

| work | lease | when busy |
|---|---|---|
| directory sync (manual, cron or scheduled) | `directory` | `409` / scheduler outcome `busy` |
| rules apply | `directory` (shared, so a sync never interleaves with an apply) | `409 sync_running` |
| Gmail push | `gmail_push` | `409` |

## 2. Scheduler (`app/scheduler.py`)

**Off by default.** It runs only when all three of these are set:

Scheduled M365 runs use the same `apply_snapshot` path as manual sync, including optional
**Exchange delegate sync** when `M365_EXCHANGE_DELEGATE_SYNC=1` (after Graph commits; never
rolls back Graph on Exchange failure). Scheduled runs still use `allow_deactivations=0` and
`allow_shared_creates=0` unless you trigger a manual sync with overrides.

```
DIRECTORY_SYNC_SCHEDULE_MINUTES=360          # cadence; clamped to 15..10080 (1 week)
DIRECTORY_SYNC_SCHEDULE_PROVIDERS=google     # comma-separated: google, m365
SSO_PROVIDERS=entra  or  SIGNOPS_ADMIN_TOKEN=…   # a guard for the directory data
```

The guard is IT sign-in (slice 2e) or the admin token. With sign-in on, the scheduler doesn't
need the break-glass token: it runs in process and never authenticates, and the console that
shows its results is behind sign-in. The token stays refused unless `SSO_ALLOW_ADMIN_TOKEN=true`.
`GET /api/directory/status` reports the guard as `admin_guard`: `token`, `sso` or `sso+token`.

Partial configuration does not start the scheduler. It logs a warning and the reason is
shown in `GET /api/directory/status` → `schedule.disabled_reason`.

Settings are read once at startup. **Changing any schedule or lease setting
(`DIRECTORY_SYNC_SCHEDULE_*`, `LOCK_LEASE_TTL_SECONDS`, the admin token) needs a restart of
every worker.**

**How it runs:**
- Each worker with the schedule enabled starts one daemon thread from the app lifespan. The
  thread sleeps a random 0–30 s first, so workers that start together are spread out, then
  ticks every 60 s.
- A provider is **due** when no run of it (manual or scheduled, any status) started within
  the cadence.
  - A manual sync therefore resets the clock.
  - A failed run counts as the attempt for its window, so an outage is retried once per
    cadence, not every minute. That means a failed scheduled run is retried **only after a
    full cadence**, which can be up to 7 days at the maximum setting (10080 minutes). Run a
    manual sync to retry sooner.
- Due providers go through the same `run_sync` that the manual sync uses, holding the
  `directory` lease. Due-ness is checked again **under the lease**, so when two workers both
  see "due", only one syncs; the other reports `skipped` or `busy`.

**What scheduled runs never do:**
- They always pass `allow_deactivations=0`, so the mass-deactivation guard always applies.
  A run that would deactivate too many people fails and changes nothing, exactly like a
  manual one. Only IT can override it, with a manual run.
- They never apply rule drift. Joiners get their rule template as before, and movers are
  recorded as drift (`rule_drift_detected`) for IT to review in the console.

**Audit and API:**
- The `directory_sync` audit event has actor `scheduler`, and its detail ends with
  `trigger=schedule sync_run=<id>`. The manual audit detail is unchanged.
- Each sync run has a `trigger` column (`manual` | `schedule`), shown in
  `/api/directory/runs`. Existing databases get it automatically (constant server default
  `manual`).
- `GET /api/directory/status` has a `schedule` block: `enabled`, `minutes`, `providers`,
  `disabled_reason` and `next_due` per provider.

## 3. External cron instead (no new endpoint)

Leave the in-app schedule off and call the existing admin endpoint from cron, a systemd
timer or a Kubernetes CronJob. It takes the same lease, so it is safe alongside the app's
workers:

```
curl -fsS -X POST -H "Authorization: Bearer $SIGNOPS_ADMIN_TOKEN" \
  https://signops.example.internal/api/directory/sync/google
```

A `409` means another sync or rules apply is running; the next cron run will pick it up. Keep
the token in the cron host's secret store, never in the crontab line itself.

## 4. Tests

- `tests/test_leases.py`:
  - acquire, renew and release semantics, and token matching;
  - expiry takeover;
  - a stale holder can't renew or free a newer lease;
  - the fencing check and `LeaseDbBusy` (only for a database still locked after the busy
    timeout; other errors such as a missing table or a read-only file propagate unchanged);
  - the fencing check renews an expired lease nobody took over (even with the "lost" flag
    set), and still refuses once another owner took it over;
  - the heartbeat keeps a lease past its TTL and flags a lost lease;
  - an 8-thread race on separate engines and a 5-process race, each with exactly one winner;
  - a crashed process's lease is busy until its TTL, then taken over.
- `tests/test_scheduled_sync.py`:
  - off by default and partial-config reasons, with clamping;
  - due, not due and re-due, and the failed-run window;
  - audit actor and trigger;
  - the guard is never overridden, and drift waits for review;
  - the status block and the thread start/stop;
  - a foreign lease makes sync, tick and rules apply refuse;
  - a lease lost mid-fetch saves nothing and doesn't free the new holder;
  - a write phase longer than the TTL, with no takeover, still saves;
  - abandoned rows are closed and audited, and due is re-checked under the lock;
  - 2 threads ticking, 3 processes racing manual syncs and 3 processes ticking: each gives
    exactly one sync;
  - migration of an old database.
- `tests/test_gmail_push.py`:
  - a push refuses (`409`, no writes) while another worker holds `gmail_push`;
  - a push that loses its lease mid-run stops after the current mailbox (`lease_lost`,
    audited) and writes nothing more;
  - the lease is lost during the last mailbox's GET, with or without the heartbeat having
    noticed: the run still ends `lease_lost`, audited, with no write for that mailbox;
  - the same with three mailboxes in flight at once: none of them writes;
  - a fatal `dwd_not_authorized` and a lost lease in the same run: `403 dwd_not_authorized`,
    and the lost lease is still audited.
