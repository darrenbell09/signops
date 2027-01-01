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

from app import leases, models, rules, services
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


def shared_create_limit(active_synced: int) -> int:
    """Same formula as deactivation_limit; caps how many new shared rows one run may create."""
    return deactivation_limit(active_synced)


def _shared_sync_mode(emp: models.Employee) -> str:
    mode = (emp.shared_mailbox_sync or "auto").strip().lower()
    return mode if mode in ("auto", "exclude", "force") else "auto"


def _person_effectively_seen(person, emp: models.Employee | None) -> bool:
    """Whether this Graph person keeps their synced row active after heuristic / IT policy."""
    if person.account_enabled is True:
        return True
    if person.account_enabled is None and emp is not None:
        return True  # unknown Graph value: keep the existing row; do not clear badges
    if emp is None:
        return bool(person.is_shared_mailbox)
    mode = _shared_sync_mode(emp)
    if mode == "force":
        return True
    if mode == "exclude":
        return False
    if emp.is_shared_mailbox:
        return True
    return False


def _flag_source(emp: models.Employee) -> str:
    src = (emp.shared_mailbox_flag_source or "sync").strip().lower()
    return src if src in ("sync", "manual", "exchange") else "sync"


def _apply_shared_mailbox_flags(
    db: Session, org_id: int, emp: models.Employee, person, *, actor: str = "it-admin"
) -> bool:
    """Adjust is_shared_mailbox per sync policy; returns True if the flag changed."""
    before = bool(emp.is_shared_mailbox)
    mode = _shared_sync_mode(emp)
    if person.account_enabled is True:
        if mode == "auto" and emp.is_shared_mailbox and _flag_source(emp) == "sync":
            emp.is_shared_mailbox = False
            emp.shared_mailbox_flag_source = "sync"
            services.audit(
                db,
                org_id,
                "shared_mailbox_flag_changed",
                f"email={emp.email} is_shared_mailbox=True->False source=graph_sync "
                f"flag_source=sync clears_only",
                actor=actor,
            )
    elif mode == "force":
        if not emp.is_shared_mailbox:
            emp.is_shared_mailbox = True
            emp.shared_mailbox_flag_source = "sync"
    elif mode == "exclude":
        pass  # never set shared from sync
    elif not emp.is_shared_mailbox and person.is_shared_mailbox and mode == "auto":
        pass  # no auto-promote of existing licensed rows
    elif emp.is_shared_mailbox and person.is_shared_mailbox:
        pass  # keep badge while effectively seen
    return bool(emp.is_shared_mailbox) != before


def _unique_snapshot_people(snapshot: DirectorySnapshot) -> list:
    seen: set[str] = set()
    out = []
    for person in snapshot.people:
        if not person.external_id or person.external_id in seen:
            continue
        seen.add(person.external_id)
        out.append(person)
    return out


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
    allow_shared_creates: int = 0,
    allow_delegate_removals: int = 0,
    confirm_exchange_delegates: bool = False,
    exchange_preview_fingerprint: str | None = None,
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
        run = models.DirectorySyncRun(
            organization_id=org.id,
            provider=provider.name,
            status="running",
            trigger=trigger,
            exchange_status="off",
        )
        db.add(run)
        db.commit()
        run_id = run.id
        graph_committed = False
        try:
            try:
                snapshot = provider.fetch()
                apply_snapshot(
                    db,
                    org,
                    snapshot,
                    run,
                    allow_deactivations=allow_deactivations,
                    allow_shared_creates=allow_shared_creates,
                    actor=actor,
                )
                db.flush()
                leases.assert_held_in(db, lease, ttl=lease_ttl())
                db.commit()
                graph_committed = True
                graph_detail = (
                    f"provider={provider.name} phase=graph status=success created={run.created} "
                    f"updated={run.updated} deactivated={run.deactivated} groups={run.groups} "
                    f"shared_created={run.shared_created} sync_run={run.id}"
                )
                db.add(
                    models.AuditEvent(
                        organization_id=org.id,
                        actor=actor,
                        action="directory_sync",
                        detail=graph_detail,
                    )
                )
                db.commit()
                if provider.name == "m365":
                    from app.providers import exchange_m365_readonly as exo

                    if get_settings().m365_exchange_delegate_sync:
                        exchange_error: str | None = None
                        try:
                            run.exchange_status, skipped_unknown, exchange_error = (
                                exo.run_exchange_delegate_step(
                                    db,
                                    org,
                                    lease,
                                    lease_ttl=lease_ttl(),
                                    run=run,
                                    actor=actor,
                                    allow_delegate_removals=allow_delegate_removals,
                                    confirm_exchange_delegates=confirm_exchange_delegates,
                                    exchange_preview_fingerprint=exchange_preview_fingerprint,
                                )
                            )
                            run.skipped_unknown_delegates = skipped_unknown
                        except leases.LeaseLost:
                            db.rollback()
                            run = db.get(models.DirectorySyncRun, run_id) or run
                            run.exchange_status = "unavailable"
                            exchange_error = "exchange: directory lease lost during delegate step"
                            log.error(
                                "directory sync for %s: Graph saved but Exchange step lost the lease",
                                provider.name,
                            )
                        except Exception as exc:
                            db.rollback()
                            run = db.get(models.DirectorySyncRun, run_id) or run
                            run.exchange_status = "error"
                            exchange_error = f"exchange: unexpected error ({type(exc).__name__})"
                            log.exception(
                                "directory sync for %s: Graph saved but Exchange step failed unexpectedly",
                                provider.name,
                            )
                        if exchange_error:
                            run.error = exchange_error[:500]
                    else:
                        run.exchange_status = "off"
                    db.flush()
                else:
                    run.exchange_status = "off"
            except leases.LeaseLost:
                if graph_committed:
                    db.rollback()
                    run = db.get(models.DirectorySyncRun, run_id) or run
                    run.status = "success"
                    run.exchange_status = "unavailable"
                    log.error(
                        "directory sync for %s: Graph saved but post-commit step lost the lease",
                        provider.name,
                    )
                else:
                    db.rollback()
                    run = db.get(models.DirectorySyncRun, run_id) or run
                    run.status = "failed"
                    run.error = LOST_LOCK_ERROR
                    log.error("directory sync for %s not saved: lost the directory lease", provider.name)
            except DirectoryError as exc:
                if graph_committed:
                    db.rollback()
                    run = db.get(models.DirectorySyncRun, run_id) or run
                    run.status = "success"
                    run.exchange_status = "error"
                    run.error = f"exchange: {exc}"[:500]
                    log.warning("directory sync for %s: Graph saved but Exchange failed: %s", provider.name, run.error)
                else:
                    db.rollback()
                    run = db.get(models.DirectorySyncRun, run_id) or run
                    run.status = "failed"
                    run.error = str(exc)[:500]
                    log.warning("directory sync failed: %s", run.error)
            except Exception as exc:  # never leak internals (could include request data) to the UI
                if graph_committed:
                    db.rollback()
                    run = db.get(models.DirectorySyncRun, run_id) or run
                    run.status = "success"
                    run.exchange_status = "error"
                    run.error = f"exchange: unexpected error ({type(exc).__name__})"
                    log.exception(
                        "directory sync for %s: Graph saved but a later step failed",
                        provider.name,
                    )
                else:
                    db.rollback()
                    run = db.get(models.DirectorySyncRun, run_id) or run
                    run.status = "failed"
                    run.error = f"{provider.name}: unexpected error ({type(exc).__name__})"
                    log.exception("directory sync crashed for %s", provider.name)
            else:
                if graph_committed:
                    run.status = "success"
            run.finished_at = utcnow()
            detail = (
                f"provider={provider.name} status={run.status} created={run.created} "
                f"updated={run.updated} deactivated={run.deactivated} groups={run.groups} "
                f"shared_created={run.shared_created} exchange_status={run.exchange_status} "
                f"skipped_unknown_delegates={run.skipped_unknown_delegates}"
            )
            if trigger != "manual":
                detail += f" trigger={trigger} sync_run={run.id}"
            if not graph_committed or provider.name != "m365" or not get_settings().m365_exchange_delegate_sync:
                db.add(
                    models.AuditEvent(
                        organization_id=org.id, actor=actor, action="directory_sync", detail=detail
                    )
                )
            elif graph_committed:
                db.add(
                    models.AuditEvent(
                        organization_id=org.id,
                        actor=actor,
                        action="directory_sync",
                        detail=detail + " phase=finalize",
                    )
                )
            db.commit()
            db.refresh(run)
            if run.status == "success":
                # Pending drift for IT review (never applied here). Failures are logged, not raised.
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
    allow_shared_creates: int = 0,
    actor: str = "it-admin",
) -> None:
    source = snapshot.provider
    employees = db.query(models.Employee).filter(models.Employee.organization_id == org.id).all()
    by_external = {(e.source, e.external_id): e for e in employees if e.external_id}
    by_email = {e.email.lower(): e for e in employees}

    people = _unique_snapshot_people(snapshot)
    returned_ids = {p.external_id for p in people}
    effective_seen_ids = {
        p.external_id
        for p in people
        if _person_effectively_seen(p, by_external.get((source, p.external_id)))
    }

    active_synced = [e for e in employees if e.source == source and e.external_id and e.active]
    pending = [e for e in active_synced if e.external_id not in effective_seen_ids]
    limit = deactivation_limit(len(active_synced))
    # Shared mailboxes must not keep the effective set "non-empty" when every licensed
    # person would be deactivated (H1 / N2). Raw Graph ids are also not enough.
    seen_licensed = {
        p.external_id
        for p in people
        if p.external_id in effective_seen_ids and p.account_enabled is True
    }
    if pending and (not seen_licensed or len(pending) > limit) and len(pending) > allow_deactivations:
        raise DirectoryError(
            f"{source}: this sync would deactivate {len(pending)} of {len(active_synced)} synced "
            f"people (limit {limit}). Nothing was changed. Check the directory permissions/scope; "
            f"if the removals are expected, re-run with allow_deactivations={len(pending)}."
        )

    new_shared_creates = sum(
        1
        for p in people
        if p.is_shared_mailbox
        and by_external.get((source, p.external_id)) is None
        and p.account_enabled is False
    )
    create_limit = shared_create_limit(len(active_synced))
    if (
        new_shared_creates > create_limit
        and new_shared_creates > allow_shared_creates
    ):
        raise DirectoryError(
            f"{source}: this sync would create {new_shared_creates} new shared mailboxes "
            f"(limit {create_limit}). Nothing was changed. Review rooms and leavers; "
            f"if expected, re-run with allow_shared_creates={new_shared_creates}."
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

    processed_ids: set[str] = set()
    ext_to_employee: dict[str, models.Employee] = {}
    joiners: list[models.Employee] = []  # created by this sync (CSV-adopted rows are not joiners)
    for person in snapshot.people:
        if not person.external_id or person.external_id in processed_ids:
            run.skipped += 1
            continue
        processed_ids.add(person.external_id)
        email = person.email.lower()
        emp = by_external.get((source, person.external_id))
        effectively_seen = person.external_id in effective_seen_ids

        if emp is None:
            candidate = by_email.get(email)
            if candidate is not None and person.is_shared_mailbox and (
                candidate.source in ("csv", "")
                or (candidate.source == source and not candidate.external_id)
            ):
                run.conflicts += 1
                continue
            # Adopt a CSV-imported row with the same email; never steal another sync's row.
            if candidate is not None and (candidate.source in ("csv", "") or (
                candidate.source == source and not candidate.external_id
            )):
                emp = candidate
            elif candidate is not None:
                run.conflicts += 1
                continue

        if emp is None:
            if person.account_enabled is False and not person.is_shared_mailbox:
                run.skipped += 1
                continue
            is_shared = bool(person.is_shared_mailbox)
            emp = models.Employee(
                organization_id=org.id,
                email=email,
                source=source,
                external_id=person.external_id,
                template_id=default_tpl.id if default_tpl else None,
                template_source="default",
                template_assigned_at=utcnow(),
                active=True,
                is_shared_mailbox=is_shared,
                shared_mailbox_flag_source="sync" if is_shared else "sync",
                **{f: getattr(person, f) or "" for f in SYNC_FIELDS},
            )
            db.add(emp)
            joiners.append(emp)
            by_email[email] = emp
            by_external[(source, person.external_id)] = emp
            run.created += 1
            if is_shared:
                run.shared_created += 1
        elif effectively_seen:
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
            if _apply_shared_mailbox_flags(db, org.id, emp, person, actor=actor):
                changed = True
            if changed:
                run.updated += 1
            else:
                run.unchanged += 1
        else:
            run.skipped += 1
            continue
        ext_to_employee[person.external_id] = emp
    run.skipped += snapshot.skipped

    for emp in employees:
        if (
            emp.source == source
            and emp.external_id
            and emp.external_id not in effective_seen_ids
            and emp.active
        ):
            emp.active = False
            run.deactivated += 1

    db.flush()
    _sync_groups(db, org, source, snapshot, ext_to_employee, run)
    db.flush()
    # S1: joiners get their rule-resolved template in this same transaction, after group and
    # OU membership is written. Existing users who moved are left for IT review (drift).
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
