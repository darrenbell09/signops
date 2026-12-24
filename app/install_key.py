"""A random per-install secret, and purpose-bound keys derived from it.

There is no other server secret to reuse: everything else SignOps holds is either a credential
supplied by the operator (env vars, key files) or a hash. So the first use generates 32 random
bytes in ``data/install.key`` (``SIGNOPS_INSTALL_KEY_FILE`` to move it), owner-only (0600), and
each feature asks for its own key with ``derive_key("<purpose>")``. Derivation is
HMAC-SHA256(master, "signops/v1/" + purpose), so keys for different purposes are independent
and a new purpose never reuses another's key.

The file is created atomically (written to a private temp file, then hard-linked into place,
which fails if another worker won the race), so every worker and process on one install ends
up with the same key. On Postgres (``DATABASE_URL``), the master is also stored in
``app_meta`` so every process sharing that database uses one key; the local file is only a cache.
Neither the master nor a derived key is ever logged or put in an error message. Today the only
use is pseudonymising pending-login partitions (app/sso.py), whose rows live 10 minutes: losing
the file while SignOps is stopped is harmless on SQLite (a new one is generated on the next
sign-in), and it doesn't need to be in backups. Deleting it while workers run is also safe but
not clean on SQLite: each worker keeps the key it cached, and a worker that starts (or first
uses the key) afterwards makes a new one, so workers disagree on partitions until all restart.
That only weakens fair eviction of pending logins; nothing is exposed. Console sessions and
employee data never depend on this key.

Fail closed: a file that isn't exactly 32 bytes (short or long) is refused, and so is a relative
``SIGNOPS_INSTALL_KEY_FILE`` (it would silently depend on each worker's working directory). A
path that can't be read or created at all (a directory, a dangling symlink, a permission error)
raises the same ``InstallKeyError``, so sign-in answers 503 rather than a bare 500. On POSIX an
existing file with any group or other permission bit set is used but logged (path only). On
Windows the file gets the ACL inherited from its folder, so keep ``data/`` (or the configured
folder) restricted to the service account.

A broken key is never cached: every use reads the file again, so fixing (or deleting) it takes
effect on the next sign-in without a restart. Its log lines are throttled instead
(``log_throttled``): the same message for the same file is logged at most once per
``LOG_REPEAT_SECONDS``, with a count of what was held back since the last report. Held-back
counts are never lost: when attempts stop, a timer reports the count once the window ends; a
successful read reports it before resetting; and shutdown reports whatever is left
(``flush_held_back``).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import stat
import secrets
import threading
import time
from pathlib import Path

from app.config import DATA_DIR, get_settings

log = logging.getLogger("signops.install_key")

MASTER_BYTES = 32
DOMAIN = b"signops/v1/"

_masters: dict[str, bytes] = {}  # path -> master; rotation = replace the file and restart
_lock = threading.Lock()

LOG_REPEAT_SECONDS = 300.0
_now = time.monotonic
# (path, line) -> [when last reported, how many held back since, logger, level]. Bounded: one
# entry per message and key path, and a successful read drops the path's entries.
_logged: dict[tuple[str, str], list] = {}
_log_lock = threading.Lock()
HELD_BACK_FORMAT = "%s (%d more like this since the last report)"


def _daemon_timer(delay: float, fn, *args: object) -> threading.Timer:
    timer = threading.Timer(delay, fn, args)
    timer.daemon = True  # never keeps the process alive; shutdown flushes instead
    timer.start()
    return timer


_start_timer = _daemon_timer  # replaced in tests


class InstallKeyError(RuntimeError):
    def __init__(self, message: str, path: Path | None = None) -> None:
        super().__init__(message)
        self.path = path


def log_throttled(logger: logging.Logger, level: int, path: Path | None, msg: str, *args: object) -> None:
    """Log `msg % args` unless the same line for the same key file was logged in the last
    LOG_REPEAT_SECONDS. A broken key is re-read on every sign-in attempt (so a fix is picked up
    at once), and without this each attempt would add an error and a permissions warning."""
    line = msg % args if args else msg
    entry = (str(path), line)
    now = _now()
    with _log_lock:
        last = _logged.get(entry)
        if last is not None and now - last[0] < LOG_REPEAT_SECONDS:
            last[1] += 1
            if last[1] == 1:  # first one held back in this window: report it when the window ends
                _start_timer(max(0.0, last[0] + LOG_REPEAT_SECONDS - now), _flush_entry, entry, last[0])
            return
        held_back = last[1] if last is not None else 0
        _logged[entry] = [now, 0, logger, level]
    if held_back:
        logger.log(level, HELD_BACK_FORMAT, line, held_back)
    else:
        logger.log(level, "%s", line)


def _flush_entry(entry: tuple[str, str], when: float) -> None:
    """Timer: the window that started at `when` has ended; report what it held back, if no
    newer report (or reset) has already done so."""
    with _log_lock:
        last = _logged.get(entry)
        if last is None or last[0] != when or not last[1]:
            return
        held_back, logger, level = last[1], last[2], last[3]
        _logged[entry] = [_now(), 0, logger, level]  # a new window: the next repeat waits again
    logger.log(level, HELD_BACK_FORMAT, entry[1], held_back)


def flush_held_back() -> None:
    """Report every held-back count now (at shutdown), so none is silently lost."""
    with _log_lock:
        due = [(e, v[1], v[2], v[3]) for e, v in _logged.items() if v[1]]
        for e, *_ in due:
            _logged[e][1] = 0
    for e, n, logger, level in due:
        logger.log(level, HELD_BACK_FORMAT, e[1], n)


def _reset_log_throttle(path: Path) -> None:
    with _log_lock:
        gone = [(e, _logged.pop(e)) for e in [e for e in _logged if e[0] == str(path)]]
    for e, (_, n, logger, level) in gone:
        if n:  # report what was held back before forgetting it
            logger.log(level, HELD_BACK_FORMAT, e[1], n)


def key_path() -> Path:
    configured = get_settings().signops_install_key_file.strip()
    if not configured:
        return DATA_DIR / "install.key"
    if "\0" in configured:
        # Not a path any OS accepts (open() raises ValueError, not OSError). Refuse it the same
        # way as a relative path: at startup, and as a 503 (not a 500) on sign-in.
        raise InstallKeyError("SIGNOPS_INSTALL_KEY_FILE contains a NUL character", None)
    path = Path(configured)
    if not path.is_absolute():
        # Relative to what? Each worker's working directory, so workers could end up with
        # different keys (or write one somewhere unprotected). Refuse rather than guess.
        raise InstallKeyError(f"SIGNOPS_INSTALL_KEY_FILE must be an absolute path, got {configured!r}", path)
    return path


def startup_check() -> None:
    """Raise at startup for a bad SIGNOPS_INSTALL_KEY_FILE instead of failing on first sign-in."""
    key_path()


def _read(path: Path) -> bytes:
    with open(path, "rb") as f:
        mode = os.fstat(f.fileno()).st_mode
        data = f.read(MASTER_BYTES + 1)  # one extra byte is enough to tell "too long"
    if os.name == "posix" and mode & (stat.S_IRWXG | stat.S_IRWXO):
        # Path only: never the content. Used anyway (refusing would just take sign-in down).
        log_throttled(log, logging.WARNING, path,
                      "install key %s is accessible to group or others; run chmod 600 on it", path)
    if len(data) != MASTER_BYTES:
        # Never include the content: it is (or was meant to be) a secret.
        raise InstallKeyError(f"{path} is not a SignOps install key (expected {MASTER_BYTES} bytes); "
                              "stop SignOps and delete it to have a new one generated", path)
    return data


# Shared across processes when DATABASE_URL is Postgres (pending-partition HMAC only).
INSTALL_KEY_META = "install_key:master"


def _create(path: Path, master: bytes | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = master if master is not None else secrets.token_bytes(MASTER_BYTES)
    if len(payload) != MASTER_BYTES:
        raise ValueError("install key master must be exactly MASTER_BYTES")
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)  # atomic and never overwrites: a concurrent winner keeps its key
        except FileExistsError:
            pass
        except OSError:  # no hard links on this filesystem: exclusive create instead
            try:
                out = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                return
            with os.fdopen(out, "wb") as f:
                f.write(tmp.read_bytes())
                f.flush()
                os.fsync(f.fileno())
    finally:
        tmp.unlink(missing_ok=True)


def _postgres_shared_store() -> bool:
    """True when the live engine is Postgres (shared master across processes)."""
    try:
        from app.db import engine

        return engine.dialect.name == "postgresql"
    except Exception:
        return False


def _load_master_from_db() -> bytes | None:
    from sqlalchemy import text

    from app.db import engine

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT value FROM app_meta WHERE key = :k"), {"k": INSTALL_KEY_META}
        ).first()
    if not row or not row[0]:
        return None
    try:
        data = bytes.fromhex(str(row[0]).strip())
    except ValueError:
        return None
    if len(data) != MASTER_BYTES:
        return None
    return data


def _store_master_in_db(master: bytes) -> bytes:
    """Insert-or-keep the master in app_meta; return the row that won (race-safe)."""
    from datetime import datetime, timezone

    from sqlalchemy import text

    from app.db import engine

    hex_val = master.hex()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app_meta (key, value, created_at) VALUES (:k, :v, :t) "
                "ON CONFLICT (key) DO NOTHING"
            ),
            {"k": INSTALL_KEY_META, "v": hex_val, "t": datetime.now(timezone.utc)},
        )
        row = conn.execute(
            text("SELECT value FROM app_meta WHERE key = :k"), {"k": INSTALL_KEY_META}
        ).one()
    data = bytes.fromhex(str(row[0]).strip())
    if len(data) != MASTER_BYTES:
        raise InstallKeyError(
            f"app_meta {INSTALL_KEY_META} is not a SignOps install key "
            f"(expected {MASTER_BYTES} bytes)",
            None,
        )
    return data


def _master_from_shared_db(path: Path) -> bytes | None:
    """Load or create the master in Postgres app_meta; optionally mirror to the local file."""
    if not _postgres_shared_store():
        return None
    try:
        master = _load_master_from_db()
        if master is None:
            try:
                seed = _read(path)
            except (FileNotFoundError, InstallKeyError, OSError, ValueError):
                seed = secrets.token_bytes(MASTER_BYTES)
            master = _store_master_in_db(seed)
        try:
            if not path.is_file():
                _create(path, master)
        except (OSError, ValueError):
            # File is only a per-instance cache when Postgres holds the source of truth.
            pass
        return master
    except InstallKeyError:
        raise
    except Exception as exc:
        # Table missing before init_db, transient DB error: fall back to the file path.
        log_throttled(
            log,
            logging.WARNING,
            path,
            "install key: shared Postgres store unavailable (%s); using local file",
            type(exc).__name__,
        )
        return None


def _master() -> bytes:
    path = key_path()
    with _lock:
        cached = _masters.get(str(path))
        if cached is not None:
            return cached
        shared = _master_from_shared_db(path)
        if shared is not None:
            _masters[str(path)] = shared
            _reset_log_throttle(path)
            return shared
        try:
            try:
                master = _read(path)
            except FileNotFoundError:
                _create(path)
                master = _read(path)  # a dangling symlink still isn't there: OSError below
        except (OSError, ValueError) as exc:
            # A directory, a dangling symlink, no permission, a read-only folder (OSError), or a
            # path the OS rejects outright (ValueError): as unusable as a corrupt file, so the
            # same error (and 503) rather than a bare 500. strerror only: the OS message, never
            # content.
            reason = getattr(exc, "strerror", None) or type(exc).__name__
            raise InstallKeyError(f"cannot read or create the SignOps install key {path}: {reason}", path) from None
        _masters[str(path)] = master
        _reset_log_throttle(path)
        return master


def derive_key(purpose: str) -> bytes:
    """A 32-byte key for one purpose, e.g. "sso/pending-partition". Never log it."""
    if not purpose:
        raise ValueError("purpose is required")
    return hmac.new(_master(), DOMAIN + purpose.encode(), hashlib.sha256).digest()
