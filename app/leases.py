"""Cross-process lease locks (Phase 2: multi-worker lock and scheduled directory sync).

A lease is one row in ``app_leases`` keyed by name (``directory``, ``gmail_push``). Holding it
means: this owner, with this random token, until ``expires_at``. Every acquire, renew and
release is a single read-then-write inside ``BEGIN IMMEDIATE`` on its own connection. That makes
each one atomic across threads, uvicorn/gunicorn workers and separate processes that share the
SQLite file, and it never joins (or commits) the caller's transaction.

- The holder renews the lease from a heartbeat thread every ttl/3.
- A holder that dies (crash, kill -9, container restart) stops renewing. After at most one TTL,
  the next acquirer takes the lease over, and ``Lease.took_over_from`` says so (callers audit it).
- Renew and release check the token, so a holder whose lease expired can never extend or
  free a newer holder's lease.
- ``generation`` goes up on every acquire (a fencing counter).
- ``assert_held_in(session, lease, ttl=...)`` re-checks ownership inside the caller's own write
  transaction, and renews the lease there (token match). In SQLite, a transaction that has
  written holds the database write lock, so no takeover can commit between that check and the
  caller's COMMIT. A write phase longer than the TTL still commits, as long as nobody took
  the lease over before the write began.

Times are wall-clock epoch seconds (REAL), so every process on the host compares them the
same way. SignOps ships on one SQLite file per host; a lease is not meant to span hosts.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

log = logging.getLogger("signops.leases")

BUSY_TIMEOUT_MS = 10_000
MIN_TTL = 1.0  # seconds; settings clamp the production TTL much higher
# Stable 64-bit key space for pg_advisory_xact_lock (one key per lease name).
_LEASE_LOCK_NAMESPACE = b"signops:lease:"


class LeaseBusy(Exception):
    """Another live owner holds the lease."""


class LeaseDbBusy(LeaseBusy):
    """The database stayed write-locked past the busy timeout, so the lease couldn't be checked."""


class LeaseLost(Exception):
    """This owner's lease expired or was taken over; its work must not be committed."""


def default_owner() -> str:
    return f"{socket.gethostname()[:60]}:{os.getpid()}:{threading.get_ident()}"


@dataclass
class Lease:
    name: str
    owner: str
    token: str
    generation: int
    expires_at: float
    took_over_from: str | None = None  # the previous owner, if its lease had expired unreleased
    lost: threading.Event = field(default_factory=threading.Event, repr=False)


def _now() -> float:
    return time.time()


# SQLite result codes (the low byte of the extended code): SQLITE_BUSY, SQLITE_LOCKED.
_SQLITE_BUSY_CODES = (5, 6)
_SQLITE_BUSY_MESSAGES = ("database is locked", "database is busy", "database table is locked")


def is_db_busy(exc: BaseException) -> bool:
    """True only for SQLite's "database is locked/busy" OperationalError (a lock held past the
    busy timeout). Anything else (a missing table, a corrupt or read-only file, a disk error)
    is a real fault and must not be treated as a transient lock."""
    if not isinstance(exc, OperationalError):
        return False
    orig = getattr(exc, "orig", None)
    code = getattr(orig, "sqlite_errorcode", None)  # Python 3.11+
    if isinstance(code, int):
        return (code & 0xFF) in _SQLITE_BUSY_CODES
    msg = str(orig if orig is not None else exc).strip().lower()
    return msg.startswith(_SQLITE_BUSY_MESSAGES)


@contextmanager
def _busy_timeout(conn, busy_timeout_ms: int | None):
    """Use this busy timeout for one lease operation, then put the pooled connection's previous
    value back. The connection returns to the pool afterwards, and whoever checks it out next
    (a request session, the scheduler) must keep its own timeout, not inherit ours."""
    if conn.dialect.name != "sqlite":  # pragma: no cover - SignOps ships on SQLite
        yield
        return
    ms = BUSY_TIMEOUT_MS if busy_timeout_ms is None else busy_timeout_ms
    previous = conn.exec_driver_sql("PRAGMA busy_timeout").scalar()
    conn.exec_driver_sql(f"PRAGMA busy_timeout = {int(ms)}")
    try:
        yield
    finally:
        try:
            conn.exec_driver_sql(f"PRAGMA busy_timeout = {int(previous)}")
        except Exception:  # never mask the real outcome; drop the connection rather than pool it
            log.warning("lease: could not restore busy_timeout; discarding the connection")
            conn.invalidate()


def lease_advisory_lock_key(name: str) -> int:
    """Signed 64-bit key for ``pg_advisory_xact_lock`` (stable across processes)."""
    digest = hashlib.sha256(_LEASE_LOCK_NAMESPACE + name.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@contextmanager
def _write_txn(engine: Engine, busy_timeout_ms: int | None = None, *, lock_name: str | None = None):
    with engine.connect() as conn, _busy_timeout(conn, busy_timeout_ms):
        if conn.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.exec_driver_sql("COMMIT")
            except BaseException:
                conn.exec_driver_sql("ROLLBACK")
                raise
        else:
            # Postgres (and other dialects): one transactional unit per lease op.
            # Under READ COMMITTED two workers can both observe an expired/missing row;
            # an advisory lock serializes acquire (and the first INSERT) for that lease name.
            with conn.begin():
                if lock_name is not None and conn.dialect.name == "postgresql":
                    conn.execute(
                        text("SELECT pg_advisory_xact_lock(:k)"),
                        {"k": lease_advisory_lock_key(lock_name)},
                    )
                yield conn


def acquire(engine: Engine, name: str, *, ttl: float, owner: str | None = None, now: float | None = None,
            busy_timeout_ms: int | None = None) -> Lease:
    """Take the lease, or raise LeaseBusy if a live owner holds it (LeaseDbBusy if the database
    stays write-locked past the busy timeout). Any other OperationalError propagates as is."""
    ttl = max(float(ttl), MIN_TTL)
    owner = (owner or default_owner())[:200]
    try:
        with _write_txn(engine, busy_timeout_ms, lock_name=name) as conn:
            t = _now() if now is None else now
            row = conn.execute(
                text("SELECT owner, token, expires_at, generation FROM app_leases WHERE name = :n"), {"n": name}
            ).first()
            if row is not None and row.token and row.expires_at > t:
                raise LeaseBusy(name)
            token = secrets.token_hex(16)
            generation = (row.generation if row is not None else 0) + 1
            expires = t + ttl
            params = {"n": name, "o": owner, "k": token, "t": t, "e": expires, "g": generation}
            if row is None:
                conn.execute(text(
                    "INSERT INTO app_leases (name, owner, token, acquired_at, renewed_at, expires_at, generation) "
                    "VALUES (:n, :o, :k, :t, :t, :e, :g)"), params)
            else:
                # Atomic take-over: only win if the row is still free/expired under the lock.
                res = conn.execute(text(
                    "UPDATE app_leases SET owner = :o, token = :k, acquired_at = :t, renewed_at = :t, "
                    "expires_at = :e, generation = :g "
                    "WHERE name = :n AND (token = '' OR expires_at <= :t)"), params)
                if res.rowcount != 1:
                    raise LeaseBusy(name)
            took_over = row.owner if row is not None and row.token else None
    except IntegrityError as exc:
        # Two first-acquires raced past the SELECT (or advisory lock unavailable): treat as busy.
        raise LeaseBusy(name) from exc
    except OperationalError as exc:
        # Only a lock held past the busy timeout is "busy, try again". A missing table, a
        # read-only or corrupt file, or a disk error is a real fault: re-raise it so it surfaces
        # as an error instead of being reported to the admin as a transient lock.
        if is_db_busy(exc):
            raise LeaseDbBusy(name) from exc
        raise
    if took_over:
        log.warning("lease %s: previous owner %s expired without releasing; taken over", name, took_over)
    return Lease(name, owner, token, generation, expires, took_over_from=took_over)


def renew(engine: Engine, lease: Lease, *, ttl: float, now: float | None = None) -> bool:
    """Extend a lease this owner still holds. False = it expired or someone else holds it now
    (an expired lease is never revived, even if nobody took it). Database errors propagate."""
    ttl = max(float(ttl), MIN_TTL)
    with _write_txn(engine) as conn:
        t = _now() if now is None else now
        res = conn.execute(text(
            "UPDATE app_leases SET expires_at = :e, renewed_at = :t "
            "WHERE name = :n AND token = :k AND expires_at > :t"),
            {"n": lease.name, "k": lease.token, "t": t, "e": t + ttl})
        ok = res.rowcount == 1
    if ok:
        lease.expires_at = t + ttl
    return ok


def release(engine: Engine, lease: Lease) -> bool:
    """Free the lease if this owner still holds it (token match). Never frees a newer owner's."""
    with _write_txn(engine) as conn:
        res = conn.execute(text(
            "UPDATE app_leases SET owner = '', token = '', expires_at = 0 WHERE name = :n AND token = :k"),
            {"n": lease.name, "k": lease.token})
        return res.rowcount == 1


def is_held(engine: Engine, lease: Lease, *, now: float | None = None,
            busy_timeout_ms: int | None = None) -> bool:
    """True if this owner still holds the lease (token matches, not expired). Read-only.

    Waits up to the busy timeout if another connection holds the write lock. If the database is
    still locked after that, sqlalchemy's OperationalError propagates. Callers that guard a write
    with this must treat that as "not held" and skip the write (fail closed). The pooled
    connection gets its previous busy timeout back afterwards."""
    with engine.connect() as conn, _busy_timeout(conn, busy_timeout_ms):
        return _held(conn, lease, now)


def assert_held_in(db: Session, lease: Lease, *, ttl: float, now: float | None = None) -> None:
    """Fencing check inside the caller's transaction. Call it after the caller has written
    (so its connection holds the SQLite write lock), right before COMMIT.

    It renews the lease on the caller's own connection, matching on the token only. The heartbeat
    can't renew while the caller holds the write lock, so a long write phase can outlive
    ``expires_at``. That's fine: nobody can take the lease over without the write lock, and a
    takeover always changes the token. So the token still matching means nobody took over, and
    the renewal commits (or rolls back) with the caller's work. ``lease.lost`` is not trusted here:
    the heartbeat sets it when the lease merely expired, which this check can recover from.
    Raises LeaseLost if another owner holds the lease (the token no longer matches)."""
    ttl = max(float(ttl), MIN_TTL)
    t = _now() if now is None else now
    res = db.execute(
        text("UPDATE app_leases SET expires_at = :e, renewed_at = :t WHERE name = :n AND token = :k"),
        {"n": lease.name, "k": lease.token, "t": t, "e": t + ttl},
    )
    if res.rowcount != 1:
        lease.lost.set()
        raise LeaseLost(lease.name)
    lease.expires_at = t + ttl
    lease.lost.clear()


def _held(conn, lease: Lease, now: float | None) -> bool:
    t = _now() if now is None else now
    row = conn.execute(
        text("SELECT 1 FROM app_leases WHERE name = :n AND token = :k AND expires_at > :t"),
        {"n": lease.name, "k": lease.token, "t": t},
    ).first()
    return row is not None


class _Heartbeat(threading.Thread):
    def __init__(self, engine: Engine, lease: Lease, ttl: float):
        super().__init__(name=f"signops-lease-{lease.name}", daemon=True)
        self.engine, self.lease, self.ttl = engine, lease, ttl
        self.interval = max(ttl / 3.0, 0.05)
        self.stopped = threading.Event()

    def run(self) -> None:
        while not self.stopped.wait(self.interval):
            try:
                if not renew(self.engine, self.lease, ttl=self.ttl):
                    log.error("lease %s lost (expired or taken over); the holder's work will not commit",
                              self.lease.name)
                    self.lease.lost.set()
                    return
            except Exception as exc:  # transient (e.g. database busy): retry until the lease runs out
                log.warning("lease %s: renew failed (%s); retrying", self.lease.name, type(exc).__name__)
                if _now() >= self.lease.expires_at:
                    self.lease.lost.set()
                    return

    def stop(self) -> None:
        self.stopped.set()
        if self.is_alive() and self is not threading.current_thread():
            self.join(timeout=max(self.interval * 2, 1.0))


@contextmanager
def keep(engine: Engine, lease: Lease, *, ttl: float) -> Iterator[Lease]:
    """Renew an acquired lease in the background, and always release it on exit."""
    beat = _Heartbeat(engine, lease, max(float(ttl), MIN_TTL))
    beat.start()
    try:
        yield lease
    finally:
        beat.stop()
        try:
            release(engine, lease)
        except Exception as exc:  # it expires on its own after the TTL
            log.warning("lease %s: release failed (%s); it expires after the TTL", lease.name, type(exc).__name__)


@contextmanager
def hold(engine: Engine, name: str, *, ttl: float, owner: str | None = None) -> Iterator[Lease]:
    """Acquire (or raise LeaseBusy), renew in the background, and always release on exit."""
    lease = acquire(engine, name, ttl=ttl, owner=owner)
    with keep(engine, lease, ttl=ttl):
        yield lease
