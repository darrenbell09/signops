"""Scheduled directory sync (Phase 2). Off by default.

Every worker that has the schedule enabled runs one daemon thread. It wakes up every
TICK_SECONDS and, for each configured provider, asks "is a sync due?". A sync is due when no
run of that provider (manual or scheduled, any status) has started within the cadence. Due
syncs go through directory_sync.run_sync, which:
- takes the cross-process directory lease (app/leases.py), so only one worker syncs and a
  sync never interleaves with a rules apply;
- re-checks "due" under the lease, so two workers that both saw "due" don't sync twice;
- never overrides the mass-deactivation guard (allow_deactivations=0);
- records rule drift for IT review and never applies it;
- writes the directory_sync audit event with actor=scheduler and trigger=schedule.

A failed run also counts as the attempt for that window, so an outage is retried once per
cadence, not every tick. External cron is the alternative: call
POST /api/directory/sync/{provider} with the admin bearer token. It takes the same lease.
"""

from __future__ import annotations

import logging
import random
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app import directory_sync, models, services
from app.config import get_settings

log = logging.getLogger("signops.scheduler")

TICK_SECONDS = 60.0
MIN_MINUTES = 15
MAX_MINUTES = 7 * 24 * 60


def schedule_minutes() -> int:
    """0 = off; otherwise the cadence, clamped to MIN_MINUTES..MAX_MINUTES."""
    raw = get_settings().directory_sync_schedule_minutes
    if raw <= 0:
        return 0
    return min(max(raw, MIN_MINUTES), MAX_MINUTES)


def schedule_providers() -> list[str]:
    known = set(directory_sync.get_sync_providers())
    names: list[str] = []
    for part in get_settings().directory_sync_schedule_providers.split(","):
        name = part.strip().lower()
        if not name or name in names:
            continue
        if name not in known:
            log.warning("scheduled sync: ignoring unknown provider %r", name[:20])
            continue
        names.append(name)
    return names


def disabled_reason() -> str | None:
    """Why the schedule is off, or None if it is enabled."""
    if schedule_minutes() == 0:
        return "DIRECTORY_SYNC_SCHEDULE_MINUTES is not set"
    if not schedule_providers():
        return "DIRECTORY_SYNC_SCHEDULE_PROVIDERS names no known provider"
    if not guard_mode():
        return "set SSO_PROVIDERS (IT sign-in) or SIGNOPS_ADMIN_TOKEN (directory data must be guarded)"
    return None


def guard_mode() -> str:
    """What guards the directory data the schedule writes: "sso" (IT sign-in; the break-glass
    token is not needed and stays refused unless SSO_ALLOW_ADMIN_TOKEN=true), "token", or ""
    (unguarded: the schedule stays off). The scheduler itself never authenticates; this only
    makes sure it can't fill an install that has neither IT sign-in nor an admin token."""
    from app import sso  # deferred: app.sso pulls in the web layer

    if sso.sso_enabled():
        return "sso"
    token = get_settings().signops_admin_token
    return "token" if token is not None and token.get_secret_value() else ""


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def is_due(db: Session, org_id: int, provider: str, minutes: int, now: datetime) -> bool:
    last = (
        db.query(models.DirectorySyncRun.started_at)
        .filter(models.DirectorySyncRun.organization_id == org_id, models.DirectorySyncRun.provider == provider)
        .order_by(models.DirectorySyncRun.started_at.desc(), models.DirectorySyncRun.id.desc())
        .first()
    )
    if last is None or last[0] is None:
        return True
    return _aware(last[0]) <= now - timedelta(minutes=minutes)


def next_due(db: Session, org_id: int, provider: str, minutes: int) -> datetime | None:
    last = (
        db.query(models.DirectorySyncRun.started_at)
        .filter(models.DirectorySyncRun.organization_id == org_id, models.DirectorySyncRun.provider == provider)
        .order_by(models.DirectorySyncRun.started_at.desc(), models.DirectorySyncRun.id.desc())
        .first()
    )
    if last is None or last[0] is None:
        return None  # due now
    return _aware(last[0]) + timedelta(minutes=minutes)


def tick(session_factory, *, now: datetime | None = None) -> dict[str, str]:
    """One scheduler pass. Returns provider -> outcome (for tests and logs):
    disabled | not_configured | not_due | busy | skipped (another worker just synced) |
    success | failed | error."""
    if disabled_reason() is not None:
        return {}
    minutes = schedule_minutes()
    outcomes: dict[str, str] = {}
    providers = directory_sync.get_sync_providers()
    for name in schedule_providers():
        provider = providers[name]
        at = now or datetime.now(timezone.utc)
        db: Session = session_factory()
        try:
            if provider.status()["missing"]:
                outcomes[name] = "not_configured"
                continue
            org = services.get_or_bootstrap_org(db)
            if not is_due(db, org.id, name, minutes, at):
                outcomes[name] = "not_due"
                continue
            try:
                run = directory_sync.run_sync(
                    db, org, provider, allow_deactivations=0, trigger="schedule",
                    due=lambda s, org_id=org.id, n=name: is_due(s, org_id, n, minutes, now or datetime.now(timezone.utc)),
                )
            except directory_sync.SyncInProgress:
                outcomes[name] = "busy"  # another worker is syncing or applying; try next tick
                continue
            outcomes[name] = "skipped" if run is None else run.status
        except Exception as exc:  # never kill the scheduler thread
            db.rollback()
            outcomes[name] = "error"
            log.exception("scheduled sync for %s crashed (%s)", name, type(exc).__name__)
        finally:
            db.close()
    for name, outcome in outcomes.items():
        if outcome in ("success", "failed", "error"):
            log.info("scheduled sync %s: %s", name, outcome)
    return outcomes


class Scheduler(threading.Thread):
    def __init__(self, session_factory, *, tick_seconds: float = TICK_SECONDS):
        super().__init__(name="signops-sync-scheduler", daemon=True)
        self.session_factory = session_factory
        self.tick_seconds = tick_seconds
        self.stopped = threading.Event()

    def run(self) -> None:
        # Spread workers that start together so they don't all hit the lease at once.
        first = random.uniform(0, min(self.tick_seconds, 30.0))
        delay = first
        while not self.stopped.wait(delay):
            try:
                tick(self.session_factory)
            except Exception:  # pragma: no cover - tick already catches per provider
                log.exception("scheduler tick failed")
            delay = self.tick_seconds

    def stop(self, timeout: float = 5.0) -> None:
        self.stopped.set()
        if self.is_alive():
            self.join(timeout=timeout)


def start(session_factory) -> Scheduler | None:
    reason = disabled_reason()
    if reason is not None:
        if get_settings().directory_sync_schedule_minutes > 0 or get_settings().directory_sync_schedule_providers:
            log.warning("scheduled directory sync not started: %s", reason)
        return None
    sched = Scheduler(session_factory)
    sched.start()
    log.info("scheduled directory sync every %d minutes for %s", schedule_minutes(), ", ".join(schedule_providers()))
    return sched
