"""First-run in-app setup wizard (Easy and Advanced).

Active only when SIGNOPS_SETUP_TOKEN is set and setup is not complete. Existing
installs that already use SIGNOPS_ADMIN_TOKEN keep today's fail-closed token gate.

The setup token unlocks the wizard. It is compared in constant time, accepted only
in a POST body, rate-limited, and never logged. After finish, /setup returns 404.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import stat
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from dotenv import dotenv_values
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.orm import Session

from app import models, sso
from app.config import DATA_DIR

log = logging.getLogger("signops.setup")

MIN_SETUP_TOKEN_LENGTH = 24
MIN_PASSWORD_LENGTH = 12
SETUP_COOKIE = "signops_setup"
RATE_LIMIT = 10
RATE_WINDOW_SECONDS = 600
SESSION_TTL_SECONDS = 1800

META_STATUS = "setup:status"
META_MODE = "setup:mode"
META_ADMIN_EMAIL = "setup:admin_email"
META_ADMIN_HASH = "setup:admin_hash"
META_PUBLIC_URL = "setup:public_base_url"
META_ALLOWED_HOSTS = "setup:allowed_hosts"
META_BACKUP_DAYS = "setup:backup_retention_days"
META_TOKEN_FINGERPRINT = "setup:token_fingerprint"
META_SETUP_SESSION_PREFIX = "setup:sess:"

STATUS_PENDING = "pending"
STATUS_UNLOCKED = "unlocked"
STATUS_ADMIN = "admin_created"
STATUS_URL = "url_confirmed"
STATUS_COMPLETE = "complete"

router = APIRouter()
_failures: dict[str, list[float]] = {}
_setup_sessions: dict[str, float] = {}
_rate_lock = threading.Lock()
_password_slots = threading.BoundedSemaphore(2)


class UnlockBody(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class AdminBody(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class UrlBody(BaseModel):
    public_base_url: str = Field(min_length=8, max_length=300)
    allowed_hosts: str = Field(default="", max_length=500)


class AdvancedBody(BaseModel):
    public_base_url: str | None = Field(default=None, max_length=300)
    allowed_hosts: str | None = Field(default=None, max_length=500)
    backup_retention_days: int | None = Field(default=None, ge=1, le=35)
    sso_providers: str | None = Field(default=None, max_length=40)


class ModeBody(BaseModel):
    mode: str = Field(min_length=4, max_length=20)


def reset_runtime_state() -> None:
    _failures.clear()
    _setup_sessions.clear()


def configured_setup_token() -> str:
    raw = os.environ.get("SIGNOPS_SETUP_TOKEN", "")
    return raw if len(raw) >= MIN_SETUP_TOKEN_LENGTH else ""


def setup_token_present_but_short() -> bool:
    raw = os.environ.get("SIGNOPS_SETUP_TOKEN", "")
    return bool(raw) and len(raw) < MIN_SETUP_TOKEN_LENGTH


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


def wizard_active() -> bool:
    if not configured_setup_token() and not setup_token_present_but_short():
        return False
    return not setup_complete()


def wizard_blocks_console() -> bool:
    return wizard_active() or setup_token_present_but_short()


LOCAL_COOKIE = "signops_local"


def authenticate_local_session(request: Request):
    """Accept the first-run local admin session after setup completes."""
    from app.sso import ConsoleAuth

    raw = request.cookies.get(LOCAL_COOKIE, "")
    if not raw or len(raw) > 200:
        return None
    if not sso._fetch_site_ok(request):
        raise HTTPException(403, {"code": "cross_site", "message": "Request refused: it came from another site."})
    import app.db as dbmod
    from app.models import ConsoleSession

    db = dbmod.SessionLocal()
    try:
        if setup_status(db) != STATUS_COMPLETE:
            return None
        if sso.sso_enabled() and not sso.token_accepted():
            return None
        row = db.get(ConsoleSession, hashlib.sha256(raw.encode()).hexdigest())
        if row is None or row.provider != "local":
            return None
        now = time.time()
        if now >= row.expires_at:
            db.delete(row)
            db.commit()
            return None
        if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
            sent = request.headers.get("x-csrf-token", "")
            if not sent or not hmac.compare_digest(sent.encode(), row.csrf_token.encode()):
                raise HTTPException(403, {"code": "csrf", "message": "Request refused (CSRF check). Reload the page."})
        row.last_seen_at = now
        db.commit()
        return ConsoleAuth(kind="session", role="admin", email=row.email, actor=row.email, csrf_token=row.csrf_token)
    finally:
        db.close()


def drop_browser_session(db: Session, request: Request, cookie: str, *, local: bool) -> bool:
    """Delete the session this browser holds in ``cookie``. The caller commits."""
    raw = request.cookies.get(cookie, "")
    if not raw or len(raw) > 200:
        return False
    row = db.get(models.ConsoleSession, hashlib.sha256(raw.encode()).hexdigest())
    if row is None or (row.provider == "local") != local:
        return False
    db.delete(row)
    return True


def clear_local_cookie(response, request: Request) -> None:
    response.delete_cookie(LOCAL_COOKIE, httponly=True, samesite="strict", secure=_cookie_secure(request))


def secrets_dir() -> Path:
    url = os.environ.get("DATABASE_URL", "") or f"sqlite:///{DATA_DIR / 'signops.db'}"
    if url.startswith("sqlite:///"):
        db_path = Path(url.removeprefix("sqlite:///"))
        return db_path.parent / "signops-secrets"
    return DATA_DIR / "secrets"


def admin_token_path() -> Path:
    return secrets_dir() / "admin.token"


def load_persisted_admin_token() -> str:
    path = admin_token_path()
    try:
        if not path.is_file():
            return ""
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return value if len(value) >= MIN_SETUP_TOKEN_LENGTH else ""


def _setting_explicit(name: str) -> bool:
    """True when the operator set this value in the environment or .env."""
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
    """Apply wizard-persisted URL and admin token after setup completes.

    Environment variables and .env stay the Advanced override.
    """
    dbmod = sys.modules.get("app.db")
    if dbmod is None or not hasattr(dbmod, "SessionLocal"):
        token = load_persisted_admin_token()
        if token and settings.signops_admin_token is None:
            settings.signops_admin_token = SecretStr(token)
        return
    session = dbmod.SessionLocal()
    try:
        if setup_status(session) != STATUS_COMPLETE:
            return
        url = _meta(session, META_PUBLIC_URL)
        hosts = _meta(session, META_ALLOWED_HOSTS)
        if url and not _setting_explicit("PUBLIC_BASE_URL"):
            settings.public_base_url = url
        if hosts and not _setting_explicit("ALLOWED_HOSTS"):
            settings.allowed_hosts = hosts
    except Exception:
        return
    finally:
        session.close()
    token = load_persisted_admin_token()
    if token and settings.signops_admin_token is None:
        settings.signops_admin_token = SecretStr(token)


def _client_ip(request: Request) -> str:
    from app.proxy import client_ip

    return client_ip(request)


def _cookie_secure(request: Request) -> bool:
    from app.proxy import cookie_secure

    return cookie_secure(request)


def _rate_bucket(ip: str) -> str:
    """One IPv6 site shares a /64, so rotating addresses cannot reset the limit."""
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


def _login_buckets(ip: str) -> list[tuple[str, int]]:
    """Local sign-in counts the /64, and for IPv6 also the enclosing /56 and /48."""
    buckets = [(f"login:{ip}", RATE_LIMIT)]
    try:
        net = ipaddress.ip_network(ip, strict=False)
    except ValueError:
        return buckets
    if net.version == 6 and net.prefixlen == 64:
        buckets.append((f"login:{net.supernet(new_prefix=56)}", RATE_LIMIT * 2))
        buckets.append((f"login:{net.supernet(new_prefix=48)}", RATE_LIMIT * 8))
    return buckets


def _reserve_attempts(buckets: list[tuple[str, int]]) -> bool:
    """Count the attempt before the slow password check, so parallel tries cannot pass the limit."""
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


def _tokens_match(presented: str, expected: str) -> bool:
    if not presented or not expected:
        return False
    return hmac.compare_digest(presented.encode(), expected.encode())


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + salt.hex() + "$" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt_hex, digest_hex = stored.split("$")
        if kind != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=32
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


_DUMMY_PASSWORD_HASH = _hash_password(secrets.token_urlsafe(16))


def _write_secret_file(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(value + "\n")
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def _purge_expired_setup_sessions(db: Session, now: float) -> None:
    """Drop expired setup session rows so multi-instance hosts do not accumulate them."""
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


def _new_setup_session() -> str:
    token = secrets.token_urlsafe(32)
    key = hashlib.sha256(token.encode()).hexdigest()
    expires = time.time() + SESSION_TTL_SECONDS
    _setup_sessions[key] = expires
    # Persist so serverless / multi-worker hosts share the wizard session.
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        _purge_expired_setup_sessions(db, time.time())
        _set_meta(db, META_SETUP_SESSION_PREFIX + key, str(expires))
        db.commit()
    except Exception:
        db.rollback()
        log.exception("setup session could not be stored; this worker keeps it in memory only")
    finally:
        db.close()
    return token


def _setup_session_ok(request: Request) -> bool:
    raw = request.cookies.get(SETUP_COOKIE, "")
    if not raw or len(raw) > 200:
        return False
    key = hashlib.sha256(raw.encode()).hexdigest()
    now = time.time()
    expires = _setup_sessions.get(key)
    if expires is not None and now < expires:
        return True
    if expires is not None and now >= expires:
        _setup_sessions.pop(key, None)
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
            _setup_sessions.pop(key, None)
            return False
        _setup_sessions[key] = float(stored)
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
                "message": "Enter the setup code first. If you already did, this host may have restarted — paste the setup code again and continue from the step you reached.",
            },
        )


def _clear_persisted_setup_sessions() -> None:
    import app.db as dbmod
    from app.models import AppMeta

    db = dbmod.SessionLocal()
    try:
        for row in db.query(AppMeta).filter(AppMeta.key.startswith(META_SETUP_SESSION_PREFIX)).all():
            db.delete(row)
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def _gone_if_complete(db: Session) -> None:
    if setup_status(db) == STATUS_COMPLETE:
        raise HTTPException(404, "Not Found")


def _plain(code: str, message: str, status: int) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def _public_base_url() -> str:
    from app.config import get_settings

    return get_settings().public_base_url


def public_status(db: Session, request: Request | None = None) -> dict:
    status = setup_status(db)
    return {
        "setup_required": wizard_blocks_console(),
        "setup_complete": status == STATUS_COMPLETE,
        "mode": _meta(db, META_MODE) or "easy",
        "step": status,
        "public_base_url": _meta(db, META_PUBLIC_URL) or _public_base_url(),
        "session_ok": bool(request is not None and _setup_session_ok(request)),
    }


def local_login_available() -> bool:
    """True after setup when the first admin can still sign in with email and password."""
    from app import sso

    if wizard_blocks_console():
        return False
    if sso.sso_enabled() and not sso.token_accepted():
        return False
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        return setup_status(db) == STATUS_COMPLETE and bool(_meta(db, META_ADMIN_HASH))
    except Exception:
        return False
    finally:
        db.close()


@router.get("/login")
def login_page():
    if not local_login_available():
        raise HTTPException(404, "Not Found")
    from app.main import STATIC

    return FileResponse(STATIC / "login.html")


@router.get("/api/local-session")
def local_session(request: Request):
    auth = authenticate_local_session(request)
    if auth is None:
        raise HTTPException(401, {"code": "signin_required", "message": "Sign in with the first admin email and password."})
    return JSONResponse({"email": auth.email, "csrf_token": auth.csrf_token}, headers={"Cache-Control": "no-store"})


@router.post("/api/local-logout")
def local_logout(request: Request):
    import app.db as dbmod

    response = JSONResponse({"ok": True})
    if request.cookies.get(LOCAL_COOKIE, ""):
        live = authenticate_local_session(request) is not None
        db = dbmod.SessionLocal()
        try:
            drop_browser_session(db, request, LOCAL_COOKIE, local=True)
            # Signing out ends every session in this browser, once CSRF has passed.
            if live and drop_browser_session(db, request, sso.SESSION_COOKIE, local=False):
                sso._clear_cookie(response, sso.SESSION_COOKIE)
            db.commit()
        finally:
            db.close()
    clear_local_cookie(response, request)
    return response


@router.get("/setup")
def setup_page(request: Request):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        if setup_status(db) == STATUS_COMPLETE or not wizard_active():
            raise HTTPException(404, "Not Found")
    finally:
        db.close()
    from app.main import STATIC

    return FileResponse(STATIC / "setup.html")


@router.get("/api/setup/status")
def setup_status_route(request: Request):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        if setup_status(db) == STATUS_COMPLETE:
            raise HTTPException(404, "Not Found")
        if not wizard_active() and not setup_token_present_but_short():
            raise HTTPException(404, "Not Found")
        return public_status(db, request)
    finally:
        db.close()


@router.post("/api/setup/unlock")
def unlock(body: UnlockBody, request: Request):
    import app.db as dbmod

    if request.query_params.get("token"):
        raise _plain("token_in_url", "That setup code is not valid. Copy it from the deploy output for your host.", 400)
    db = dbmod.SessionLocal()
    try:
        _gone_if_complete(db)
        if setup_token_present_but_short() or not configured_setup_token():
            raise _plain("setup_unavailable", "Setup is not available on this install.", 503)
        ip = _rate_bucket(_client_ip(request))
        if not _reserve_attempts([(ip, RATE_LIMIT)]):
            raise _plain("rate_limited", "Too many setup attempts. Wait a few minutes and try again.", 429)
        if not _tokens_match(body.token.strip(), configured_setup_token()):
            raise _plain("bad_token", "That setup code is not valid. Copy it from the deploy output for your host (Azure Outputs, CloudFormation Outputs, Cloud Shell, or the VM installer).", 401)
        _release_attempts([(ip, RATE_LIMIT)])
        _set_meta(db, META_STATUS, STATUS_UNLOCKED)
        if not _meta(db, META_MODE):
            _set_meta(db, META_MODE, "easy")
        db.commit()
    finally:
        db.close()
    session = _new_setup_session()
    response = JSONResponse({"ok": True, "step": STATUS_UNLOCKED, "mode": "easy"})
    response.set_cookie(
        SETUP_COOKIE,
        session,
        httponly=True,
        samesite="strict",
        secure=_cookie_secure(request),
        max_age=SESSION_TTL_SECONDS,
    )
    return response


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


@router.post("/api/setup/admin")
def create_admin(body: AdminBody, request: Request):
    import app.db as dbmod

    _require_setup_session(request)
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise _plain("bad_email", "Enter the first admin's email address.", 400)
    if len(body.password) < MIN_PASSWORD_LENGTH:
        raise _plain("short_password", "Use a password of at least 12 characters.", 400)
    db = dbmod.SessionLocal()
    try:
        _gone_if_complete(db)
        if setup_status(db) not in {STATUS_UNLOCKED, STATUS_ADMIN, STATUS_URL}:
            raise _plain("setup_locked", "Enter the setup code first.", 401)
        _set_meta(db, META_ADMIN_EMAIL, email)
        _set_meta(db, META_ADMIN_HASH, _hash_password(body.password))
        _set_meta(db, META_STATUS, STATUS_ADMIN)
        db.commit()
        return {"ok": True, "step": STATUS_ADMIN}
    finally:
        db.close()


def _valid_public_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.path not in {"", "/"}:
        return False
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    return True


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
        if setup_status(db) not in {STATUS_ADMIN, STATUS_URL}:
            raise _plain("need_admin", "Create the first admin before confirming the address.", 400)
        _set_meta(db, META_PUBLIC_URL, url)
        hosts = body.allowed_hosts.strip()
        if not hosts:
            host = urlparse(url).hostname or ""
            hosts = host
        if "*" in hosts:
            raise _plain("bad_hosts", "List exact host names only.", 400)
        _set_meta(db, META_ALLOWED_HOSTS, hosts)
        _set_meta(db, META_STATUS, STATUS_URL)
        db.commit()
        return {"ok": True, "step": STATUS_URL, "public_base_url": url}
    finally:
        db.close()


@router.post("/api/setup/advanced")
def advanced(body: AdvancedBody, request: Request):
    import app.db as dbmod

    _require_setup_session(request)
    db = dbmod.SessionLocal()
    try:
        _gone_if_complete(db)
        if _meta(db, META_MODE) != "advanced":
            raise _plain("easy_only", "Switch to Advanced setup to change these values.", 400)
        if body.backup_retention_days is not None and body.backup_retention_days < 1:
            raise _plain("bad_retention", "Backup retention must stay on.", 400)
        if body.public_base_url:
            url = body.public_base_url.strip().rstrip("/")
            if not _valid_public_url(url):
                raise _plain("bad_url", "Enter the SignOps address, starting with https:// or http://, with no path.", 400)
            _set_meta(db, META_PUBLIC_URL, url)
        if body.allowed_hosts is not None:
            if "*" in body.allowed_hosts:
                raise _plain("bad_hosts", "List exact host names only.", 400)
            _set_meta(db, META_ALLOWED_HOSTS, body.allowed_hosts.strip())
        if body.backup_retention_days is not None:
            _set_meta(db, META_BACKUP_DAYS, str(body.backup_retention_days))
        db.commit()
        return {"ok": True, "mode": "advanced"}
    finally:
        db.close()


@router.post("/api/setup/finish")
def finish(request: Request):
    import app.db as dbmod
    from app.config import get_settings as cached_settings

    _require_setup_session(request)
    db = dbmod.SessionLocal()
    try:
        _gone_if_complete(db)
        if setup_status(db) != STATUS_URL:
            raise _plain("incomplete", "Finish the earlier setup steps first.", 400)
        token = secrets.token_urlsafe(32)
        _write_secret_file(admin_token_path(), token)
        fingerprint = hashlib.sha256(configured_setup_token().encode()).hexdigest()
        _set_meta(db, META_TOKEN_FINGERPRINT, fingerprint)
        _set_meta(db, META_STATUS, STATUS_COMPLETE)
        db.commit()
    finally:
        db.close()
    cached_settings.cache_clear()
    settings = cached_settings()
    apply_setup_overlay(settings)
    # connect_guide imports setup_wizard, so this import stays local.
    from app.connect_guide import apply_connect_overlay

    apply_connect_overlay(settings)
    _setup_sessions.clear()
    _clear_persisted_setup_sessions()
    response = JSONResponse({
        "ok": True,
        "setup_complete": True,
        "admin_token": token,
        "prompt_sso": True,
        "message": "Setup is finished. Save the admin token in a password manager. Sign in at /login with the first admin email and password. Then switch to Microsoft or Google IT sign-in.",
    })
    response.delete_cookie(SETUP_COOKIE, secure=_cookie_secure(request))
    return response


class LocalLoginBody(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


@router.post("/api/local-login")
def local_login(body: LocalLoginBody, request: Request):
    """First-run local admin sign-in after the wizard completes. SSO remains the production path."""
    import app.db as dbmod
    from app import sso

    if sso.sso_enabled() and not sso.token_accepted():
        raise HTTPException(401, {"code": "signin_required", "message": "Sign in with your IT account."})
    ip = _rate_bucket(_client_ip(request))
    buckets = _login_buckets(ip)
    if not _reserve_attempts(buckets):
        raise _plain("rate_limited", "Too many sign-in attempts. Wait a few minutes and try again.", 429)
    if not _password_slots.acquire(blocking=False):
        raise _plain("rate_limited", "Too many sign-in attempts. Wait a few minutes and try again.", 429)
    try:
        db = dbmod.SessionLocal()
    except Exception:
        _password_slots.release()
        raise
    try:
        if setup_status(db) != STATUS_COMPLETE:
            _release_attempts(buckets)
            raise HTTPException(404, "Not Found")
        email = body.email.strip().lower()
        stored_email = _meta(db, META_ADMIN_EMAIL)
        stored_hash = _meta(db, META_ADMIN_HASH)
        email_ok = email.isascii() and stored_email.isascii() and hmac.compare_digest(email, stored_email)
        hash_to_check = stored_hash if email_ok and stored_hash else _DUMMY_PASSWORD_HASH
        password_ok = verify_password(body.password, hash_to_check)
        if not stored_email or not email_ok or not password_ok:
            raise _plain("bad_login", "That email or password is not valid.", 401)
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = time.time()
        # One session per browser: a new sign-in replaces whatever this browser held.
        drop_browser_session(db, request, LOCAL_COOKIE, local=True)
        replaced_sso = drop_browser_session(db, request, sso.SESSION_COOKIE, local=False)
        from app.models import ConsoleSession

        db.add(ConsoleSession(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            csrf_token=csrf,
            email=email,
            name=email,
            provider="local",
            subject=email,
            idp_role="admin",
            created_at=now,
            last_seen_at=now,
            expires_at=now + 8 * 3600,
        ))
        db.commit()
    finally:
        try:
            db.close()
        finally:
            _password_slots.release()
    _release_attempts(buckets)
    response = JSONResponse({"ok": True, "prompt_sso": True, "csrf_token": csrf}, headers={"Cache-Control": "no-store"})
    if replaced_sso:
        sso._clear_cookie(response, sso.SESSION_COOKIE)
    response.set_cookie(
        "signops_local",
        token,
        httponly=True,
        samesite="strict",
        secure=_cookie_secure(request),
        max_age=8 * 3600,
    )
    return response
