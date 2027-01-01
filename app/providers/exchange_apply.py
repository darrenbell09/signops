"""Apply a successful Exchange delegate snapshot to SignOps."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app import models, services
from app.providers.exchange_meta import ExchangeSyncError
from app.providers.exchange_plan import (
    _delegate_ids_for_plan,
    _employee_indexes,
    _norm_external_id,
    _parse_mailbox_plans,
    _shared_sync_mode,
)

log = logging.getLogger("signops.exchange")


def apply_delegate_snapshot(
    db: Session,
    org: models.Organization,
    payload: dict,
    *,
    skipped_unknown_external: int = 0,
    actor: str = "it-admin",
) -> int:
    """Apply a successful Exchange JSON snapshot to SignOps. Returns skipped-unknown-delegate count."""
    if payload.get("ok") is not True:
        raise ExchangeSyncError("unavailable", "refusing partial or failed Exchange snapshot")
    errors_field = payload.get("errors")
    if not isinstance(errors_field, list) or errors_field:
        raise ExchangeSyncError("unavailable", "refusing partial or failed Exchange snapshot")
    mailboxes = payload.get("mailboxes") or []
    if not isinstance(mailboxes, list):
        raise ExchangeSyncError("unavailable", "invalid mailboxes in Exchange JSON")

    employees = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.active.is_(True))
        .all()
    )
    by_email, _by_m365_ext = _employee_indexes(employees)
    plans = _parse_mailbox_plans(mailboxes, employees)
    skipped = int(payload.get("skipped_unknown_delegates") or 0) + skipped_unknown_external

    try:
        with db.begin_nested():
            for plan in plans:
                emp = plan.employee
                mode = _shared_sync_mode(emp)
                flag_src = (emp.shared_mailbox_flag_source or "sync").strip().lower()
                if plan.recipient_type == "SharedMailbox" and mode != "exclude":
                    if (
                        plan.match_kind == "m365_ext"
                        and emp.source == "m365"
                        and _norm_external_id(emp.external_id) == plan.mailbox_external_id
                        and not emp.is_shared_mailbox
                    ):
                        emp.is_shared_mailbox = True
                        emp.shared_mailbox_flag_source = "exchange"
                        services.audit(
                            db,
                            org.id,
                            "shared_mailbox_flag_changed",
                            f"email={emp.email} is_shared_mailbox=False->True source=exchange "
                            f"flag_source=exchange external_id={plan.mailbox_external_id}",
                            actor=actor,
                        )
                elif (
                    plan.recipient_type == "UserMailbox"
                    and plan.match_kind == "m365_ext"
                    and mode not in ("force", "exclude")
                ):
                    if emp.is_shared_mailbox and flag_src in ("sync", "exchange"):
                        emp.is_shared_mailbox = False
                        emp.shared_mailbox_flag_source = "sync"
                        services.audit(
                            db,
                            org.id,
                            "shared_mailbox_flag_changed",
                            f"email={emp.email} is_shared_mailbox=True->False source=exchange "
                            f"UserMailbox flag_source={flag_src}_clear",
                            actor=actor,
                        )
            projected_shared = {plan.employee.id: bool(plan.employee.is_shared_mailbox) for plan in plans}
            planned: list[tuple[models.Employee, list[int]]] = []
            for plan in plans:
                delegate_ids, skipped = _delegate_ids_for_plan(
                    plan, by_email, skipped, projected_shared
                )
                planned.append((plan.employee, delegate_ids))
            for emp, delegate_ids in planned:
                try:
                    services.replace_shared_mailbox_delegates(
                        db, org, emp, delegate_ids, actor=actor
                    )
                except ValueError as exc:
                    log.warning("exchange delegate replace failed for %s: %s", emp.email, exc)
                    raise ExchangeSyncError(
                        "unavailable", f"delegate replace failed for {emp.email}"
                    ) from exc
    except ExchangeSyncError:
        raise
    except Exception as exc:
        log.warning("exchange delegate apply rolled back: %s", type(exc).__name__)
        raise ExchangeSyncError("unavailable", "delegate apply failed; no delegates changed") from exc
    return skipped
