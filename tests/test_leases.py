"""Phase 2: cross-process lease lock (app/leases.py)."""

import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app import leases

ROOT = Path(__file__).resolve().parents[1]


def make_engine(path):
    from app import models
    from app.db import Base

    assert models.AppLease.__tablename__ in Base.metadata.tables  # importing models registers the tables
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return engine


@pytest.fixture()
def db_file(tmp_path):
    path = tmp_path / "leases.db"
    make_engine(path).dispose()
    return path


@pytest.fixture()
def engine(db_file):
    eng = make_engine(db_file)
    yield eng
    eng.dispose()


def row(engine, name="directory"):
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM app_leases WHERE name = :n"), {"n": name}).mappings().first()


# ---- acquire / renew / release ----------------------------------------------------------


def test_acquire_then_busy_then_release_frees_it(engine):
    a = leases.acquire(engine, "directory", ttl=60, owner="a")
    assert a.generation == 1 and a.took_over_from is None and leases.is_held(engine, a)
    with pytest.raises(leases.LeaseBusy):
        leases.acquire(engine, "directory", ttl=60, owner="b")
    assert leases.release(engine, a) is True
    assert row(engine)["token"] == "" and row(engine)["expires_at"] == 0
    b = leases.acquire(engine, "directory", ttl=60, owner="b")
    assert b.generation == 2 and b.took_over_from is None  # a released: not a takeover
    assert not leases.is_held(engine, a) and leases.is_held(engine, b)


def test_names_are_independent(engine):
    leases.acquire(engine, "directory", ttl=60, owner="a")
    leases.acquire(engine, "gmail_push", ttl=60, owner="b")  # no LeaseBusy


def test_renew_extends_and_only_the_holder_can(engine):
    t0 = time.time()
    a = leases.acquire(engine, "directory", ttl=60, owner="a", now=t0)
    assert leases.renew(engine, a, ttl=60, now=t0 + 30) is True
    assert row(engine)["expires_at"] == pytest.approx(t0 + 90)
    forged = leases.Lease("directory", "a", "not-the-token", a.generation, a.expires_at)
    assert leases.renew(engine, forged, ttl=60, now=t0 + 31) is False
    assert leases.release(engine, forged) is False
    assert leases.is_held(engine, a)


def test_expired_lease_is_taken_over_and_recorded(engine):
    t0 = time.time()
    a = leases.acquire(engine, "directory", ttl=30, owner="crashed-worker", now=t0)
    with pytest.raises(leases.LeaseBusy):
        leases.acquire(engine, "directory", ttl=30, owner="b", now=t0 + 29)
    b = leases.acquire(engine, "directory", ttl=30, owner="b", now=t0 + 31)
    assert b.took_over_from == "crashed-worker" and b.generation == a.generation + 1
    # The old holder can neither revive nor free the new holder's lease.
    assert leases.renew(engine, a, ttl=30, now=t0 + 32) is False
    assert leases.release(engine, a) is False
    assert row(engine)["owner"] == "b"


def test_an_expired_lease_is_never_revived_even_if_nobody_took_it(engine):
    t0 = time.time()
    a = leases.acquire(engine, "directory", ttl=30, owner="a", now=t0)
    assert leases.renew(engine, a, ttl=30, now=t0 + 31) is False


def test_assert_held_in_fences_the_callers_transaction(engine):
    a = leases.acquire(engine, "directory", ttl=60, owner="a")
    s = sessionmaker(bind=engine)()
    try:
        leases.assert_held_in(s, a, ttl=60)  # still ours: no error
        s.commit()
        with engine.begin() as conn:  # someone expires it and takes it over
            conn.execute(text("UPDATE app_leases SET expires_at = 0 WHERE name = 'directory'"))
        b = leases.acquire(engine, "directory", ttl=60, owner="b")
        with pytest.raises(leases.LeaseLost):
            leases.assert_held_in(s, a, ttl=60)
        assert a.lost.is_set()
        s.rollback()
        assert leases.is_held(engine, b) and row(engine)["owner"] == "b"  # b's lease untouched
    finally:
        s.close()


def test_assert_held_in_renews_an_expired_lease_nobody_took_over(engine):
    """Devin #32 follow-up 1: the fence matches the token only. An expired lease that nobody took
    over (a long write phase, a paused holder) is renewed in the caller's transaction, even when
    the heartbeat already flagged it lost."""
    t0 = time.time()
    a = leases.acquire(engine, "directory", ttl=30, owner="a", now=t0)
    a.lost.set()  # the heartbeat gave up: the lease expired
    s = sessionmaker(bind=engine)()
    try:
        leases.assert_held_in(s, a, ttl=30, now=t0 + 100)  # 70 s past expiry, same token
        assert not a.lost.is_set() and a.expires_at == pytest.approx(t0 + 130)
        s.commit()
    finally:
        s.close()
    r = row(engine)
    assert r["owner"] == "a" and r["expires_at"] == pytest.approx(t0 + 130)
    assert r["renewed_at"] == pytest.approx(t0 + 100) and r["generation"] == a.generation
    with pytest.raises(leases.LeaseBusy):
        leases.acquire(engine, "directory", ttl=30, owner="b", now=t0 + 101)


def test_assert_held_in_renewal_rolls_back_with_the_callers_work(engine):
    t0 = time.time()
    a = leases.acquire(engine, "directory", ttl=30, owner="a", now=t0)
    s = sessionmaker(bind=engine)()
    try:
        leases.assert_held_in(s, a, ttl=30, now=t0 + 100)
        s.rollback()
    finally:
        s.close()
    assert row(engine)["expires_at"] == pytest.approx(t0 + 30)  # renewal not committed


def test_assert_held_in_holds_the_write_lock_so_no_takeover_can_slip_in(engine, db_file):
    t0 = time.time()
    a = leases.acquire(engine, "directory", ttl=30, owner="a", now=t0)
    s = sessionmaker(bind=engine)()
    try:
        leases.assert_held_in(s, a, ttl=30, now=t0 + 100)  # expired, renewed, not yet committed
        with pytest.raises(leases.LeaseDbBusy):  # a would-be taker can't even look until COMMIT
            leases.acquire(engine, "directory", ttl=30, owner="b", busy_timeout_ms=50)
        s.commit()
    finally:
        s.close()
    with pytest.raises(leases.LeaseBusy):
        leases.acquire(engine, "directory", ttl=30, owner="b", now=t0 + 101)


def test_assert_held_in_refuses_after_a_takeover_even_without_the_lost_flag(engine):
    t0 = time.time()
    a = leases.acquire(engine, "directory", ttl=30, owner="a", now=t0)
    b = leases.acquire(engine, "directory", ttl=30, owner="b", now=t0 + 31)
    assert not a.lost.is_set()
    s = sessionmaker(bind=engine)()
    try:
        with pytest.raises(leases.LeaseLost):
            leases.assert_held_in(s, a, ttl=30, now=t0 + 32)
        s.rollback()
    finally:
        s.close()
    assert a.lost.is_set() and row(engine)["token"] == b.token
    assert row(engine)["expires_at"] == pytest.approx(t0 + 61)  # b's expiry unchanged


def test_a_write_locked_database_raises_lease_db_busy(engine, db_file):
    holder = sqlite3.connect(db_file, timeout=0.05)
    holder.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(leases.LeaseDbBusy):
            leases.acquire(engine, "directory", ttl=60, owner="a", busy_timeout_ms=50)
    finally:
        holder.rollback()
        holder.close()
    assert isinstance(leases.LeaseDbBusy("x"), leases.LeaseBusy)  # callers that only know LeaseBusy still refuse
    leases.acquire(engine, "directory", ttl=60, owner="a")


# ---- heartbeat ---------------------------------------------------------------------------


def test_heartbeat_keeps_the_lease_alive_past_its_ttl_and_releases_on_exit(engine):
    with leases.hold(engine, "directory", ttl=1, owner="a") as lease:
        time.sleep(2.5)  # 2.5 TTLs
        assert leases.is_held(engine, lease) and not lease.lost.is_set()
        with pytest.raises(leases.LeaseBusy):
            leases.acquire(engine, "directory", ttl=1, owner="b")
    assert row(engine)["token"] == ""
    leases.acquire(engine, "directory", ttl=1, owner="b")


def test_heartbeat_flags_a_lost_lease(engine):
    with leases.hold(engine, "directory", ttl=1, owner="a") as lease:
        with engine.begin() as conn:
            conn.execute(text("UPDATE app_leases SET expires_at = 0 WHERE name = 'directory'"))
        b = leases.acquire(engine, "directory", ttl=60, owner="b")
        assert lease.lost.wait(3), "the heartbeat should notice the takeover"
    assert leases.is_held(engine, b)  # releasing the lost lease never frees b's


def test_release_on_exception(engine):
    with pytest.raises(RuntimeError):
        with leases.hold(engine, "directory", ttl=60, owner="a"):
            raise RuntimeError("boom")
    leases.acquire(engine, "directory", ttl=60, owner="b")


# ---- concurrency -------------------------------------------------------------------------


def test_thread_race_with_separate_engines_has_exactly_one_winner(db_file):
    n = 8
    engines = [make_engine(db_file) for _ in range(n)]
    barrier = threading.Barrier(n)
    won, busy, errors = [], [], []

    def attempt(i):
        barrier.wait()
        try:
            won.append(leases.acquire(engines[i], "directory", ttl=60, owner=f"t{i}"))
        except leases.LeaseBusy:
            busy.append(i)
        except Exception as exc:  # pragma: no cover - fails the test below
            errors.append(exc)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(won) == 1 and len(busy) == n - 1
    assert row(engines[0])["owner"] == won[0].owner and won[0].generation == 1
    for e in engines:
        e.dispose()


ACQUIRE_SCRIPT = """
import sys, time
from sqlalchemy import create_engine
from app import leases
engine = create_engine("sqlite:///" + sys.argv[1])
start = float(sys.argv[2])
while time.time() < start:
    time.sleep(0.002)
try:
    lease = leases.acquire(engine, "directory", ttl=float(sys.argv[3]), owner=sys.argv[4])
except leases.LeaseBusy:
    print("busy")
else:
    print("won")
    if sys.argv[5] == "crash":
        sys.stdout.flush()
        import os
        os._exit(0)  # no release: like kill -9 or a container restart
"""


def _spawn(args):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("SIGNOPS_", "DATABASE_URL"))}
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.Popen([sys.executable, "-c", ACQUIRE_SCRIPT, *args], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_process_race_has_exactly_one_winner(db_file):
    start = time.time() + 2.0  # all processes are up and waiting by then
    procs = [_spawn([str(db_file), str(start), "60", f"p{i}", "hold"]) for i in range(5)]
    results = []
    for p in procs:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err
        results.append(out.strip())
    assert sorted(results) == ["busy"] * 4 + ["won"]


def test_crashed_process_lease_is_busy_until_ttl_then_taken_over(engine, db_file):
    p = _spawn([str(db_file), "0", "30", "dead-worker", "crash"])
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0 and out.strip() == "won", err
    with pytest.raises(leases.LeaseBusy):
        leases.acquire(engine, "directory", ttl=30, owner="b")
    b = leases.acquire(engine, "directory", ttl=30, owner="b", now=time.time() + 31)
    assert b.took_over_from == "dead-worker" and b.generation == 2


# ---- is_held when the database is busy ------------------------------------------------------


def _hold_exclusive(db_file, seconds):
    """Another process-like connection holds the SQLite write lock (blocks readers too, in the
    rollback-journal mode SignOps uses) for `seconds`."""
    ready = threading.Event()

    def run():
        conn = sqlite3.connect(db_file, timeout=0, isolation_level=None)
        conn.execute("BEGIN EXCLUSIVE")
        ready.set()
        time.sleep(seconds)
        conn.execute("COMMIT")
        conn.close()

    t = threading.Thread(target=run)
    t.start()
    assert ready.wait(5)
    return t


def _no_wait_engine(db_file):
    """Fresh connection per checkout (no pooled busy_timeout left over from acquire), and a driver
    default of not waiting at all, so only is_held's own busy timeout can make it wait."""
    from sqlalchemy.pool import NullPool

    return create_engine(f"sqlite:///{db_file}", poolclass=NullPool,
                         connect_args={"check_same_thread": False, "timeout": 0})


def test_is_held_waits_out_a_short_write_lock(db_file):
    """is_held sets its own busy timeout, so a brief lock is waited out instead of raising, even
    on a connection whose driver default is not to wait at all."""
    eng = _no_wait_engine(db_file)
    try:
        lease = leases.acquire(eng, "directory", ttl=30, owner="a")
        t = _hold_exclusive(db_file, 0.3)
        assert leases.is_held(eng, lease)
        t.join()
    finally:
        eng.dispose()


def test_is_held_raises_when_the_lock_outlasts_the_busy_timeout(db_file):
    from sqlalchemy.exc import OperationalError

    eng = _no_wait_engine(db_file)
    try:
        lease = leases.acquire(eng, "directory", ttl=30, owner="a")
        t = _hold_exclusive(db_file, 0.5)
        with pytest.raises(OperationalError):
            leases.is_held(eng, lease, busy_timeout_ms=50)
        t.join()
        assert leases.is_held(eng, lease)
    finally:
        eng.dispose()


# ---- busy_timeout is restored on the pooled connection ---------------------------------------


def _one_connection_engine(db_file, timeout_s):
    """A pool of exactly one connection, so every checkout is the same DBAPI connection, with a
    driver busy timeout of `timeout_s` (pysqlite sets PRAGMA busy_timeout from it)."""
    from sqlalchemy.pool import QueuePool

    return create_engine(f"sqlite:///{db_file}", poolclass=QueuePool, pool_size=1, max_overflow=0,
                         connect_args={"check_same_thread": False, "timeout": timeout_s})


def _pooled_busy_timeout(eng):
    with eng.connect() as conn:
        return conn.exec_driver_sql("PRAGMA busy_timeout").scalar(), conn.connection.dbapi_connection


def test_lease_calls_restore_the_pooled_connections_busy_timeout(db_file):
    """Devin #35 follow-up: is_held (and acquire/renew/release) set their own busy timeout for the
    lease query, then put the connection's previous value back before it returns to the pool, so
    the next user of that pooled connection keeps its own timeout (here the driver's 250 ms)."""
    eng = _one_connection_engine(db_file, 0.25)
    try:
        before, dbapi = _pooled_busy_timeout(eng)
        assert before == 250
        lease = leases.acquire(eng, "directory", ttl=30, owner="a")
        assert _pooled_busy_timeout(eng) == (250, dbapi)
        assert leases.is_held(eng, lease)
        assert leases.is_held(eng, lease, busy_timeout_ms=1234)
        assert _pooled_busy_timeout(eng) == (250, dbapi)
        assert leases.renew(eng, lease, ttl=30)
        assert leases.release(eng, lease)
        assert _pooled_busy_timeout(eng) == (250, dbapi)
    finally:
        eng.dispose()


def test_busy_timeout_is_restored_even_when_is_held_times_out(db_file):
    from sqlalchemy.exc import OperationalError

    eng = _one_connection_engine(db_file, 0)
    try:
        lease = leases.acquire(eng, "directory", ttl=30, owner="a")
        t = _hold_exclusive(db_file, 0.5)
        with pytest.raises(OperationalError) as err:
            leases.is_held(eng, lease, busy_timeout_ms=50)
        assert leases.is_db_busy(err.value)
        t.join()
        assert _pooled_busy_timeout(eng)[0] == 0
    finally:
        eng.dispose()


def test_is_db_busy_matches_only_sqlite_busy_or_locked():
    """gmail_push fails closed (lease_lost) only for these; every other OperationalError re-raises."""
    from sqlalchemy.exc import OperationalError

    def op(orig):
        return OperationalError("SELECT 1", {}, orig)

    busy = sqlite3.OperationalError("database is locked")
    if hasattr(busy, "sqlite_errorcode"):
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
    assert leases.is_db_busy(op(busy))
    assert leases.is_db_busy(op(Exception("database table is locked")))
    io = sqlite3.OperationalError("disk I/O error")
    if hasattr(io, "sqlite_errorcode"):
        io.sqlite_errorcode = sqlite3.SQLITE_IOERR
    assert not leases.is_db_busy(op(io))
    assert not leases.is_db_busy(op(Exception("no such table: app_leases")))
    assert not leases.is_db_busy(op(Exception("attempt to write a readonly database")))
    assert not leases.is_db_busy(RuntimeError("database is locked"))  # not an OperationalError


# ---- Devin #36 follow-ups: test gaps and acquire's error mapping ---------------------------------


def _real_sqlite_error(eng, sql):
    from sqlalchemy.exc import OperationalError

    with pytest.raises(OperationalError) as err:
        with eng.connect() as conn:
            conn.exec_driver_sql(sql)
    return err.value


def test_is_db_busy_on_real_sqlite_errors(engine, db_file):
    """Real driver errors, not hand-built ones: on Python 3.11+ these carry sqlite_errorcode, so
    a version that treated any errorcode as busy would fail here."""
    missing = _real_sqlite_error(engine, "SELECT * FROM no_such_table")
    ro = create_engine(f"sqlite:///file:{db_file}?mode=ro&uri=true")
    try:
        readonly = _real_sqlite_error(ro, "DELETE FROM app_leases")
    finally:
        ro.dispose()
    if sys.version_info >= (3, 11):
        assert missing.orig.sqlite_errorcode == sqlite3.SQLITE_ERROR
        assert readonly.orig.sqlite_errorcode & 0xFF == sqlite3.SQLITE_READONLY
    assert not leases.is_db_busy(missing)
    assert not leases.is_db_busy(readonly)

    eng = _no_wait_engine(db_file)
    holder = sqlite3.connect(db_file, timeout=0, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        locked = _real_sqlite_error(eng, "SELECT * FROM app_leases")
    finally:
        holder.execute("ROLLBACK")
        holder.close()
        eng.dispose()
    if sys.version_info >= (3, 11):
        assert locked.orig.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY
    assert leases.is_db_busy(locked)


def test_acquire_re_raises_errors_that_are_not_a_busy_database(tmp_path, engine, db_file):
    """Only a lock held past the busy timeout becomes LeaseDbBusy ("try again"); a missing table
    or a read-only database is a real fault and propagates unchanged."""
    from sqlalchemy.exc import OperationalError

    empty = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")  # no app_leases table
    try:
        with pytest.raises(OperationalError) as err:
            leases.acquire(empty, "directory", ttl=60, owner="a")
        assert not isinstance(err.value, leases.LeaseBusy) and "no such table" in str(err.value)
    finally:
        empty.dispose()
    ro = create_engine(f"sqlite:///file:{db_file}?mode=ro&uri=true")
    try:
        with pytest.raises(OperationalError, match="readonly"):
            leases.acquire(ro, "directory", ttl=60, owner="a")
    finally:
        ro.dispose()
    assert leases.acquire(engine, "directory", ttl=60, owner="a").generation == 1  # healthy DB still works


def test_a_failed_busy_timeout_restore_discards_the_pooled_connection(db_file, caplog):
    """If putting the previous busy_timeout back fails, the connection must not go back to the
    pool carrying the lease's timeout: it's invalidated and the next checkout is a fresh one
    with the driver's own timeout. The lease operation's own result is not masked."""
    from sqlalchemy import event

    eng = _one_connection_engine(db_file, 0.25)
    try:
        _, first = _pooled_busy_timeout(eng)
        state = {"fail": True}

        def fail_restore(conn, cursor, statement, params, context, executemany):
            if state["fail"] and statement.strip() == "PRAGMA busy_timeout = 250":
                state["fail"] = False
                raise sqlite3.OperationalError("simulated restore failure")

        event.listen(eng, "before_cursor_execute", fail_restore)
        with caplog.at_level("WARNING", logger=leases.log.name):
            lease = leases.acquire(eng, "directory", ttl=30, owner="a")
        assert lease.generation == 1 and row(eng)["token"] == lease.token
        assert not state["fail"]  # the restore was attempted and failed
        assert "could not restore busy_timeout" in caplog.text
        timeout, second = _pooled_busy_timeout(eng)
        assert second is not first  # the old connection was discarded, not pooled
        assert timeout == 250  # and the fresh one has the driver's timeout, not the lease's
    finally:
        eng.dispose()


# ---- Postgres advisory lock / IntegrityError path ----------------------------------------------


def test_lease_advisory_lock_key_is_stable_and_signed():
    a = leases.lease_advisory_lock_key("directory")
    b = leases.lease_advisory_lock_key("directory")
    c = leases.lease_advisory_lock_key("gmail_push")
    assert a == b and a != c
    assert isinstance(a, int) and -(2**63) <= a < 2**63


def test_postgres_acquire_takes_advisory_lock(monkeypatch):
    """Under PostgreSQL, acquire must serialize on pg_advisory_xact_lock before the SELECT."""
    from types import SimpleNamespace

    statements = []

    class FakeResult:
        def __init__(self, row=None, rowcount=1):
            self._row, self.rowcount = row, rowcount

        def first(self):
            return self._row

    class FakeConn:
        dialect = SimpleNamespace(name="postgresql")

        def execute(self, statement, params=None):
            sql = str(statement)
            statements.append((sql, params))
            if "pg_advisory_xact_lock" in sql:
                return FakeResult()
            if "SELECT owner, token" in sql:
                return FakeResult(None)
            return FakeResult(rowcount=1)

        def begin(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeEngine:
        def connect(self):
            return FakeConn()

    lease = leases.acquire(FakeEngine(), "directory", ttl=30, owner="a", now=1_000.0)
    assert lease.owner == "a" and lease.generation == 1
    assert any("pg_advisory_xact_lock" in s for s, _ in statements)
    lock_params = next(p for s, p in statements if "pg_advisory_xact_lock" in s)
    assert lock_params["k"] == leases.lease_advisory_lock_key("directory")


def test_integrity_error_on_first_acquire_becomes_lease_busy(engine, monkeypatch):
    """Two first-acquires racing past SELECT must surface as LeaseBusy, not IntegrityError."""
    import contextlib

    from sqlalchemy.exc import IntegrityError

    original = leases._write_txn

    @contextlib.contextmanager
    def wrapping(eng, busy_timeout_ms=None, *, lock_name=None):
        with original(eng, busy_timeout_ms, lock_name=lock_name) as conn:
            real_execute = conn.execute

            def execute(statement, params=None):
                if "INSERT INTO app_leases" in str(statement):
                    raise IntegrityError("INSERT", params, Exception("unique"))
                return real_execute(statement, params)

            conn.execute = execute  # type: ignore[method-assign]
            yield conn

    monkeypatch.setattr(leases, "_write_txn", wrapping)
    with pytest.raises(leases.LeaseBusy):
        leases.acquire(engine, "directory", ttl=30, owner="racer")
