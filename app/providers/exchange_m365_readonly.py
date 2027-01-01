"""Opt-in Exchange Online read-only delegate sync for Microsoft 365 (part B).

Shells out to scripts/exchange-readonly-delegates.ps1 with argv only. Never mutates Exchange.
Helpers live in exchange_meta, exchange_fetch, exchange_plan, and exchange_apply.
"""

from __future__ import annotations

import hmac
import logging
import subprocess

from sqlalchemy.orm import Session

from app import leases, models, services
from app.config import get_settings
from app.providers.exchange_apply import apply_delegate_snapshot
from app.providers.exchange_fetch import (
    CERT_PASSWORD_ENV,
    EXCHANGE_SUBPROCESS_TIMEOUT,
    GUID_RE,
    MAX_JSON_BYTES,
    ONMICROSOFT_RE,
    SCRIPT_PATH,
    ExchangeStatus,
    _auth_method,
    _classify_failure,
    _format_exchange_script_error,
    _minimal_subprocess_env,
    _organization_valid,
    _parse_delegate_json,
    _resolve_cert_path,
    configuration_issues,
    fetch_delegates,
    scrub_exchange_stderr,
    status,
)
from app.providers.exchange_meta import (
    EXCHANGE_DELEGATES_CONFIRMED_KEY,
    EXCHANGE_DELEGATES_PREVIEW_HASH_KEY,
    EXCHANGE_DELEGATES_PREVIEWED_KEY,
    ExchangeSyncError,
    _delegates_confirmed,
    _delegates_previewed,
    _meta_flag,
    _meta_value,
    _set_delegates_confirmed,
    _set_delegates_previewed,
    _set_meta_flag,
    _set_meta_value,
    reviewed_fingerprint_matches_live,
    reviewed_fingerprint_matches_stored,
    store_delegate_preview,
    stored_preview_fingerprint,
)
from app.providers.exchange_plan import (
    PREVIEW_DETAIL_CAP,
    _MailboxPlan,
    _count_delegate_removals,
    _delegate_ids_for_plan,
    _delegate_permission_map,
    _employee_indexes,
    _norm_external_id,
    _parse_mailbox_plans,
    _permission_label,
    _preview_fingerprint,
    _projected_shared_flag,
    _resolve_mailbox_employee,
    _shared_sync_mode,
    delegate_remove_limit,
    format_exchange_preview_detail,
    live_delegate_preview_fingerprint,
    plan_exchange_delegate_apply,
    preview_exchange_delegate_changes,
)

log = logging.getLogger("signops.exchange")


def run_exchange_delegate_step(
    db: Session,
    org: models.Organization,
    lease: leases.Lease,
    *,
    lease_ttl: float,
    run: models.DirectorySyncRun | None = None,
    actor: str = "it-admin",
    allow_delegate_removals: int = 0,
    confirm_exchange_delegates: bool = False,
    exchange_preview_fingerprint: str | None = None,
) -> tuple[str, int, str | None]:
    """After Graph directory sync committed: fetch Exchange delegates and apply. Never rolls back Graph."""
    st = status()
    if not st.enabled:
        return "off", 0, None
    if not st.configured:
        return "unavailable", 0, None
    try:
        leases.assert_held_in(db, lease, ttl=lease_ttl)
        db.commit()
        payload = fetch_delegates()
        leases.assert_held_in(db, lease, ttl=lease_ttl)
        planned, preview, skipped_script = plan_exchange_delegate_apply(db, org, payload)
        organization = (get_settings().m365_exchange_organization or "").strip().lower()
        fingerprint = _preview_fingerprint(db, org, organization, planned, payload)
        already_confirmed = _delegates_confirmed(db) and _meta_value(
            db, EXCHANGE_DELEGATES_CONFIRMED_KEY
        ) in ("1", organization)
        stored_fingerprint = stored_preview_fingerprint(db)
        preview_matches = (
            _delegates_previewed(db)
            and bool(stored_fingerprint)
            and hmac.compare_digest(stored_fingerprint, fingerprint.strip().lower())
        )
        reviewed_fingerprint = (exchange_preview_fingerprint or "").strip().lower()
        # Manual Confirm (dialog or checkbox) always binds to the reviewed plan,
        # including after the org is already confirmed. Scheduled runs omit confirm
        # and keep applying later Exchange reads under the removal-limit guard.
        if confirm_exchange_delegates and stored_fingerprint and _delegates_previewed(db):
            if not reviewed_fingerprint:
                msg = "exchange: confirm requires exchange_preview_fingerprint from Review delegates"
                services.audit(db, org.id, "exchange_delegate_blocked", msg[:500], actor=actor)
                db.flush()
                return "error", skipped_script, msg[:500]
            if not hmac.compare_digest(reviewed_fingerprint, stored_fingerprint):
                msg = (
                    "exchange: reviewed preview does not match stored preview; "
                    "open Review delegates again"
                )
                services.audit(db, org.id, "exchange_delegate_blocked", msg[:500], actor=actor)
                db.flush()
                return "error", skipped_script, msg[:500]
            if not hmac.compare_digest(reviewed_fingerprint, fingerprint.lower()):
                msg = (
                    "exchange: reviewed preview does not match current Exchange plan; "
                    "open Review delegates again"
                )
                services.audit(db, org.id, "exchange_delegate_blocked", msg[:500], actor=actor)
                if already_confirmed:
                    # GET preview is read-only, so store the live plan for the next Review.
                    store_delegate_preview(db, fingerprint)
                    db.flush()
                    return (
                        "preview",
                        skipped_script,
                        f"{msg[:500]}; exchange: preview pending confirmation",
                    )
                db.flush()
                return "error", skipped_script, msg[:500]
            preview_matches = True
        # First successful Exchange read is always a preview, even if confirm is set on that run.
        may_apply = already_confirmed or (confirm_exchange_delegates and preview_matches)
        if not may_apply:
            preview_rows = preview_exchange_delegate_changes(db, org, payload)
            preview_detail = format_exchange_preview_detail(
                preview, preview_rows.get("adds") or [], preview_rows.get("removes") or []
            )
            services.audit(
                db, org.id, "exchange_delegate_preview", preview_detail, actor=actor
            )
            log.info("exchange delegate preview pending confirmation: %s", preview_detail)
            _set_delegates_previewed(db)
            _set_meta_value(db, EXCHANGE_DELEGATES_PREVIEW_HASH_KEY, fingerprint)
            db.flush()
            return (
                "preview",
                skipped_script,
                f"exchange: preview pending confirmation ({preview_detail})",
            )
        removals = _count_delegate_removals(db, org, planned)
        planned_ids = [emp.id for emp, _ids in planned]
        mapping_count = 0
        if planned_ids:
            mapping_count = (
                db.query(models.SharedMailboxDelegate)
                .filter(
                    models.SharedMailboxDelegate.organization_id == org.id,
                    models.SharedMailboxDelegate.shared_employee_id.in_(planned_ids),
                )
                .count()
            )
        limit = delegate_remove_limit(mapping_count)
        wipe = mapping_count > 0 and removals >= mapping_count
        if (wipe or removals > limit) and removals > allow_delegate_removals:
            msg = (
                f"exchange: would remove {removals} delegate mappings (limit {limit}); "
                f"re-run with allow_delegate_removals={removals}"
            )
            services.audit(
                db, org.id, "exchange_delegate_blocked", msg[:500], actor=actor
            )
            db.flush()
            return "error", skipped_script, msg[:500]
        leases.assert_held_in(db, lease, ttl=lease_ttl)
        skipped = apply_delegate_snapshot(db, org, payload, actor=actor)
        if confirm_exchange_delegates and not already_confirmed:
            _set_meta_value(db, EXCHANGE_DELEGATES_CONFIRMED_KEY, organization or "1")
        db.flush()
        return "connected", skipped, None
    except ExchangeSyncError as exc:
        log.warning("exchange delegate sync failed (%s): %s", exc.status, exc)
        return exc.status, 0, f"exchange: {exc}"[:500]
    except leases.LeaseLost:
        log.warning("exchange delegate sync skipped: directory lease lost")
        return "unavailable", 0, "exchange: directory lease lost"