"""Gmail signature push service (slice 2b): preview -> confirm -> push.

1. ``preview`` renders + sanitizes each targeted user's signature, reads the current one
   with sendAs.get, and records a plan (hashes and decisions only; no HTML is stored).
   The diff is returned to the admin once and never logged.
2. ``push`` requires the run id and ``confirm`` equal to the number of planned updates.
   Each planned user is re-rendered; if it no longer matches the preview it is skipped.
   The current signature is read again and unchanged mailboxes are skipped (idempotent).
3. Bounded concurrency, retry/backoff on 429/5xx (shared helpers), and the run stops once
   failures reach the threshold or a fatal error (DWD not authorized, deadline) occurs.

Only active users whose row is owned by the Google Workspace sync are eligible.
"""

from __future__ import annotations

import logging
import math
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import leases, models
from app.config import get_settings
from app.models import utcnow
from app.providers.deploy_gmail import GmailDeployProvider, GmailPushError
from app.signature_html import content_hash, normalize_for_compare, sanitize_signature, signature_diff

log = logging.getLogger("signops.gmail_push")

SOURCE = "google"
MIN_FAILURE_THRESHOLD = 3
_push_lock = threading.Lock()
PUSH_LEASE = "gmail_push"


class PushInProgress(Exception):
    pass


class PushRequestError(Exception):
    """Bad request (unknown target, wrong confirmation, expired preview). Safe to show."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def get_gmail_provider() -> GmailDeployProvider:
    return GmailDeployProvider()


def concurrency() -> int:
    return min(max(int(get_settings().gmail_push_concurrency), 1), 10)


def failure_threshold(planned: int) -> int:
    pct = max(get_settings().gmail_push_max_failure_pct, 0.0)
    return max(MIN_FAILURE_THRESHOLD, math.ceil(planned * pct / 100))


# ---- targeting ----------------------------------------------------------


def _eligible(db: Session, org: models.Organization):
    return db.query(models.Employee).filter(
        models.Employee.organization_id == org.id,
        models.Employee.source == SOURCE,
        models.Employee.active.is_(True),
        models.Employee.external_id != "",
    )


def resolve_targets(
    db: Session,
    org: models.Organization,
    target: str,
    *,
    group_id: int | None = None,
    employee_id: int | None = None,
) -> tuple[list[models.Employee], str]:
    if target == "all":
        rows = _eligible(db, org).order_by(models.Employee.email).all()
        return rows, ""
    if target == "group":
        if not group_id:
            raise PushRequestError("group_id is required for target=group")
        group = db.get(models.DirectoryGroup, group_id)
        if not group or group.organization_id != org.id:
            raise PushRequestError("Group not found", 404)
        if group.source != SOURCE:
            raise PushRequestError("Only Google Workspace groups and OUs can be targeted for Gmail push")
        member_ids = [m.employee_id for m in group.members]
        rows = (
            _eligible(db, org)
            .filter(models.Employee.id.in_(member_ids or [-1]))
            .order_by(models.Employee.email)
            .all()
        )
        return rows, str(group.id)
    if target == "user":
        if not employee_id:
            raise PushRequestError("employee_id is required for target=user")
        emp = db.get(models.Employee, employee_id)
        if not emp or emp.organization_id != org.id:
            raise PushRequestError("Employee not found", 404)
        if emp.source != SOURCE or not emp.active or not emp.external_id:
            raise PushRequestError(
                "Only active users synced from Google Workspace can receive a Gmail push"
            )
        return [emp], str(emp.id)
    raise PushRequestError("target must be one of: all, group, user")


def desired_signature(db: Session, org: models.Organization, emp: models.Employee):
    """Render the employee's assigned template (classic / visual / raw_html) for Gmail push.

    Sanitizes once here so errors/warnings (http images, oversized HTML, …) still block the
    push. ``render_employee`` also sanitizes but discards those signals for API/preview use.
    """
    from app.render import render_signature
    from app.services import (
        _render_visual_or_raw,
        build_render_context,
        resolve_employee_template,
    )

    settings = get_settings()
    ctx = build_render_context(db, org, emp, include_legal=True)
    template = resolve_employee_template(db, org, emp)
    mode = (getattr(template, "editor_mode", None) or "classic").strip().lower()
    if mode == "classic":
        raw_html = render_signature(ctx)
    else:
        raw_html, _missing = _render_visual_or_raw(
            db, org, template, ctx, kind="full", audience="external",
        )
    return sanitize_signature(
        raw_html,
        settings.gmail_signature_max_chars,
        block_http_links=settings.gmail_block_http_links,
    )


def _state(db: Session, org_id: int, email: str) -> models.SignaturePushState | None:
    return (
        db.query(models.SignaturePushState)
        .filter(
            models.SignaturePushState.organization_id == org_id,
            models.SignaturePushState.provider == "gmail",
            models.SignaturePushState.send_as_email == email,
        )
        .first()
    )


def is_unchanged(current: str, desired_html: str, desired_hash: str, state) -> bool:
    if normalize_for_compare(current) == normalize_for_compare(desired_html):
        return True
    # Gmail sanitizes on save, so what it stores can differ from what we sent. If the
    # mailbox still holds exactly what Gmail saved from our last push of this same
    # signature, nothing changed.
    return bool(
        state and state.desired_hash == desired_hash and state.stored_hash == content_hash(current)
    )


# ---- preview -------------------------------------------------------------


# Preview warning: the org's registered-URL logo is not an https link of an image type
# (services.url_logo_ok), so signatures are pushed without it.
LOGO_LEFT_OUT = "logo_left_out"


@dataclass
class _Plan:
    emp_id: int
    email: str
    desired_html: str = ""
    desired_hash: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    state_desired: str = ""
    state_stored: str = ""


def preview(
    db: Session,
    org: models.Organization,
    provider: GmailDeployProvider,
    target: str,
    *,
    group_id: int | None = None,
    employee_id: int | None = None,
) -> tuple[models.SignaturePushRun, list[dict]]:
    settings = get_settings()
    employees, ref = resolve_targets(db, org, target, group_id=group_id, employee_id=employee_id)
    if not employees:
        raise PushRequestError("No active Google Workspace users in this target")

    from app.services import url_logo_left_out

    logo_left_out = url_logo_left_out(db, org)
    plans: list[_Plan] = []
    for emp in employees:
        plan = _Plan(emp.id, emp.email.lower())
        try:
            clean = desired_signature(db, org, emp)
        except ValueError:
            plan.errors = ["render_failed"]
        else:
            plan.desired_html, plan.desired_hash = clean.html, content_hash(clean.html)
            plan.errors, plan.warnings = clean.errors, clean.warnings
            if logo_left_out:
                plan.warnings = sorted({*plan.warnings, LOGO_LEFT_OUT})
        st = _state(db, org.id, plan.email)
        if st:
            plan.state_desired, plan.state_stored = st.desired_hash, st.stored_hash
        plans.append(plan)

    provider.begin(settings.gmail_push_timeout_seconds)

    def read(plan: _Plan) -> tuple[_Plan, dict]:
        if plan.errors:
            return plan, {"action": "blocked", "error_code": ",".join(plan.errors)}
        try:
            current = provider.get_primary_send_as(plan.email).get("signature", "") or ""
        except GmailPushError as exc:
            if exc.fatal:
                raise
            return plan, {"action": "error", "error_code": exc.code, "message": str(exc)}
        state = _StateView(plan.state_desired, plan.state_stored)
        if is_unchanged(current, plan.desired_html, plan.desired_hash, state):
            return plan, {"action": "unchanged"}
        return plan, {"action": "update", "diff": signature_diff(current, plan.desired_html)}

    outcomes: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=concurrency()) as pool:
        futures = [pool.submit(read, p) for p in plans]
        try:
            for fut in as_completed(futures):
                plan, info = fut.result()
                outcomes[plan.emp_id] = info
        except GmailPushError as exc:
            for f in futures:
                f.cancel()
            _audit(db, org.id, "gmail_push_preview", f"target={target}:{ref} status=failed code={exc.code}")
            db.commit()
            raise

    run = models.SignaturePushRun(
        organization_id=org.id,
        provider="gmail",
        target_kind=target,
        target_ref=ref,
        status="previewed",
        targeted=len(plans),
        expires_at=utcnow() + timedelta(minutes=max(settings.gmail_push_preview_ttl_minutes, 1)),
    )
    db.add(run)
    db.flush()
    items: list[dict] = []
    for plan in plans:
        info = outcomes[plan.emp_id]
        action = info["action"]
        if action == "update":
            run.planned_updates += 1
        elif action == "unchanged":
            run.unchanged += 1
        elif action == "blocked":
            run.blocked += 1
        else:
            run.read_errors += 1
        db.add(
            models.SignaturePushResult(
                run_id=run.id,
                employee_id=plan.emp_id,
                email=plan.email,
                action=action,
                desired_hash=plan.desired_hash,
                outcome="planned" if action == "update" else "",
                error_code=info.get("error_code", "")[:120],
                warnings=",".join(plan.warnings)[:500],
            )
        )
        items.append(
            {
                "employee_id": plan.emp_id,
                "email": plan.email,
                "action": action,
                "error_code": info.get("error_code", ""),
                "message": info.get("message", ""),
                "warnings": plan.warnings,
                "diff": info.get("diff", []),
            }
        )
    _audit(
        db,
        org.id,
        "gmail_push_preview",
        f"run={run.id} target={target}:{ref} targeted={run.targeted} planned={run.planned_updates} "
        f"unchanged={run.unchanged} blocked={run.blocked} read_errors={run.read_errors}",
    )
    db.commit()
    db.refresh(run)
    return run, items


@dataclass
class _StateView:
    desired_hash: str
    stored_hash: str

    def __bool__(self) -> bool:
        return bool(self.desired_hash)


# ---- push ----------------------------------------------------------------


def push(
    db: Session,
    org: models.Organization,
    provider: GmailDeployProvider,
    run_id: int,
    *,
    confirm: int,
) -> models.SignaturePushRun:
    run = db.get(models.SignaturePushRun, run_id)
    if not run or run.organization_id != org.id or run.provider != "gmail":
        raise PushRequestError("Push run not found", 404)
    # planned_updates never changes after the preview, so checking it first is safe.
    if confirm != run.planned_updates:
        raise PushRequestError(
            f"Confirmation mismatch: confirm must equal the {run.planned_updates} planned updates shown in the preview"
        )
    if run.planned_updates == 0:
        raise PushRequestError("Nothing to push: every targeted signature is unchanged or blocked")
    if not _push_lock.acquire(blocking=False):
        raise PushInProgress("A Gmail push is already running")
    try:
        # Cross-process: one push at a time across workers too (each preview's claim is
        # already atomic; this also stops two different previews pushing at once).
        engine = db.get_bind()
        try:
            lease = leases.acquire(engine, PUSH_LEASE, ttl=_lease_ttl())
        except leases.LeaseBusy as exc:
            raise PushInProgress("A Gmail push is already running in another worker") from exc
        with leases.keep(engine, lease, ttl=_lease_ttl()):
            _claim(db, run_id)
            db.refresh(run)
            return _execute(db, org, provider, run, lease)
    finally:
        _push_lock.release()


LEASE_LOST_CODE = "lease_lost"
LEASE_LOST_ERROR = ("Stopped: lost the Gmail push lock (it expired or another worker took it over); "
                    "remaining mailboxes were not attempted.")


def _lease_ttl() -> float:
    return float(min(max(get_settings().lock_lease_ttl_seconds, 30), 3600))


def _claim(db: Session, run_id: int) -> None:
    """Atomically move previewed -> running. Exactly one caller can win, across sessions
    and processes sharing the database; everyone else gets 409."""
    now = utcnow()
    result = db.execute(
        update(models.SignaturePushRun)
        .where(
            models.SignaturePushRun.id == run_id,
            models.SignaturePushRun.status == "previewed",
            models.SignaturePushRun.expires_at > now,
        )
        .values(status="running", started_at=now)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    if result.rowcount == 1:
        return
    current = db.get(models.SignaturePushRun, run_id)
    db.refresh(current)
    if current.status == "previewed":  # still unclaimed, so it must have expired
        current.status = "expired"
        db.commit()
        raise PushRequestError("This preview has expired; run a new preview", 409)
    raise PushRequestError(
        f"This preview was already used (status: {current.status}); run a new preview", 409
    )


def _execute(db, org, provider, run, lease: leases.Lease | None = None) -> models.SignaturePushRun:
    """Run a claimed push. Always leaves the run completed, stopped or failed (never 'running')."""
    run_id = run.id
    try:
        _execute_inner(db, org, provider, run, lease)
    except Exception as exc:
        # Never log the exception text: it could carry request or signature data.
        log.error("gmail push run %s crashed (%s)", run_id, type(exc).__name__)
        _fail_run(db, org.id, run_id, f"gmail: push stopped by an unexpected error ({type(exc).__name__})")
    run = db.get(models.SignaturePushRun, run_id)
    db.refresh(run)
    return run


def _execute_inner(db, org, provider, run, lease: leases.Lease | None = None) -> None:
    settings = get_settings()

    engine = db.get_bind()

    def lease_lost() -> bool:
        return lease is not None and lease.lost.is_set()

    def still_held() -> bool:
        """Synchronous check right before a write. The heartbeat only notices a takeover at its
        next renewal (TTL/3), so a worker resumed after a pause could otherwise write once more
        on a lease someone else now holds. Reads on a pooled connection, never the caller's session.

        If the database stays locked past the busy timeout, ownership can't be confirmed: fail
        closed (no write; the mailbox is not_attempted and the run stops as lease_lost) rather than
        record it as an unexpected error. Only SQLite busy/locked errors get that treatment; any
        other OperationalError is re-raised and stops the run as unexpected_error. Gmail is not
        written in either case."""
        if lease is None:
            return True
        try:
            return leases.is_held(engine, lease)
        except OperationalError as exc:
            if not leases.is_db_busy(exc):
                raise  # a real database fault, not a lock: the task records unexpected_error, no write
            log.warning("gmail push: database busy while checking the push lease; stopping without writing")
            return False

    rows = (
        db.query(models.SignaturePushResult)
        .filter(models.SignaturePushResult.run_id == run.id, models.SignaturePushResult.action == "update")
        .order_by(models.SignaturePushResult.id)
        .all()
    )
    work: list[tuple[models.SignaturePushResult, str, _StateView]] = []
    for row in rows:
        emp = db.get(models.Employee, row.employee_id)
        if not emp or not emp.active or emp.source != SOURCE or emp.email.lower() != row.email:
            _finish(row, "skipped", "no_longer_eligible")
            continue
        try:
            clean = desired_signature(db, org, emp)
        except ValueError:
            _finish(row, "skipped", "render_failed")
            continue
        if not clean.ok or content_hash(clean.html) != row.desired_hash:
            _finish(row, "skipped", "changed_since_preview")
            continue
        st = _state(db, org.id, row.email)
        view = _StateView(st.desired_hash, st.stored_hash) if st else _StateView("", "")
        work.append((row, clean.html, view))
    db.commit()

    threshold = failure_threshold(run.planned_updates)
    stop = threading.Event()
    provider.begin(settings.gmail_push_timeout_seconds)

    def task(email: str, html: str, desired_hash: str, view: _StateView) -> dict:
        """Runs in a worker thread. Never raises: every outcome comes back as a dict."""
        if stop.is_set():
            return {"outcome": "not_attempted"}
        try:
            current = provider.get_primary_send_as(email)
            cur_sig = current.get("signature", "") or ""
            if is_unchanged(cur_sig, html, desired_hash, view):
                return {"outcome": "unchanged", "stored_hash": content_hash(cur_sig)}
            if stop.is_set():
                return {"outcome": "not_attempted"}
            if lease_lost() or not still_held():
                # Tag it, so the result loop stops the run as lease_lost even when this was the
                # last mailbox (the loop may exit before its next top-of-loop lease check).
                return {"outcome": "not_attempted", "code": LEASE_LOST_CODE}
            stored = provider.update_signature(email, html)
            return {"outcome": "updated", "stored_hash": content_hash(stored)}
        except GmailPushError as exc:
            return {"outcome": "failed", "code": exc.code, "fatal": exc.fatal, "message": str(exc)}
        except Exception as exc:  # unknown state: stop the run rather than guess
            log.error("gmail push: unexpected error for one mailbox (%s)", type(exc).__name__)
            return {
                "outcome": "failed",
                "code": "unexpected_error",
                "fatal": True,
                "message": f"gmail: unexpected error ({type(exc).__name__}); run stopped",
            }

    failures = 0
    fatal: dict | None = None
    lost = False
    pending = list(work)
    in_flight: dict = {}
    with ThreadPoolExecutor(max_workers=concurrency()) as pool:
        try:
            # Keep at most `concurrency` mailboxes in flight and submit the next one only
            # after a result arrives, so a stop takes effect immediately.
            while pending or in_flight:
                # Between per-mailbox writes: if this worker lost the push lease (it expired or
                # another worker took it over), stop cleanly. In-flight mailboxes finish and are
                # recorded; nothing new starts.
                if lease_lost() and not lost:
                    lost = True
                    stop.set()
                while pending and len(in_flight) < concurrency() and not stop.is_set():
                    row, html, view = pending.pop(0)
                    fut = pool.submit(task, row.email, html, row.desired_hash, view)
                    in_flight[fut] = (row, row.email)
                if not in_flight:
                    break
                done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
                for fut in done:
                    row, _email = in_flight.pop(fut)
                    res = fut.result()
                    _apply_result(db, org.id, run.id, row, res)
                    if res.get("code") == LEASE_LOST_CODE and not lost:
                        lost = True
                        stop.set()
                    if res["outcome"] == "failed":
                        failures += 1
                        if res.get("fatal") and fatal is None:
                            fatal = res
                        if res.get("fatal") or failures >= threshold:
                            stop.set()
        except BaseException:
            stop.set()
            _drain_audit(db, org.id, run.id, in_flight)
            raise

    for row, _, _ in pending:
        _finish(row, "not_attempted")
    if lost:
        log.error("gmail push run %s stopped: lost the push lease", run.id)
        _audit(db, org.id, "gmail_push_lease_lost", f"run={run.id} lease_generation={lease.generation}")
    # A fatal error wins over a lost lease: the API maps dwd_not_authorized to a 403 with setup
    # guidance (main.py), and the lost lease is still audited above.
    if fatal:
        run.status, run.error_code, run.error = "stopped", fatal["code"], fatal["message"][:500]
    elif lost:
        run.status, run.error_code = "stopped", LEASE_LOST_CODE
        run.error = LEASE_LOST_ERROR
    elif stop.is_set():
        run.status, run.error_code = "stopped", "failure_threshold"
        run.error = f"Stopped after {failures} failures (threshold {threshold}); remaining mailboxes were not attempted."
    else:
        run.status = "completed"
    _summarize(db, run)
    _audit_run(db, org.id, run)
    db.commit()
    log.info("gmail push run %s %s: %s updated, %s failed", run.id, run.status, run.updated, run.failed)


def _apply_result(db, org_id: int, run_id: int, row, res: dict) -> None:
    """Record one mailbox outcome and commit it immediately, audit first, so a later crash
    can never leave a mailbox write unrecorded."""
    outcome = res["outcome"]
    _finish(row, outcome, res.get("code", ""))
    if outcome in ("updated", "failed"):
        _audit(db, org_id, "gmail_signature_push", _audit_detail(run_id, row.email, res))
    db.commit()
    if outcome in ("updated", "unchanged"):
        _record_state(db, org_id, row, res["stored_hash"])
        db.commit()


def _audit_detail(run_id: int, email: str, res: dict) -> str:
    detail = f"run={run_id} email={email} result={res['outcome']}"
    return detail + (f" code={res['code']}" if res["outcome"] == "failed" else "")


def _drain_audit(db, org_id: int, run_id: int, in_flight: dict) -> None:
    """After a crash in the main loop: wait for in-flight mailboxes, record their real
    outcome on the result row (so _fail_run does not mark them not_attempted) and audit
    any write or failure."""
    try:
        db.rollback()
    except Exception:
        pass
    for fut, (row, email) in list(in_flight.items()):
        try:
            res = fut.result()
            _finish(row, res["outcome"], res.get("code", ""))
            if res["outcome"] in ("updated", "failed"):
                _audit(db, org_id, "gmail_signature_push", _audit_detail(run_id, email, res))
            db.commit()
        except Exception:
            db.rollback()


def _fail_run(db, org_id: int, run_id: int, message: str) -> None:
    try:
        db.rollback()
        run = db.get(models.SignaturePushRun, run_id)
        db.refresh(run)
        for row in db.query(models.SignaturePushResult).filter(
            models.SignaturePushResult.run_id == run_id, models.SignaturePushResult.outcome == "planned"
        ):
            _finish(row, "not_attempted")
        run.status, run.error_code, run.error = "failed", "unexpected_error", message[:500]
        _summarize(db, run)
        _audit_run(db, org_id, run)
        db.commit()
    except Exception as exc:
        db.rollback()
        log.error("gmail push run %s: could not record failure (%s)", run_id, type(exc).__name__)


def _summarize(db, run) -> None:
    db.flush()
    counts = {"updated": 0, "unchanged": 0, "failed": 0, "skipped": 0, "not_attempted": 0}
    for (outcome,) in db.query(models.SignaturePushResult.outcome).filter(
        models.SignaturePushResult.run_id == run.id, models.SignaturePushResult.action == "update"
    ):
        if outcome in counts:
            counts[outcome] += 1
    run.updated, run.failed = counts["updated"], counts["failed"]
    run.skipped, run.not_attempted = counts["skipped"], counts["not_attempted"]
    preview_unchanged = (
        db.query(models.SignaturePushResult)
        .filter(models.SignaturePushResult.run_id == run.id, models.SignaturePushResult.action == "unchanged")
        .count()
    )
    run.unchanged = preview_unchanged + counts["unchanged"]
    run.finished_at = utcnow()


def _audit_run(db, org_id: int, run) -> None:
    _audit(
        db,
        org_id,
        "gmail_push",
        f"run={run.id} status={run.status} updated={run.updated} unchanged={run.unchanged} "
        f"failed={run.failed} skipped={run.skipped} not_attempted={run.not_attempted}"
        + (f" code={run.error_code}" if run.error_code else ""),
    )


def _finish(row: models.SignaturePushResult, outcome: str, code: str = "") -> None:
    row.outcome = outcome
    row.error_code = code[:120]
    row.finished_at = utcnow()


def _record_state(db: Session, org_id: int, row: models.SignaturePushResult, stored_hash: str) -> None:
    st = _state(db, org_id, row.email)
    if st is None:
        st = models.SignaturePushState(
            organization_id=org_id, provider="gmail", employee_id=row.employee_id, send_as_email=row.email
        )
        db.add(st)
    st.employee_id = row.employee_id
    st.desired_hash = row.desired_hash
    st.stored_hash = stored_hash
    st.pushed_at = utcnow()


def _audit(db: Session, org_id: int, action: str, detail: str) -> None:
    db.add(models.AuditEvent(organization_id=org_id, actor="it-admin", action=action, detail=detail))
