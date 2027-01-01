"""AppMeta flags and preview-hash helpers for Exchange delegate confirm."""

from __future__ import annotations

import hmac

from sqlalchemy.orm import Session

from app import models

EXCHANGE_DELEGATES_CONFIRMED_KEY = "exchange:delegates_confirmed"
EXCHANGE_DELEGATES_PREVIEWED_KEY = "exchange:delegates_previewed"
EXCHANGE_DELEGATES_PREVIEW_HASH_KEY = "exchange:delegates_preview_hash"


class ExchangeSyncError(Exception):
    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


def _meta_flag(db: Session, key: str) -> bool:
    row = db.get(models.AppMeta, key)
    return row is not None and bool((row.value or "").strip())


def _set_meta_flag(db: Session, key: str) -> None:
    row = db.get(models.AppMeta, key)
    if row is None:
        db.add(models.AppMeta(key=key, value="1"))
    else:
        row.value = "1"


def _delegates_confirmed(db: Session) -> bool:
    return _meta_flag(db, EXCHANGE_DELEGATES_CONFIRMED_KEY)


def _set_delegates_confirmed(db: Session) -> None:
    _set_meta_flag(db, EXCHANGE_DELEGATES_CONFIRMED_KEY)


def _delegates_previewed(db: Session) -> bool:
    return _meta_flag(db, EXCHANGE_DELEGATES_PREVIEWED_KEY)


def _set_delegates_previewed(db: Session) -> None:
    _set_meta_flag(db, EXCHANGE_DELEGATES_PREVIEWED_KEY)


def _meta_value(db: Session, key: str) -> str:
    row = db.get(models.AppMeta, key)
    return (row.value or "").strip() if row is not None else ""


def _set_meta_value(db: Session, key: str, value: str) -> None:
    row = db.get(models.AppMeta, key)
    if row is None:
        db.add(models.AppMeta(key=key, value=value))
    else:
        row.value = value

def store_delegate_preview(db: Session, fingerprint: str) -> None:
    """Record a preview hash so Review delegates can Confirm the current plan."""
    _set_delegates_previewed(db)
    _set_meta_value(db, EXCHANGE_DELEGATES_PREVIEW_HASH_KEY, fingerprint.strip().lower())


def stored_preview_fingerprint(db: Session) -> str:
    return (_meta_value(db, EXCHANGE_DELEGATES_PREVIEW_HASH_KEY) or "").strip().lower()


def reviewed_fingerprint_matches_stored(db: Session, reviewed: str | None) -> bool:
    """True when the admin's reviewed fingerprint still equals the stored preview hash."""
    if not reviewed:
        return False
    stored = stored_preview_fingerprint(db)
    if not stored:
        return False
    return hmac.compare_digest(reviewed.strip().lower(), stored)


def reviewed_fingerprint_matches_live(reviewed: str | None, live: str | None) -> bool:
    """True when the reviewed fingerprint equals the live Exchange plan hash."""
    if not reviewed or not live:
        return False
    return hmac.compare_digest(reviewed.strip().lower(), live.strip().lower())
