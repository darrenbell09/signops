"""Read-only directory sync into SQLite (Phase 2a).

Idempotent: running twice with the same directory produces no changes the second time.
Users that disappear from the directory (or are disabled/suspended) are deactivated, not
deleted, so audit history and template assignments survive a re-hire or a mistake.
"""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session

from app import leases, models
from app.config import get_settings
from app.models import utcnow
from app.providers.base import DirectorySnapshot, DirectorySyncProvider
from app.providers.directory_http import DirectoryError

log = logging.getLogger("signops.directory")

SYNC_FIELDS = (
    "first_name",
    "last_name",
    "display_name",
    "job_title",
    "department",
    "office",
    "phone",
    "mobile",
    "company",
)

# In-process fast path. The cross-process guarantee is the "directory" lease (app/leases.py),
# shared with rules apply, so a sync never interleaves with an apply in any worker.
_sync_lock = threading.Lock()
DIRECTORY_LEASE = "directory"
ABANDONED_ERROR = "abandoned: the worker running this sync stopped before it finished"
LOST_LOCK_ERROR = "lost the directory lock (it expired or another worker took it over); nothing was saved"


class SyncInProgress(Exception):
    pass


class DatabaseBusy(SyncInProgress):
    """The database stayed write-locked, so the directory lease could not be checked."""


def lease_ttl() -> float:
    return float(min(max(get_settings().lock_lease_ttl_seconds, 30), 3600))


def _engine_of(db: Session):
    return db.get_bind()


@contextmanager
def directory_lock(engine, *, owner: str | None = None, busy_timeout_ms: int | None = None) -> Iterator[leases.Lease]:
    """Hold the directory lock: the in-process lock, then the cross-process lease.
    Raises SyncInProgress if either is held elsewhere."""
    if not _sync_lock.acquire(blocking=False):
        raise SyncInProgress("A directory sync is already running")
    try:
        try:
            lease = leases.acquire(engine, DIRECTORY_LEASE, ttl=lease_ttl(), owner=owner,
                                   busy_timeout_ms=busy_timeout_ms)
        except leases.LeaseDbBusy as exc:
            raise DatabaseBusy("The database is busy; try again") from exc
        except leases.LeaseBusy as exc:
            raise SyncInProgress("A directory sync or rules apply is running in another worker") from exc
        with leases.keep(engine, lease, ttl=lease_ttl()):
            yield lease
    finally:
        _sync_lock.release()


def get_sync_providers() -> dict[str, DirectorySyncProvider]:
    from app.providers.directory_google import GoogleWorkspaceDirectoryProvider
    from app.providers.directory_m365 import Microsoft365DirectoryProvider

    return {
        "m365": Microsoft365DirectoryProvider(),
        "google": GoogleWorkspaceDirectoryProvider(),
    }


def deactivation_limit(active_synced: int) -> int:
    pct = max(get_settings().directory_sync_max_deactivate_pct, 0.0)
    return max(5, math.floor(active_synced * pct / 100))


def _close_abandoned_runs(db: Session, lease: leases.Lease) -> int:
    """Only a directory-lease holder creates "running" rows, so while we hold the lease any
    "running" row belongs to a worker that died. Close them (all orgs), audit, and commit."""
    stale = db.query(models.DirectorySyncRun).filter(models.DirectorySyncRun.status == "running").all()
    now = utcnow()
    for run in stale:
        run.status = "failed"
        run.error = ABANDONED_ERROR
        run.finished_at = now
        db.add(models.AuditEvent(
            organization_id=run.organization_id, actor="system", action="directory_sync_abandoned",
            detail=f"sync_run={run.id} provider={run.provider} previous_owner={'yes' if lease.took_over_from else 'unknown'}",
        ))
    if stale:
        db.commit()
        log.warning("closed %d abandoned directory sync run(s)", len(stale))
    return len(stale)


def run_sync(
    db: Session,
    org: models.Organization,
    provider: DirectorySyncProvider,
    *,
    allow_deactivations: int = 0,
    trigger: str = "manual",
    due: Callable[[Session], bool] | None = None,
) -> models.DirectorySyncRun | None:
    """One directory sync under the directory lock (raises SyncInProgress if it is held).

    trigger: "manual" (admin API) or "schedule". due: optional check made under the lock;
    if it returns False nothing runs and None is returned (another worker just synced).
    """
    actor = "scheduler" if trigger == "schedule" else "it-admin"
    with directory_lock(_engine_of(db)) as lease:
        _close_abandoned_runs(db, lease)
        if due is not None and not due(db):
            return None
        run = models.DirectorySyncRun(organization_id=org.id, provider=provider.name, status="running",
                                      trigger=trigger)
        db.add(run)
        db.commit()
        try:
            try:
                snapshot = provider.fetch()
                apply_snapshot(db, org, snapshot, run, allow_deactivations=allow_deactivations)
                run.status = "success"
                db.flush()  # holds the SQLite write lock from here to COMMIT ...
                leases.assert_held_in(db, lease, ttl=lease_ttl())  # ... so this check (and renewal) is fenced
            except leases.LeaseLost:
                db.rollback()
                run.status = "failed"
                run.error = LOST_LOCK_ERROR
                log.error("directory sync for %s not saved: lost the directory lease", provider.name)
            except DirectoryError as exc:
                db.rollback()
                run.status = "failed"
                run.error = str(exc)[:500]
                log.warning("directory sync failed: %s", run.error)
            except Exception as exc:  # never leak internals (could include request data) to the UI
                db.rollback()
                run.status = "failed"
                run.error = f"{provider.name}: unexpected error ({type(exc).__name__})"
                log.exception("directory sync crashed for %s", provider.name)
            run.finished_at = utcnow()
            detail = (
                f"provider={provider.name} status={run.status} created={run.created} "
                f"updated={run.updated} deactivated={run.deactivated} groups={run.groups}"
            )
            if trigger != "manual":
                detail += f" trigger={trigger} sync_run={run.id}"
            db.add(models.AuditEvent(organization_id=org.id, actor=actor, action="directory_sync", detail=detail))
            db.commit()
            db.refresh(run)
            if run.status == "success":
                # Pending drift for IT review (never applied here). Failures are logged, not raised.
                from app import rules

                rules.record_drift_after_sync(db, org.id, run.id)
                db.refresh(run)
            return run
        finally:
            close = getattr(provider, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # never mask the sync outcome
                    log.warning("directory provider close failed for %s", provider.name)


def apply_snapshot(
    db: Session,
    org: models.Organization,
    snapshot: DirectorySnapshot,
    run: models.DirectorySyncRun,
    *,
    allow_deactivations: int = 0,
) -> None:
    source = snapshot.provider
    employees = db.query(models.Employee).filter(models.Employee.organization_id == org.id).all()
    by_external = {(e.source, e.external_id): e for e in employees if e.external_id}
    by_email = {e.email.lower(): e for e in employees}

    # Mass-deactivation guard, computed before any write. A partial upstream result
    # (OU-scoped role, narrowed permission, paging bug) must not silently offboard people.
    returned_ids = {p.external_id for p in snapshot.people if p.external_id}
    active_synced = [e for e in employees if e.source == source and e.external_id and e.active]
    pending = [e for e in active_synced if e.external_id not in returned_ids]
    limit = deactivation_limit(len(active_synced))
    if pending and (not returned_ids or len(pending) > limit) and len(pending) > allow_deactivations:
        raise DirectoryError(
            f"{source}: this sync would deactivate {len(pending)} of {len(active_synced)} synced "
            f"people (limit {limit}). Nothing was changed. Check the directory permissions/scope; "
            f"if the removals are expected, re-run with allow_deactivations={len(pending)}."
        )

    default_tpl = (
        db.query(models.SignatureTemplate)
        .filter(
            models.SignatureTemplate.organization_id == org.id,
            models.SignatureTemplate.is_default.is_(True),
        )
        .order_by(models.SignatureTemplate.id)
        .first()
    )

    seen_ids: set[str] = set()
    ext_to_employee: dict[str, models.Employee] = {}
    joiners: list[models.Employee] = []  # created by this sync (CSV-adopted rows are not joiners)
    for person in snapshot.people:
        if not person.external_id or person.external_id in seen_ids:
            run.skipped += 1
            continue
        seen_ids.add(person.external_id)
        email = person.email.lower()
        emp = by_external.get((source, person.external_id))
        if emp is None:
            candidate = by_email.get(email)
            # Adopt a CSV-imported row with the same email; never steal another sync's row.
            if candidate is not None and (candidate.source in ("csv", "") or (
                candidate.source == source and not candidate.external_id
            )):
                emp = candidate
            elif candidate is not None:
                run.conflicts += 1
                continue

        if emp is None:
            emp = models.Employee(
                organization_id=org.id,
                email=email,
                source=source,
                external_id=person.external_id,
                template_id=default_tpl.id if default_tpl else None,
                template_source="default",
                template_assigned_at=utcnow(),
                active=True,
                **{f: getattr(person, f) or "" for f in SYNC_FIELDS},
            )
            db.add(emp)
            joiners.append(emp)
            by_email[email] = emp
            run.created += 1
        else:
            changed = False
            if emp.email.lower() != email:
                clash = by_email.get(email)
                if clash is not None and clash is not emp:
                    run.conflicts += 1
                    continue
                by_email.pop(emp.email.lower(), None)
                emp.email = email
                by_email[email] = emp
                changed = True
            if emp.source != source or emp.external_id != person.external_id:
                emp.source = source
                emp.external_id = person.external_id
                changed = True
            for f in SYNC_FIELDS:
                value = getattr(person, f) or ""
                if (getattr(emp, f) or "") != value:
                    setattr(emp, f, value)
                    changed = True
            if not emp.active:
                emp.active = True
                changed = True
            if changed:
                run.updated += 1
            else:
                run.unchanged += 1
        ext_to_employee[person.external_id] = emp
    run.skipped += snapshot.skipped

    for emp in employees:
        if emp.source == source and emp.external_id and emp.external_id not in seen_ids and emp.active:
            emp.active = False
            run.deactivated += 1

    db.flush()
    _sync_groups(db, org, source, snapshot, ext_to_employee, run)
    db.flush()
    # S1: joiners get their rule-resolved template in this same transaction, after group and
    # OU membership is written. Existing users who moved are left for IT review (drift).
    from app import rules

    rules.assign_joiners(db, org.id, joiners)


ROOT_OU_KEY = "/"


def _rekey_root_ou(existing: dict, key: str):
    """Upgrade path: a root-OU row stored under another key (e.g. a Google orgUnitId) is
    re-keyed to "/" instead of being deleted and recreated, so its id and members survive."""
    for old_key, row in list(existing.items()):
        if old_key != key and row.kind == "orgunit" and row.name == ROOT_OU_KEY:
            del existing[old_key]
            row.external_id = key
            existing[key] = row
            return row
    return None


def _sync_groups(db, org, source, snapshot, ext_to_employee, run) -> None:
    existing = {
        g.external_id: g
        for g in db.query(models.DirectoryGroup).filter(
            models.DirectoryGroup.organization_id == org.id,
            models.DirectoryGroup.source == source,
        )
    }
    keep: set[str] = set()
    now = utcnow()
    for g in snapshot.groups:
        if g.external_id in keep:
            continue
        keep.add(g.external_id)
        row = existing.get(g.external_id)
        if row is None and g.kind == "orgunit" and g.external_id == ROOT_OU_KEY:
            row = _rekey_root_ou(existing, g.external_id)
        if row is None:
            row = models.DirectoryGroup(
                organization_id=org.id, source=source, external_id=g.external_id
            )
            db.add(row)
        row.name, row.email, row.kind, row.synced_at = g.name, g.email, g.kind, now
        db.flush()
        wanted = {ext_to_employee[m].id for m in g.member_external_ids if m in ext_to_employee}
        current = {m.employee_id: m for m in row.members}
        for emp_id, member in current.items():
            if emp_id not in wanted:
                row.members.remove(member)
        for emp_id in wanted - current.keys():
            row.members.append(models.DirectoryGroupMember(employee_id=emp_id))
    for ext_id, row in existing.items():
        if ext_id not in keep:
            db.delete(row)
    run.groups = len(keep)
