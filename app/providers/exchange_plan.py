"""Plan, preview, and fingerprint Exchange delegate changes."""

from __future__ import annotations

import hashlib
import hmac
import math
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.providers.exchange_meta import (
    EXCHANGE_DELEGATES_PREVIEW_HASH_KEY,
    ExchangeSyncError,
    _delegates_previewed,
    _meta_value,
)


def delegate_remove_limit(mapping_count: int) -> int:
    pct = max(get_settings().directory_sync_max_delegate_remove_pct, 0.0)
    return max(5, math.floor(mapping_count * pct / 100))


def _norm_external_id(ext: str) -> str:
    return (ext or "").strip().lower()


def _preview_fingerprint(
    db: Session,
    org: models.Organization,
    organization: str,
    planned: list[tuple[models.Employee, list[int]]],
    payload: dict,
) -> str:
    employees = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.active.is_(True))
        .all()
    )
    plans = _parse_mailbox_plans(payload.get("mailboxes") or [], employees)
    projected = {plan.employee.id: _projected_shared_flag(plan) for plan in plans}
    parts = [organization.strip().lower()]
    for emp, ids in sorted(planned, key=lambda item: item[0].id):
        current = sorted(
            row.delegate_employee_id
            for row in db.query(models.SharedMailboxDelegate)
            .filter(
                models.SharedMailboxDelegate.organization_id == org.id,
                models.SharedMailboxDelegate.shared_employee_id == emp.id,
            )
            .all()
        )
        parts.append(
            f"{emp.id}:shared={int(projected.get(emp.id, bool(emp.is_shared_mailbox)))}:"
            f"now={','.join(str(i) for i in current)}:"
            f"plan={','.join(str(i) for i in sorted(ids))}"
        )
    return hashlib.sha256("|".join(parts).encode()).hexdigest()

def _shared_sync_mode(emp: models.Employee) -> str:
    mode = (emp.shared_mailbox_sync or "auto").strip().lower()
    return mode if mode in ("auto", "exclude", "force") else "auto"


@dataclass(frozen=True)
class _MailboxPlan:
    employee: models.Employee
    recipient_type: str
    match_kind: str  # m365_ext | email
    delegate_emails: list[str]
    mailbox_external_id: str


def _employee_indexes(employees: list[models.Employee]) -> tuple[dict[str, models.Employee], dict[str, models.Employee]]:
    by_email = {e.email.lower(): e for e in employees}
    by_m365_ext: dict[str, models.Employee] = {}
    for emp in employees:
        if emp.source == "m365" and emp.external_id:
            by_m365_ext[_norm_external_id(emp.external_id)] = emp
    return by_email, by_m365_ext


def _resolve_mailbox_employee(
    mb: dict,
    by_email: dict[str, models.Employee],
    by_m365_ext: dict[str, models.Employee],
) -> tuple[models.Employee | None, str]:
    ext = _norm_external_id(str(mb.get("external_id") or ""))
    smtp = str(mb.get("smtp") or "").strip().lower()
    if ext and ext in by_m365_ext:
        return by_m365_ext[ext], "m365_ext"
    if smtp and smtp in by_email:
        return by_email[smtp], "email"
    return None, "none"


def _parse_mailbox_plans(mailboxes: list, employees: list[models.Employee]) -> list[_MailboxPlan]:
    by_email, by_m365_ext = _employee_indexes(employees)
    plans: list[_MailboxPlan] = []
    for mb in mailboxes:
        if not isinstance(mb, dict):
            raise ExchangeSyncError("unavailable", "invalid mailbox entry in Exchange JSON")
        if "delegates" not in mb:
            raise ExchangeSyncError("unavailable", "mailbox entry missing delegates key")
        delegates_raw = mb["delegates"]
        if not isinstance(delegates_raw, list) or not all(isinstance(d, str) for d in delegates_raw):
            raise ExchangeSyncError("unavailable", "delegates must be a list of strings")
        rtype = str(mb.get("recipient_type") or "")
        if rtype not in ("SharedMailbox", "UserMailbox"):
            continue
        emp, match_kind = _resolve_mailbox_employee(mb, by_email, by_m365_ext)
        if emp is None or match_kind == "none":
            continue
        if rtype == "SharedMailbox" and match_kind != "m365_ext":
            continue
        if rtype == "UserMailbox" and match_kind not in ("m365_ext", "email"):
            continue
        delegate_emails = [str(d).strip().lower() for d in delegates_raw if d]
        plans.append(
            _MailboxPlan(
                emp,
                rtype,
                match_kind,
                delegate_emails,
                _norm_external_id(str(mb.get("external_id") or "")),
            )
        )
    return plans


def _projected_shared_flag(plan: _MailboxPlan) -> bool:
    emp = plan.employee
    mode = _shared_sync_mode(emp)
    flag_src = (emp.shared_mailbox_flag_source or "sync").strip().lower()
    if plan.recipient_type == "SharedMailbox" and mode != "exclude":
        if (
            plan.match_kind == "m365_ext"
            and emp.source == "m365"
            and _norm_external_id(emp.external_id) == plan.mailbox_external_id
        ):
            return True
    if (
        plan.recipient_type == "UserMailbox"
        and plan.match_kind == "m365_ext"
        and mode not in ("force", "exclude")
    ):
        if emp.is_shared_mailbox and flag_src in ("sync", "exchange"):
            return False
    return bool(emp.is_shared_mailbox)


def _delegate_ids_for_plan(
    plan: _MailboxPlan,
    by_email: dict[str, models.Employee],
    skipped: int,
    projected_shared: dict[int, bool] | None = None,
) -> tuple[list[int], int]:
    smtp = plan.employee.email.lower()
    delegate_ids: list[int] = []
    projected_shared = projected_shared or {}
    for d_email in plan.delegate_emails:
        if d_email == smtp:
            continue
        delegate = by_email.get(d_email)
        if delegate is None:
            skipped += 1
            continue
        is_shared = projected_shared.get(delegate.id, bool(delegate.is_shared_mailbox))
        if is_shared:
            skipped += 1
            continue
        delegate_ids.append(delegate.id)
    return delegate_ids, skipped


def _count_delegate_removals(
    db: Session, org: models.Organization, planned: list[tuple[models.Employee, list[int]]]
) -> int:
    total = 0
    for emp, new_ids in planned:
        current = sorted(
            row.delegate_employee_id
            for row in db.query(models.SharedMailboxDelegate)
            .filter(
                models.SharedMailboxDelegate.organization_id == org.id,
                models.SharedMailboxDelegate.shared_employee_id == emp.id,
            )
            .all()
        )
        new_sorted = sorted(new_ids)
        total += len(set(current) - set(new_sorted))
    return total


def plan_exchange_delegate_apply(
    db: Session,
    org: models.Organization,
    payload: dict,
) -> tuple[list[tuple[models.Employee, list[int]]], dict[str, int], int]:
    """Return (delegate writes, preview stats, skipped unknown trustees from script)."""
    mailboxes = payload.get("mailboxes") or []
    employees = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.active.is_(True))
        .all()
    )
    by_email, _by_m365 = _employee_indexes(employees)
    plans = _parse_mailbox_plans(mailboxes, employees)
    skipped = int(payload.get("skipped_unknown_delegates") or 0)
    projected_shared = {plan.employee.id: _projected_shared_flag(plan) for plan in plans}
    planned: list[tuple[models.Employee, list[int]]] = []
    preview = {"mailboxes": 0, "delegate_adds": 0, "delegate_removes": 0}
    for plan in plans:
        preview["mailboxes"] += 1
        delegate_ids, skipped = _delegate_ids_for_plan(
            plan, by_email, skipped, projected_shared
        )
        current = sorted(
            row.delegate_employee_id
            for row in db.query(models.SharedMailboxDelegate)
            .filter(
                models.SharedMailboxDelegate.organization_id == org.id,
                models.SharedMailboxDelegate.shared_employee_id == plan.employee.id,
            )
            .all()
        )
        preview["delegate_adds"] += len(set(delegate_ids) - set(current))
        preview["delegate_removes"] += len(set(current) - set(delegate_ids))
        planned.append((plan.employee, delegate_ids))
    return planned, preview, skipped


def _permission_label(raw: str | None) -> str:
    text = (raw or "").strip().lower().replace("_", " ").replace("-", " ")
    if "behalf" in text:
        return "Send on Behalf"
    return "Send As"


def _delegate_permission_map(payload: dict) -> dict[tuple[str, str], str]:
    """Optional mailbox.permissions [{email, permission}] → (mailbox, delegate) → one UI label.

    The worker may emit both Send As and Send on Behalf rows for the same delegate.
    Preview add/remove rows still show one pill; prefer Send As when both rights exist.
    Flat string delegates stay valid; missing labels default to Send As in the preview UI.
    """
    out: dict[tuple[str, str], str] = {}
    for mb in payload.get("mailboxes") or []:
        if not isinstance(mb, dict):
            continue
        mailbox = str(mb.get("smtp") or "").strip().lower()
        if not mailbox:
            continue
        perms = mb.get("permissions")
        if not isinstance(perms, list):
            continue
        for row in perms:
            if not isinstance(row, dict):
                continue
            email = str(row.get("email") or "").strip().lower()
            if not email:
                continue
            label = _permission_label(str(row.get("permission") or row.get("kind") or ""))
            key = (mailbox, email)
            # Preview UI is one pill per mapping; prefer Send As when both rights exist.
            if key in out and out[key] == "Send As":
                continue
            out[key] = label
    return out


def preview_exchange_delegate_changes(
    db: Session,
    org: models.Organization,
    payload: dict,
) -> dict:
    """Mailbox/delegate emails for a Review dialog. Read-only; does not mutate AppMeta."""
    employees = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.active.is_(True))
        .all()
    )
    by_id = {emp.id: emp for emp in employees}
    planned, preview, skipped = plan_exchange_delegate_apply(db, org, payload)
    organization = (get_settings().m365_exchange_organization or "").strip().lower()
    fingerprint = _preview_fingerprint(db, org, organization, planned, payload)
    perm_map = _delegate_permission_map(payload)
    adds: list[dict[str, str]] = []
    removes: list[dict[str, str]] = []
    for emp, delegate_ids in planned:
        current = {
            row.delegate_employee_id
            for row in db.query(models.SharedMailboxDelegate)
            .filter(
                models.SharedMailboxDelegate.organization_id == org.id,
                models.SharedMailboxDelegate.shared_employee_id == emp.id,
            )
            .all()
        }
        planned_set = set(delegate_ids)
        mailbox = emp.email.strip().lower()
        for did in sorted(planned_set - current):
            delegate = by_id.get(did)
            if delegate is None:
                continue
            d_email = delegate.email.strip().lower()
            adds.append(
                {
                    "mailbox_email": emp.email,
                    "delegate_email": delegate.email,
                    "permission": perm_map.get((mailbox, d_email), "Send As"),
                }
            )
        for did in sorted(current - planned_set):
            delegate = by_id.get(did)
            if delegate is None:
                continue
            d_email = delegate.email.strip().lower()
            removes.append(
                {
                    "mailbox_email": emp.email,
                    "delegate_email": delegate.email,
                    "permission": perm_map.get((mailbox, d_email), "Send As"),
                }
            )
    preview_matches = (
        _delegates_previewed(db)
        and _meta_value(db, EXCHANGE_DELEGATES_PREVIEW_HASH_KEY) == fingerprint
    )
    return {
        "ok": True,
        "state": "preview",
        "preview": preview,
        "adds": adds,
        "removes": removes,
        "skipped_unknown_delegates": skipped,
        "fingerprint_matches_stored_preview": preview_matches,
        "confirm_available": preview_matches,
        "preview_fingerprint": fingerprint,
    }


PREVIEW_DETAIL_CAP = 500


def format_exchange_preview_detail(preview: dict, adds: list, removes: list) -> str:
    """Counts plus mailbox/delegate emails for audit and run.error. Truncate at the cap."""
    detail = (
        f"mailboxes={preview['mailboxes']} delegate_adds={preview['delegate_adds']} "
        f"delegate_removes={preview['delegate_removes']}"
    )
    rows: list[str] = []
    for row in adds:
        mailbox = str(row.get("mailbox_email") or "").strip()
        delegate = str(row.get("delegate_email") or "").strip()
        if mailbox and delegate:
            rows.append(f"add {mailbox} <- {delegate}")
    for row in removes:
        mailbox = str(row.get("mailbox_email") or "").strip()
        delegate = str(row.get("delegate_email") or "").strip()
        if mailbox and delegate:
            rows.append(f"remove {mailbox} <- {delegate}")
    for index, piece in enumerate(rows):
        remaining_after = len(rows) - index - 1
        candidate = f"{detail}; {piece}"
        suffix = f" (+{remaining_after} more)" if remaining_after else ""
        if len(candidate) + len(suffix) > PREVIEW_DETAIL_CAP:
            leftover = len(rows) - index
            truncated = f"{detail} (+{leftover} more)"
            return truncated[:PREVIEW_DETAIL_CAP]
        detail = candidate
    return detail[:PREVIEW_DETAIL_CAP]


def live_delegate_preview_fingerprint(
    db: Session,
    org: models.Organization,
    payload: dict,
) -> str:
    """Fingerprint of the live Exchange plan (same inputs as Review delegates)."""
    planned, _preview, _skipped = plan_exchange_delegate_apply(db, org, payload)
    organization = (get_settings().m365_exchange_organization or "").strip().lower()
    return _preview_fingerprint(db, org, organization, planned, payload).strip().lower()
