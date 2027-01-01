"""First-run and recovery setup (Phase 6).

Fresh installs mint a single-use setup code (hash at rest, logged once). Direct loopback
clients can unlock without the code when no reverse proxy is configured. Recovery is the
CLI ``python -m app.recover_signin``. There is no shared admin token and no first-admin
password.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from dotenv import dotenv_values
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models, sso
from app.config import DATA_DIR
from app.db import begin_immediate
from app.login_page import render_login, render_setup_wizard

log = logging.getLogger("signops.setup")

SETUP_COOKIE = "signops_setup"
RATE_LIMIT = 10
RATE_WINDOW_SECONDS = 600
SESSION_TTL_SECONDS = 1800
SETUP_CODE_TTL_SECONDS = 1800
RECOVERY_TTL_SECONDS = 1800
SETUP_CODE_BYTES = 24  # 192 bits before encoding
# Serialize setup-code consume across Postgres workers (SQLite uses BEGIN IMMEDIATE).
_SETUP_CODE_LOCK_KEY = 0x516E0C01

META_STATUS = "setup:status"
META_MODE = "setup:mode"
META_PUBLIC_URL = "setup:public_base_url"
META_ALLOWED_HOSTS = "setup:allowed_hosts"
META_BACKUP_DAYS = "setup:backup_retention_days"
META_SETUP_SESSION_PREFIX = "setup:sess:"
META_SETUP_CODE_HASH = "setup:code_hash"
META_SETUP_CODE_EXPIRES = "setup:code_expires"
META_SETUP_CODE_SALT = "setup:code_salt"
META_RECOVERY = "setup:recovery"
META_RECOVERY_EXPIRES = "setup:recovery_expires"
META_SIGNIN_VERIFIED = "setup:signin_verified"
META_SIGNIN_PROVIDER = "setup:signin_provider"
META_EXISTING_INSTALL = "setup:existing_install"

# Legacy keys removed on migration / finish (never grant access).
META_ADMIN_HASH = "setup:admin_hash"
META_ADMIN_EMAIL = "setup:admin_email"
META_TOKEN_FINGERPRINT = "setup:token_fingerprint"

STATUS_PENDING = "pending"
STATUS_UNLOCKED = "unlocked"
STATUS_URL = "url_confirmed"
STATUS_SIGNIN = "signin_configured"
STATUS_VERIFIED = "signin_verified"
STATUS_COMPLETE = "complete"

LEGACY_ENV_NAMES = ("SIGNOPS_ADMIN_TOKEN", "SSO_ALLOW_ADMIN_TOKEN", "SIGNOPS_SETUP_TOKEN")

router = APIRouter()
_failures: dict[str, list[float]] = {}
_rate_lock = threading.Lock()
_code_lock = threading.Lock()
_legacy_warned = False


class UnlockBody(BaseModel):
    token: str = Field(default="", max_length=200)


class UrlBody(BaseModel):
    public_base_url: str = Field(min_length=8, max_length=300)
    allowed_hosts: str = Field(default="", max_length=500)


class SigninBody(BaseModel):
    provider: str = Field(min_length=4, max_length=20)
    entra_tenant_id: str = Field(default="", max_length=64)
    entra_client_id: str = Field(default="", max_length=64)
    entra_client_secret: str = Field(default="", max_length=500)
    google_client_id: str = Field(default="", max_length=200)
    google_client_secret: str = Field(default="", max_length=500)
    google_hosted_domains: str = Field(default="", max_length=500)
    admin_emails: str = Field(default="", max_length=2000)


class ModeBody(BaseModel):
    mode: str = Field(min_length=4, max_length=20)


def reset_runtime_state() -> None:
    _failures.clear()
    global _legacy_warned
    _legacy_warned = False


def _meta(db: Session, key: str) -> str:
    from app.models import AppMeta

    row = db.get(AppMeta, key)
    return row.value if row is not None else ""


def _set_meta(db: Session, key: str, value: str) -> None:
    from app.models import AppMeta

    row = db.get(AppMeta, key)
    if row is None:
        db.add(AppMeta(key=key, value=value))
    else:
        row.value = value


def _delete_meta(db: Session, key: str) -> None:
    from app.models import AppMeta

    row = db.get(AppMeta, key)
    if row is not None:
        db.delete(row)


def setup_status(db: Session) -> str:
    return _meta(db, META_STATUS) or STATUS_PENDING


def setup_complete(db: Session | None = None) -> bool:
    if db is not None:
        return setup_status(db) == STATUS_COMPLETE
    dbmod = sys.modules.get("app.db")
    if dbmod is None or not hasattr(dbmod, "SessionLocal"):
        return False
    session = dbmod.SessionLocal()
    try:
        return setup_status(session) == STATUS_COMPLETE
    except Exception:
        return False
    finally:
        session.close()


def _close_expired_recovery(session: Session) -> None:
    """Close an unfinished recovery window. Does not delete directory data."""
    if _meta(session, META_RECOVERY) != "1":
        return
    expires_raw = _meta(session, META_RECOVERY_EXPIRES)
    try:
        expires = float(expires_raw) if expires_raw else 0.0
    except ValueError:
        expires = 0.0
    if expires_raw and time.time() < expires:
        return
    _delete_meta(session, META_RECOVERY)
    _delete_meta(session, META_RECOVERY_EXPIRES)
    _delete_meta(session, META_SETUP_CODE_HASH)
    _delete_meta(session, META_SETUP_CODE_SALT)
    _delete_meta(session, META_SETUP_CODE_EXPIRES)
    _clear_persisted_setup_sessions(session)
    # Restore complete when sign-in is still usable; otherwise leave console closed.
    if sso.sso_enabled() and not sso.config_errors():
        _set_meta(session, META_STATUS, STATUS_COMPLETE)
    try:
        session.commit()
    except Exception:
        session.rollback()


def recovery_open(db: Session | None = None) -> bool:
    def _check(session: Session) -> bool:
        if _meta(session, META_RECOVERY) != "1":
            return False
        expires_raw = _meta(session, META_RECOVERY_EXPIRES)
        try:
            expires = float(expires_raw) if expires_raw else 0.0
        except ValueError:
            expires = 0.0
        # Missing expiry (pre-fix rows) or past expiry → close.
        if not expires_raw or time.time() >= expires:
            _close_expired_recovery(session)
            return False
        return True

    if db is not None:
        return _check(db)
    dbmod = sys.modules.get("app.db")
    if dbmod is None or not hasattr(dbmod, "SessionLocal"):
        return False
    session = dbmod.SessionLocal()
    try:
        return _check(session)
    except Exception:
        return False
    finally:
        session.close()


def wizard_active() -> bool:
    """True while setup or recovery may be completed."""
    if sso.sso_enabled() and not sso.config_errors() and not recovery_open():
        return False
    return not setup_complete() or recovery_open()


def wizard_blocks_console() -> bool:
    if recovery_open():
        return True
    if setup_complete():
        return False
    # Env-configured IT sign-in starts the console without walking the wizard.
    # Misconfigured SSO still reaches the auth gate so config errors are visible.
    if sso.sso_enabled():
        return False
    # Existing installs without SSO stay closed without treating them as a fresh wizard
    # that auto-opens publicly — unlock still requires loopback or the code.
    return True


def warn_legacy_env() -> None:
    """Log once that leftover token env vars have no effect. Never log values."""
    global _legacy_warned
    if _legacy_warned:
        return
    present = [name for name in LEGACY_ENV_NAMES if os.environ.get(name)]
    if not present:
        return
    _legacy_warned = True
    log.warning(
        "Ignoring legacy environment variable(s) with no effect after Phase 6: %s. "
        "Remove them from the host environment and secret stores.",
        ", ".join(present),
    )


def secrets_dir() -> Path:
    url = os.environ.get("DATABASE_URL", "") or f"sqlite:///{DATA_DIR / 'signops.db'}"
    if url.startswith("sqlite:///"):
        db_path = Path(url.removeprefix("sqlite:///"))
        return db_path.parent / "signops-secrets"
    return DATA_DIR / "secrets"


def admin_token_path() -> Path:
    """Historical path; Phase 6 never reads this for auth."""
    return secrets_dir() / "admin.token"


def _setting_explicit(name: str) -> bool:
    upper = name.upper()
    if any(key.upper() == upper for key in os.environ):
        return True
    path = Path(".env")
    if not path.is_file():
        return False
    try:
        values = dotenv_values(path)
    except OSError:
        return False
    return any(key and key.upper() == upper for key in values)


def apply_setup_overlay(settings) -> None:
    """Apply wizard-persisted URL after setup completes. Env/.env stay the Advanced override."""
    warn_legacy_env()
    dbmod = sys.modules.get("app.db")
    if dbmod is None or not hasattr(dbmod, "SessionLocal"):
        return
    session = dbmod.SessionLocal()
    try:
        if setup_status(session) != STATUS_COMPLETE and not recovery_open(session):
            ensure_setup_code(session, rotate_on_restart=True)
            session.commit()
            return
        url = _meta(session, META_PUBLIC_URL)
        hosts = _meta(session, META_ALLOWED_HOSTS)
        if url and not _setting_explicit("PUBLIC_BASE_URL"):
            settings.public_base_url = url
        if hosts and not _setting_explicit("ALLOWED_HOSTS"):
            settings.allowed_hosts = hosts
        provider = _meta(session, META_SIGNIN_PROVIDER)
        if provider and not _setting_explicit("SSO_PROVIDERS") and not settings.sso_providers:
            settings.sso_providers = provider
    except Exception:
        return
    finally:
        session.close()


def _client_ip(request: Request) -> str:
    from app.proxy import client_ip

    return client_ip(request)


def _cookie_secure(request: Request) -> bool:
    from app.proxy import cookie_secure

    return cookie_secure(request)


def _raw_peer(request: Request) -> str:
    """TCP peer as seen by the app process — never X-Forwarded-For."""
    client = request.client
    if client is None or not client.host:
        return ""
    return client.host.split("%", 1)[0]


def _has_forwarded_headers(request: Request) -> bool:
    names = (
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-proto",
        "x-forwarded-host",
        "x-real-ip",
        "via",
    )
    return any(request.headers.get(name) for name in names)


def loopback_unlock_allowed(request: Request) -> bool:
    """Code-free setup unlock only for a raw loopback peer with no proxy signals."""
    from app.config import get_settings

    if get_settings().signops_trusted_proxies.strip():
        return False
    if _has_forwarded_headers(request):
        return False
    peer = _raw_peer(request)
    try:
        addr = ipaddress.ip_address(peer)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    if not addr.is_loopback:
        return False
    host = (request.headers.get("host") or "").split(":", 1)[0].strip("[]").lower()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        return False
    site = request.headers.get("sec-fetch-site", "").lower()
    if site in {"cross-site", "same-site"}:
        return False
    return True


def _rate_bucket(ip: str) -> str:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, 64), strict=False))
    return str(addr)


def _rate_limited(key: str, limit: int = RATE_LIMIT) -> bool:
    now = time.time()
    stamps = [t for t in _failures.get(key, []) if now - t < RATE_WINDOW_SECONDS]
    _failures[key] = stamps
    return len(stamps) >= limit


def _record_failure(key: str) -> None:
    _failures.setdefault(key, []).append(time.time())


def _reserve_attempts(buckets: list[tuple[str, int]]) -> bool:
    reserved: list[str] = []
    with _rate_lock:
        for key, limit in buckets:
            if _rate_limited(key, limit):
                for done in reserved:
                    stamps = _failures.get(done) or []
                    if stamps:
                        stamps.pop()
                return False
            _record_failure(key)
            reserved.append(key)
    return True


def _release_attempts(buckets: list[tuple[str, int]]) -> None:
    with _rate_lock:
        for key, _limit in buckets:
            stamps = _failures.get(key) or []
            if stamps:
                stamps.pop()


def _hash_code(code: str, salt: str) -> str:
    return hashlib.sha256((salt + ":" + code).encode()).hexdigest()


def _mint_setup_code(db: Session) -> str:
    code = secrets.token_urlsafe(SETUP_CODE_BYTES)
    salt = secrets.token_hex(16)
    _set_meta(db, META_SETUP_CODE_SALT, salt)
    _set_meta(db, META_SETUP_CODE_HASH, _hash_code(code, salt))
    _set_meta(db, META_SETUP_CODE_EXPIRES, str(time.time() + SETUP_CODE_TTL_SECONDS))
    return code


def ensure_setup_code(db: Session, *, rotate_on_restart: bool = False) -> str | None:
    """Ensure a setup code exists for an incomplete install. Returns cleartext only when minted."""
    if setup_status(db) == STATUS_COMPLETE and not recovery_open(db):
        return None
    if sso.sso_enabled() and not sso.config_errors() and not recovery_open(db):
        return None
    with _code_lock:
        expires_raw = _meta(db, META_SETUP_CODE_EXPIRES)
        has_hash = bool(_meta(db, META_SETUP_CODE_HASH))
        try:
            expires = float(expires_raw) if expires_raw else 0.0
        except ValueError:
            expires = 0.0
        now = time.time()
        if has_hash and expires > now and not rotate_on_restart:
            return None
        # Restart policy: rotate an unused outstanding code and print a new one once.
        code = _mint_setup_code(db)
        log.warning(
            "SignOps setup code (single-use, expires in %s minutes): %s",
            SETUP_CODE_TTL_SECONDS // 60,
            code,
        )
        return code


def consume_setup_code(db: Session, presented: str) -> bool:
    """Atomically claim a setup code. Concurrent losers get the same generic failure."""
    presented = (presented or "").strip()
    if not presented:
        return False
    conn = db.connection()
    if conn.dialect.name == "sqlite":
        driver = conn.connection.driver_connection
        if not driver.in_transaction:
            begin_immediate(conn)
    elif conn.dialect.name == "postgresql":
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _SETUP_CODE_LOCK_KEY})

    expected_hash = _meta(db, META_SETUP_CODE_HASH)
    salt = _meta(db, META_SETUP_CODE_SALT)
    expires_raw = _meta(db, META_SETUP_CODE_EXPIRES)
    if not expected_hash or not salt:
        return False
    try:
        expires = float(expires_raw)
    except (TypeError, ValueError):
        return False
    if time.time() >= expires:
        return False
    if not hmac.compare_digest(_hash_code(presented, salt), expected_hash):
        return False
    from app.models import AppMeta

    # Claim the hash row: only one concurrent consumer gets rowcount 1.
    deleted = (
        db.query(AppMeta)
        .filter(AppMeta.key == META_SETUP_CODE_HASH, AppMeta.value == expected_hash)
        .delete(synchronize_session=False)
    )
    if deleted != 1:
        return False
    _delete_meta(db, META_SETUP_CODE_SALT)
    _delete_meta(db, META_SETUP_CODE_EXPIRES)
    return True


def _purge_expired_setup_sessions(db: Session, now: float) -> None:
    from app.models import AppMeta

    stale = [
        row for row in db.query(AppMeta).filter(AppMeta.key.startswith(META_SETUP_SESSION_PREFIX)).all()
        if _session_expired(row.value, now)
    ]
    for row in stale:
        db.delete(row)


def _session_expired(raw_expires: str, now: float) -> bool:
    try:
        return float(raw_expires) <= now
    except (TypeError, ValueError):
        return True


def _new_setup_session(db: Session) -> str:
    token = secrets.token_urlsafe(32)
    key = hashlib.sha256(token.encode()).hexdigest()
    expires = time.time() + SESSION_TTL_SECONDS
    _purge_expired_setup_sessions(db, time.time())
    _set_meta(db, META_SETUP_SESSION_PREFIX + key, str(expires))
    return token


def _setup_session_ok(request: Request) -> bool:
    raw = request.cookies.get(SETUP_COOKIE, "")
    if not raw or len(raw) > 200:
        return False
    key = hashlib.sha256(raw.encode()).hexdigest()
    now = time.time()
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        stored = _meta(db, META_SETUP_SESSION_PREFIX + key)
        if not stored or _session_expired(stored, now):
            if stored:
                from app.models import AppMeta

                row = db.get(AppMeta, META_SETUP_SESSION_PREFIX + key)
                if row is not None:
                    db.delete(row)
                    db.commit()
            return False
        return True
    except Exception:
        return False
    finally:
        db.close()


def _require_setup_session(request: Request) -> None:
    if not _setup_session_ok(request):
        raise HTTPException(
            401,
            {
                "code": "setup_locked",
                "message": "Enter the setup code first. If you already did, this host may have "
                "restarted — paste a new setup code from the server logs or recovery command.",
            },
        )
    _require_setup_csrf(request)


def _request_origin(request: Request) -> str:
    """Origin of this request as the browser sees it (scheme + Host, including port).

    Uses the connection scheme the browser used — never force https from cookie Secure,
    or HTTP loopback setup posts fail after an https public URL is saved.
    """
    host = (request.headers.get("host") or "").strip().lower()
    if not host:
        return ""
    scheme = (request.url.scheme or "http").lower()
    return f"{scheme}://{host}"


def _host_is_loopback(host: str) -> bool:
    name = host.split(":", 1)[0].strip().lower()
    if name in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _require_setup_csrf(request: Request) -> None:
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return
    origin = request.headers.get("origin")
    site = request.headers.get("sec-fetch-site", "").lower()
    if origin is not None:
        from app.sso import public_origin
        from urllib.parse import urlsplit

        presented = origin.strip().lower().rstrip("/")
        allowed = {
            public_origin().rstrip("/"),
            _request_origin(request).rstrip("/"),
        }
        allowed.discard("")
        if presented == "null":
            # Chromium sends Origin: null on same-origin form POSTs when the page uses
            # Referrer-Policy: no-referrer. Accept only with same-origin Sec-Fetch-Site
            # (or missing on older agents) and a Host that is loopback or the public host.
            if site not in {"", "same-origin"}:
                raise HTTPException(403, {"code": "csrf", "message": "Request refused (CSRF check)."})
            host = (request.headers.get("host") or "").strip().lower()
            public_host = (urlsplit(public_origin()).netloc or "").lower()
            if not host or (not _host_is_loopback(host) and host != public_host):
                raise HTTPException(403, {"code": "csrf", "message": "Request refused (CSRF check)."})
        elif presented not in allowed:
            raise HTTPException(403, {"code": "csrf", "message": "Request refused (CSRF check)."})
    if site in {"cross-site", "same-site"}:
        raise HTTPException(403, {"code": "cross_site", "message": "Request refused: it came from another site."})


def _clear_persisted_setup_sessions(db: Session) -> None:
    from app.models import AppMeta

    for row in db.query(AppMeta).filter(AppMeta.key.startswith(META_SETUP_SESSION_PREFIX)).all():
        db.delete(row)


def _gone_if_complete(db: Session) -> None:
    _require_setup_open(db)


def setup_session_key(raw_cookie: str) -> str:
    return hashlib.sha256(raw_cookie.encode()).hexdigest()


def setup_session_hash_from_request(request: Request) -> str:
    raw = request.cookies.get(SETUP_COOKIE, "")
    if not raw or len(raw) > 200:
        return ""
    return setup_session_key(raw)


def setup_session_hash_valid(db: Session, session_hash: str) -> bool:
    if not session_hash or len(session_hash) != 64:
        return False
    stored = _meta(db, META_SETUP_SESSION_PREFIX + session_hash)
    if not stored or _session_expired(stored, time.time()):
        return False
    return True


def _plain(code: str, message: str, status: int) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def _public_base_url() -> str:
    from app.config import get_settings

    return get_settings().public_base_url


def public_status(db: Session, request: Request | None = None) -> dict:
    status = setup_status(db)
    return {
        "setup_required": wizard_blocks_console() and (not setup_complete(db) or recovery_open(db)),
        "setup_complete": status == STATUS_COMPLETE and not recovery_open(db),
        "recovery": recovery_open(db),
        "step": status if status != STATUS_COMPLETE or recovery_open(db) else STATUS_COMPLETE,
        "session_ok": bool(request is not None and _setup_session_ok(request)),
        "loopback_unlock": bool(request is not None and loopback_unlock_allowed(request)),
        "signin_verified": _meta(db, META_SIGNIN_VERIFIED) == "1",
        "redirect_uri_entra": f"{_public_base_url().rstrip('/')}/auth/callback/entra",
        "redirect_uri_google": f"{_public_base_url().rstrip('/')}/auth/callback/google",
    }


def mark_existing_install_if_needed(db: Session) -> None:
    """Token-only / local-password leftovers are not a fresh install."""
    if _meta(db, META_EXISTING_INSTALL):
        return
    if admin_token_path().is_file() or _meta(db, META_ADMIN_HASH) or _meta(db, META_TOKEN_FINGERPRINT):
        _set_meta(db, META_EXISTING_INSTALL, "1")


def migrate_phase6(db: Session) -> None:
    """Idempotent cleanup: drop local sessions, leftover setup sessions, and legacy markers.

    Valid env-SSO installs are marked complete so setup stays closed without recovery.
    """
    mark_existing_install_if_needed(db)
    db.query(models.ConsoleSession).filter(models.ConsoleSession.provider == "local").delete(
        synchronize_session=False
    )
    _clear_persisted_setup_sessions(db)
    for key in (META_ADMIN_HASH, META_ADMIN_EMAIL, META_TOKEN_FINGERPRINT):
        _delete_meta(db, key)
    # Do not delete admin.token file here; operators remove it after backup. Never read it for auth.
    if sso.sso_enabled() and not sso.config_errors():
        if setup_status(db) != STATUS_COMPLETE:
            _set_meta(db, META_STATUS, STATUS_COMPLETE)
        _delete_meta(db, META_RECOVERY)
        _delete_meta(db, META_RECOVERY_EXPIRES)
        _delete_meta(db, META_SETUP_CODE_HASH)
        _delete_meta(db, META_SETUP_CODE_SALT)
        _delete_meta(db, META_SETUP_CODE_EXPIRES)


def setup_mutations_allowed(db: Session) -> bool:
    """True only while first-run setup or an open recovery window is active.

    Existing installs (complete, env SSO, or ``setup:existing_install``) stay closed unless
    recovery reopens setup. A mid-wizard status keeps mutations open so IdP config can finish.
    """
    if recovery_open(db):
        return True
    status = setup_status(db)
    if status == STATUS_COMPLETE:
        return False
    if status in {STATUS_UNLOCKED, STATUS_URL, STATUS_SIGNIN, STATUS_VERIFIED}:
        return True
    # pending: refuse when this is not a fresh install or env SSO already exists.
    if _meta(db, META_EXISTING_INSTALL) or _meta(db, META_SIGNIN_PROVIDER):
        return False
    if sso.sso_enabled():
        return False
    return True


def _require_setup_open(db: Session) -> None:
    if not setup_mutations_allowed(db):
        raise HTTPException(404, "Not Found")


def env_signin_overrides() -> list[str]:
    """Env/.env keys that override wizard-saved IdP settings (names only, never values)."""
    keys = (
        "SSO_PROVIDERS",
        "SSO_ENTRA_TENANT_ID",
        "SSO_ENTRA_CLIENT_ID",
        "SSO_ENTRA_CLIENT_SECRET",
        "SSO_GOOGLE_CLIENT_ID",
        "SSO_GOOGLE_CLIENT_SECRET",
        "SSO_GOOGLE_HOSTED_DOMAINS",
        "SSO_ADMIN_EMAILS",
        "PUBLIC_BASE_URL",
    )
    return [name for name in keys if _setting_explicit(name)]


def begin_recovery(*, actor: str = "server-recovery") -> str:
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        mark_existing_install_if_needed(db)
        db.query(models.ConsoleSession).delete(synchronize_session=False)
        db.query(models.SsoLoginState).delete(synchronize_session=False)
        _clear_persisted_setup_sessions(db)
        _set_meta(db, META_RECOVERY, "1")
        _set_meta(db, META_RECOVERY_EXPIRES, str(time.time() + RECOVERY_TTL_SECONDS))
        if setup_status(db) == STATUS_COMPLETE:
            _set_meta(db, META_STATUS, STATUS_UNLOCKED)
        _delete_meta(db, META_SIGNIN_VERIFIED)
        code = _mint_setup_code(db)
        from app import services

        org = services.get_or_bootstrap_org(db)
        overrides = env_signin_overrides()
        detail = "sign-in setup reopened; console sessions revoked"
        if overrides:
            detail += "; env overrides (change on server): " + ", ".join(overrides)
        db.add(models.AuditEvent(
            organization_id=org.id,
            actor=actor,
            action="server_recovery",
            detail=detail,
        ))
        db.commit()
        return code
    finally:
        db.close()


def _valid_public_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.path not in {"", "/"}:
        return False
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    return True


def _issue_setup_cookie(response, request: Request, session: str) -> None:
    response.set_cookie(
        SETUP_COOKIE,
        session,
        httponly=True,
        samesite="strict",
        secure=_cookie_secure(request),
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )


@router.get("/login")
def login_page(request: Request):
    from app.config import get_settings

    reason = (request.query_params.get("reason") or "").strip()
    state = "default"
    from app.login_page import REASON_TO_STATE

    if reason in REASON_TO_STATE:
        state = REASON_TO_STATE[reason]
    providers = [p for p in sso.enabled_providers() if p in sso.PROVIDERS]
    if not providers:
        if recovery_open():
            state = "recovery"
        elif not setup_complete() or wizard_blocks_console():
            state = "not_configured"
        else:
            state = "misconfigured"
    elif sso.config_errors():
        state = "misconfigured"
    # Signed-in users go to the console.
    try:
        if sso.sso_enabled() and not sso.config_errors():
            auth = sso.authenticate_session(request)
            if auth.kind == "session":
                return RedirectResponse("/", status_code=303)
    except HTTPException:
        pass
    settings = get_settings()
    return render_login(
        state=state,
        providers=providers,
        admin_role=settings.sso_entra_admin_role or "SignOps.Admin",
        viewer_role=settings.sso_entra_viewer_role or "SignOps.Viewer",
        open_setup=wizard_active(),
        wait_seconds=RATE_WINDOW_SECONDS if state == "rate_limited" else None,
    )


@router.get("/setup")
def setup_page(request: Request):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        mark_existing_install_if_needed(db)
        if not setup_mutations_allowed(db):
            return RedirectResponse("/login", status_code=303)
        ensure_setup_code(db)
        db.commit()
        if _setup_session_ok(request):
            status = setup_status(db)
            provider = _meta(db, META_SIGNIN_PROVIDER)
            return render_setup_wizard(
                step=status,
                public_base_url=_meta(db, META_PUBLIC_URL) or _public_base_url(),
                provider=provider,
                signin_verified=_meta(db, META_SIGNIN_VERIFIED) == "1",
                env_overrides=env_signin_overrides(),
                recovery=recovery_open(db),
            )
        return render_login(
            state="setup",
            loopback_setup=loopback_unlock_allowed(request) and not recovery_open(db),
            setup_code_error=False,
            open_setup=False,
        )
    finally:
        db.close()


@router.get("/api/setup/status")
def setup_status_route(request: Request):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        _require_setup_open(db)
        return public_status(db, request)
    finally:
        db.close()


def _unlock_success(db: Session, request: Request, *, as_html: bool = False):
    if setup_status(db) in {STATUS_PENDING, STATUS_COMPLETE} or recovery_open(db):
        if setup_status(db) != STATUS_COMPLETE or recovery_open(db):
            _set_meta(db, META_STATUS, STATUS_UNLOCKED)
    if not _meta(db, META_MODE):
        _set_meta(db, META_MODE, "easy")
    session = _new_setup_session(db)
    db.commit()
    if as_html:
        response = RedirectResponse("/setup", status_code=303, headers={"Cache-Control": "no-store"})
    else:
        response = JSONResponse({"ok": True, "step": STATUS_UNLOCKED, "mode": _meta(db, META_MODE) or "easy"})
    _issue_setup_cookie(response, request, session)
    return response


@router.post("/api/setup/unlock")
async def unlock(request: Request, token: str | None = Form(default=None)):
    import app.db as dbmod

    if request.query_params.get("token"):
        raise _plain("token_in_url", "That setup code isn't valid or has expired.", 400)
    # Same-origin / CSRF checks before accepting a code (T3).
    _require_setup_csrf(request)
    ctype = request.headers.get("content-type", "")
    as_html = "application/json" not in ctype
    presented = token
    if presented is None:
        if "application/json" in ctype:
            try:
                payload = await request.json()
            except Exception:
                payload = {}
            presented = str((payload or {}).get("token") or "")
        else:
            form = await request.form()
            presented = str(form.get("token") or "")
    presented = (presented or "").strip()

    db = dbmod.SessionLocal()
    try:
        _require_setup_open(db)
        mark_existing_install_if_needed(db)
        ensure_setup_code(db)
        db.commit()
        ip = _rate_bucket(_client_ip(request))
        global_key = "setup:global"
        if not _reserve_attempts([(f"setup:{ip}", RATE_LIMIT), (global_key, RATE_LIMIT * 20)]):
            raise _plain("rate_limited", "Too many setup attempts. Wait a few minutes and try again.", 429)

        # Recovery always requires the code, including on localhost (T5).
        if not presented and loopback_unlock_allowed(request) and not recovery_open(db):
            _release_attempts([(f"setup:{ip}", RATE_LIMIT), (global_key, RATE_LIMIT * 20)])
            return _unlock_success(db, request, as_html=as_html)

        if not consume_setup_code(db, presented):
            if as_html:
                _release_attempts([(f"setup:{ip}", RATE_LIMIT), (global_key, RATE_LIMIT * 20)])
                # Re-show the setup code page with a generic error (no distinction).
                return render_login(
                    state="setup",
                    loopback_setup=False,
                    setup_code_error=True,
                    open_setup=False,
                )
            # Same message for invalid / used / expired.
            raise _plain(
                "bad_token",
                "That setup code isn't valid or has expired. If you manage the server, "
                "run the SignOps recovery command to get a new code.",
                401,
            )
        _release_attempts([(f"setup:{ip}", RATE_LIMIT), (global_key, RATE_LIMIT * 20)])
        return _unlock_success(db, request, as_html=as_html)
    finally:
        db.close()


@router.post("/api/setup/mode")
def set_mode(body: ModeBody, request: Request):
    import app.db as dbmod

    _require_setup_session(request)
    mode = body.mode.strip().lower()
    if mode not in {"easy", "advanced"}:
        raise _plain("bad_mode", "Choose Easy setup or Advanced setup.", 400)
    db = dbmod.SessionLocal()
    try:
        _gone_if_complete(db)
        _set_meta(db, META_MODE, mode)
        db.commit()
        return {"ok": True, "mode": mode}
    finally:
        db.close()


@router.post("/api/setup/url")
def confirm_url(body: UrlBody, request: Request):
    import app.db as dbmod

    _require_setup_session(request)
    url = body.public_base_url.strip().rstrip("/")
    if not _valid_public_url(url):
        raise _plain("bad_url", "Enter the SignOps address, starting with https:// or http://, with no path.", 400)
    db = dbmod.SessionLocal()
    try:
        _gone_if_complete(db)
        if setup_status(db) not in {STATUS_UNLOCKED, STATUS_URL, STATUS_SIGNIN, STATUS_VERIFIED}:
            raise _plain("setup_locked", "Enter the setup code first.", 401)
        _set_meta(db, META_PUBLIC_URL, url)
        hosts = body.allowed_hosts.strip()
        if not hosts:
            hosts = urlparse(url).hostname or ""
        if "*" in hosts:
            raise _plain("bad_hosts", "List exact host names only.", 400)
        _set_meta(db, META_ALLOWED_HOSTS, hosts)
        _set_meta(db, META_STATUS, STATUS_URL)
        db.commit()
        return {
            "ok": True,
            "step": STATUS_URL,
            "public_base_url": url,
            "redirect_uri_entra": f"{url}/auth/callback/entra",
            "redirect_uri_google": f"{url}/auth/callback/google",
        }
    finally:
        db.close()


@router.post("/api/setup/signin")
def configure_signin(body: SigninBody, request: Request):
    """Configure exactly one IdP during setup. Secrets are write-only."""
    import app.db as dbmod
    from app.config import get_settings

    _require_setup_session(request)
    provider = body.provider.strip().lower()
    if provider not in {"entra", "google"}:
        raise _plain("bad_provider", "Choose Microsoft or Google.", 400)
    db = dbmod.SessionLocal()
    try:
        _require_setup_open(db)
        if setup_status(db) not in {STATUS_URL, STATUS_SIGNIN, STATUS_VERIFIED}:
            raise _plain("need_url", "Confirm the SignOps address before connecting sign-in.", 400)
        needed = (
            ("SSO_PROVIDERS", "SSO_ENTRA_TENANT_ID", "SSO_ENTRA_CLIENT_ID", "SSO_ENTRA_CLIENT_SECRET", "SSO_ADMIN_EMAILS")
            if provider == "entra"
            else (
                "SSO_PROVIDERS",
                "SSO_GOOGLE_CLIENT_ID",
                "SSO_GOOGLE_CLIENT_SECRET",
                "SSO_GOOGLE_HOSTED_DOMAINS",
                "SSO_ADMIN_EMAILS",
            )
        )
        conflicts = [name for name in needed if _setting_explicit(name)]
        if conflicts:
            raise _plain(
                "env_override",
                "Server environment overrides wizard sign-in settings: "
                + ", ".join(conflicts)
                + ". Change those on the server, then retry.",
                409,
            )
        # Persist provider choice; secrets go to env-style overlay files under secrets_dir.
        secrets = secrets_dir()
        secrets.mkdir(parents=True, exist_ok=True)
        if provider == "entra":
            if not body.entra_tenant_id.strip() or not body.entra_client_id.strip() or not body.entra_client_secret.strip():
                raise _plain("incomplete", "Enter the Microsoft tenant ID, client ID, and client secret.", 400)
            _write_env_overlay({
                "SSO_PROVIDERS": "entra",
                "SSO_ENTRA_TENANT_ID": body.entra_tenant_id.strip(),
                "SSO_ENTRA_CLIENT_ID": body.entra_client_id.strip(),
                "SSO_ENTRA_CLIENT_SECRET": body.entra_client_secret.strip(),
                "SSO_ADMIN_EMAILS": body.admin_emails.strip(),
            })
        else:
            if not body.google_client_id.strip() or not body.google_client_secret.strip() or not body.google_hosted_domains.strip():
                raise _plain("incomplete", "Enter the Google client ID, client secret, and Workspace domain.", 400)
            _write_env_overlay({
                "SSO_PROVIDERS": "google",
                "SSO_GOOGLE_CLIENT_ID": body.google_client_id.strip(),
                "SSO_GOOGLE_CLIENT_SECRET": body.google_client_secret.strip(),
                "SSO_GOOGLE_HOSTED_DOMAINS": body.google_hosted_domains.strip(),
                "SSO_ADMIN_EMAILS": body.admin_emails.strip(),
            })
        url = _meta(db, META_PUBLIC_URL) or _public_base_url()
        if not _setting_explicit("PUBLIC_BASE_URL"):
            _write_env_overlay({"PUBLIC_BASE_URL": url})
        _set_meta(db, META_SIGNIN_PROVIDER, provider)
        _set_meta(db, META_STATUS, STATUS_SIGNIN)
        _delete_meta(db, META_SIGNIN_VERIFIED)
        db.commit()
        get_settings.cache_clear()
        # Reload overlay into process settings.
        apply_setup_overlay(get_settings())
        from app.connect_guide import apply_connect_overlay

        apply_connect_overlay(get_settings())
        _load_signin_overlay_into_env()
        get_settings.cache_clear()
        return {
            "ok": True,
            "step": STATUS_SIGNIN,
            "provider": provider,
            "redirect_uri": f"{url}/auth/callback/{provider}",
            "test_login": f"/auth/login/{provider}",
        }
    finally:
        db.close()


def _write_env_overlay(values: dict[str, str]) -> None:
    path = secrets_dir() / "signin.env"
    existing: dict[str, str] = {}
    if path.is_file():
        try:
            existing.update({k: v for k, v in dotenv_values(path).items() if k and v is not None})
        except OSError:
            pass
    existing.update({k: v for k, v in values.items() if v is not None})
    lines = [f"{k}={v}\n" for k, v in existing.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.writelines(lines)
    os.chmod(path, 0o600)


def _load_signin_overlay_into_env() -> None:
    path = secrets_dir() / "signin.env"
    if not path.is_file():
        return
    try:
        values = dotenv_values(path)
    except OSError:
        return
    for key, value in values.items():
        if not key or value is None:
            continue
        if key.upper() in {n.upper() for n in LEGACY_ENV_NAMES}:
            continue
        if _setting_explicit(key):
            continue
        os.environ[key] = value


def mark_signin_verified(db: Session, email: str, provider: str) -> None:
    """Mark the administrator test sign-in. Never demotes a completed install."""
    if setup_status(db) == STATUS_COMPLETE and not recovery_open(db):
        return
    if not setup_mutations_allowed(db):
        return
    if setup_status(db) not in {STATUS_SIGNIN, STATUS_VERIFIED, STATUS_URL, STATUS_UNLOCKED}:
        return
    _set_meta(db, META_SIGNIN_VERIFIED, "1")
    _set_meta(db, META_STATUS, STATUS_VERIFIED)
    _set_meta(db, "setup:verified_email", email.lower())
    _set_meta(db, META_SIGNIN_PROVIDER, provider)


@router.post("/api/setup/finish")
def finish(request: Request):
    import app.db as dbmod
    from app.config import get_settings as cached_settings

    _require_setup_session(request)
    db = dbmod.SessionLocal()
    try:
        _require_setup_open(db)
        if _meta(db, META_SIGNIN_VERIFIED) != "1" and setup_status(db) != STATUS_VERIFIED:
            raise _plain(
                "need_test_signin",
                "Sign in with an administrator account to verify sign-in before finishing.",
                400,
            )
        if not sso.sso_enabled() or sso.config_errors():
            raise _plain("signin_incomplete", "Sign-in is not configured correctly yet.", 400)
        _set_meta(db, META_STATUS, STATUS_COMPLETE)
        _delete_meta(db, META_RECOVERY)
        _delete_meta(db, META_RECOVERY_EXPIRES)
        _delete_meta(db, META_SETUP_CODE_HASH)
        _delete_meta(db, META_SETUP_CODE_SALT)
        _delete_meta(db, META_SETUP_CODE_EXPIRES)
        _clear_persisted_setup_sessions(db)
        for key in (META_ADMIN_HASH, META_ADMIN_EMAIL, META_TOKEN_FINGERPRINT):
            _delete_meta(db, key)
        db.commit()
    finally:
        db.close()
    cached_settings.cache_clear()
    settings = cached_settings()
    apply_setup_overlay(settings)
    from app.connect_guide import apply_connect_overlay

    apply_connect_overlay(settings)
    response = JSONResponse({
        "ok": True,
        "setup_complete": True,
        "message": "Setup is finished. Sign in at /login with Microsoft or Google.",
    })
    response.delete_cookie(SETUP_COOKIE, path="/", secure=_cookie_secure(request))
    return response


# Backwards-compatible stubs removed from the public API surface but kept as 404/410 for clarity.
@router.post("/api/setup/admin")
def create_admin_removed():
    raise HTTPException(410, {"code": "removed", "message": "First-admin password setup was removed. Use Microsoft or Google sign-in."})
