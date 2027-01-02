"""Phase 2: scheduled directory sync and the cross-process directory lock."""

import logging
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

from app.providers.base import DirectoryGroup, DirectoryPerson, DirectorySnapshot
from tests.rules_fixtures import ADMIN, AUTH, apply, audit, employee, preview, session

ROOT = Path(__file__).resolve().parents[1]


class FakeDir:
    def __init__(self, name="google", n=3, delay=0.0):
        self.name = name
        self.delay = delay
        self.fetches = 0
        self.during_fetch = None
        self.people = [DirectoryPerson(email=f"u{i}@acme.example", external_id=f"x{i}", display_name=f"U {i}")
                       for i in range(n)]
        self.groups = [DirectoryGroup(external_id="sales", name="Sales", member_external_ids=["x0"])]

    def status(self):
        return {"provider": self.name, "label": "Fake", "configured": True, "auth_method": "keyless",
                "missing": [], "permissions": [], "warnings": []}

    def fetch(self):
        self.fetches += 1
        if self.during_fetch:
            self.during_fetch()
        if self.delay:
            time.sleep(self.delay)
        return DirectorySnapshot(provider=self.name, people=list(self.people), groups=list(self.groups))


@pytest.fixture()
def fake(env, monkeypatch):
    provider = FakeDir()
    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"google": provider})
    return provider


@pytest.fixture()
def scheduled(env, fake, monkeypatch):
    monkeypatch.setenv("DIRECTORY_SYNC_SCHEDULE_MINUTES", "60")
    monkeypatch.setenv("DIRECTORY_SYNC_SCHEDULE_PROVIDERS", "google")
    from app.config import get_settings

    get_settings.cache_clear()
    return fake


def engine():
    import app.db as dbmod

    return dbmod.engine


def db_path():
    return engine().url.database


def runs():
    from app import models

    db = session()
    out = [(r.provider, r.status, r.trigger, r.error) for r in db.query(models.DirectorySyncRun).order_by(
        models.DirectorySyncRun.id)]
    db.close()
    return out


def active_count():
    from app import models

    db = session()
    n = db.query(models.Employee).filter_by(active=True).count()
    db.close()
    return n


def tick(now=None):
    import app.db as dbmod
    from app import scheduler

    return scheduler.tick(dbmod.SessionLocal, now=now)


def sync(client, provider="google"):
    return client.post(f"/api/directory/sync/{provider}", headers=AUTH)


# ---- configuration: off by default ------------------------------------------------------


def test_schedule_is_off_by_default(env, fake):
    from app import scheduler

    assert scheduler.schedule_minutes() == 0
    assert scheduler.disabled_reason() == "DIRECTORY_SYNC_SCHEDULE_MINUTES is not set"
    assert scheduler.start(session) is None
    assert tick() == {} and runs() == []
    assert not [t for t in threading.enumerate() if t.name == "signops-sync-scheduler"]
    sched = env.get("/api/directory/status", headers=AUTH).json()["schedule"]
    assert sched == {"enabled": False, "minutes": 0, "providers": [], "next_due": {},
                     "disabled_reason": "DIRECTORY_SYNC_SCHEDULE_MINUTES is not set"}


@pytest.mark.parametrize("minutes,providers,token,reason", [
    ("60", "", True, "DIRECTORY_SYNC_SCHEDULE_PROVIDERS names no known provider"),
    ("60", "nope", True, "DIRECTORY_SYNC_SCHEDULE_PROVIDERS names no known provider"),
    ("60", "google", False, "set SSO_PROVIDERS (admin sign-in must guard directory data)"),
    ("0", "google", True, "DIRECTORY_SYNC_SCHEDULE_MINUTES is not set"),
    ("-5", "google", True, "DIRECTORY_SYNC_SCHEDULE_MINUTES is not set"),
])
def test_partial_configuration_stays_off_and_says_why(client, monkeypatch, caplog, minutes, providers, token, reason):
    from app import scheduler
    from app.config import get_settings

    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"google": FakeDir()})
    monkeypatch.setenv("DIRECTORY_SYNC_SCHEDULE_MINUTES", minutes)
    monkeypatch.setenv("DIRECTORY_SYNC_SCHEDULE_PROVIDERS", providers)
    if token:
        from tests.session_fixtures import configure_sso

        configure_sso(monkeypatch)
    get_settings.cache_clear()
    assert scheduler.disabled_reason() == reason
    with caplog.at_level(logging.WARNING, logger="signops.scheduler"):
        assert scheduler.start(session) is None
    assert any("not started" in r.getMessage() for r in caplog.records)
    assert tick() == {}


@pytest.mark.parametrize("raw,expected", [("1", 15), ("15", 15), ("360", 360), ("999999", 10080)])
def test_cadence_is_clamped(env, monkeypatch, raw, expected):
    from app import scheduler
    from app.config import get_settings

    monkeypatch.setenv("DIRECTORY_SYNC_SCHEDULE_MINUTES", raw)
    get_settings.cache_clear()
    assert scheduler.schedule_minutes() == expected


def test_provider_list_ignores_unknown_and_duplicates(env, monkeypatch):
    from app import scheduler
    from app.config import get_settings

    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"google": FakeDir(), "m365": FakeDir("m365")})
    monkeypatch.setenv("DIRECTORY_SYNC_SCHEDULE_PROVIDERS", " Google, bogus ,google,m365")
    get_settings.cache_clear()
    assert scheduler.schedule_providers() == ["google", "m365"]


def test_lease_ttl_is_clamped(env, monkeypatch):
    from app import directory_sync, gmail_push
    from app.config import get_settings

    for raw, expected in (("1", 30.0), ("120", 120.0), ("99999", 3600.0)):
        monkeypatch.setenv("LOCK_LEASE_TTL_SECONDS", raw)
        get_settings.cache_clear()
        assert directory_sync.lease_ttl() == expected == gmail_push._lease_ttl()


# ---- ticking --------------------------------------------------------------------------


def test_due_then_not_due_then_due_again(scheduled):
    now = datetime.now(timezone.utc)
    assert tick(now) == {"google": "success"}
    assert tick(now + timedelta(minutes=30)) == {"google": "not_due"}
    assert tick(now + timedelta(minutes=61)) == {"google": "success"}
    assert [r[:3] for r in runs()] == [("google", "success", "schedule")] * 2
    assert scheduled.fetches == 2


def test_a_recent_manual_run_counts(scheduled, env):
    assert sync(env).json()["trigger"] == "manual"
    assert tick() == {"google": "not_due"}


def test_a_failed_run_counts_as_the_attempt_for_the_window(scheduled):
    def boom():
        raise RuntimeError("directory down")

    scheduled.during_fetch = boom
    now = datetime.now(timezone.utc)
    assert tick(now) == {"google": "failed"}
    assert tick(now + timedelta(minutes=1)) == {"google": "not_due"}  # no retry storm


def test_not_configured_provider_is_skipped(scheduled, monkeypatch):
    monkeypatch.setattr(scheduled, "status", lambda: {"missing": ["GOOGLE_ADMIN_EMAIL"]})
    assert tick() == {"google": "not_configured"} and runs() == []


def test_scheduled_run_is_audited_as_the_scheduler(scheduled, env):
    tick()
    run_id = env.get("/api/directory/runs", headers=AUTH).json()[0]["id"]
    ev = [e for e in audit(env) if e["action"] == "directory_sync"]
    assert ev[0]["actor"] == "scheduler"
    assert ev[0]["detail"].endswith(f"trigger=schedule sync_run={run_id}")
    assert env.get("/api/directory/runs", headers=AUTH).json()[0]["trigger"] == "schedule"


def test_manual_audit_detail_is_unchanged(scheduled, env):
    sync(env)
    ev = [e for e in audit(env) if e["action"] == "directory_sync"]
    assert ev[0]["actor"] == "admin@example.org" and "trigger=" not in ev[0]["detail"]


def test_scheduled_runs_never_override_the_mass_deactivation_guard(scheduled):
    scheduled.people = [DirectoryPerson(email=f"p{i}@acme.example", external_id=f"p{i}") for i in range(40)]
    now = datetime.now(timezone.utc)
    assert tick(now) == {"google": "success"} and active_count() == 40
    scheduled.people = scheduled.people[:20]
    assert tick(now + timedelta(minutes=61)) == {"google": "failed"}
    assert "would deactivate 20 of 40" in runs()[-1][3]
    assert active_count() == 40


def test_scheduled_drift_waits_for_it_review(scheduled, env):
    from app import models

    now = datetime.now(timezone.utc)
    tick(now)
    db = session()
    org = db.query(models.Organization).first()
    t = models.SignatureTemplate(organization_id=org.id, name="Sales")
    db.add(t)
    db.commit()
    sales = t.id
    db.close()
    plan = preview(env, {"group_rules": [{"source": "google", "group_external_id": "sales", "template_id": sales}],
                         "ou_rules": []}).json()["plan"]
    assert apply(env, plan["id"], plan["changes"]).status_code == 200
    before = employee("u1@acme.example")["template_id"]
    scheduled.groups[0].member_external_ids.append("x1")  # u1 joins Sales: a mover
    assert tick(now + timedelta(minutes=61)) == {"google": "success"}
    assert employee("u1@acme.example")["template_id"] == before != sales  # not moved
    drift = env.get("/api/rules", headers=AUTH).json()["drift"]
    assert drift["changes"] == 1
    ev = [e for e in audit(env) if e["action"] == "rule_drift_detected"]
    assert ev and "changes=1" in ev[0]["detail"]


def test_status_endpoint_shows_the_schedule(scheduled, env):
    sched = env.get("/api/directory/status", headers=AUTH).json()["schedule"]
    assert sched["enabled"] and sched["minutes"] == 60 and sched["providers"] == ["google"]
    assert sched["next_due"] == {"google": None} and sched["disabled_reason"] is None
    tick()
    sched = env.get("/api/directory/status", headers=AUTH).json()["schedule"]
    assert sched["next_due"]["google"] is not None


def test_scheduler_thread_runs_and_stops(scheduled):
    import app.db as dbmod
    from app import scheduler

    sched = scheduler.Scheduler(dbmod.SessionLocal, tick_seconds=0.05)
    sched.start()
    try:
        deadline = time.time() + 10
        while not runs() and time.time() < deadline:
            time.sleep(0.05)
    finally:
        sched.stop()
    assert not sched.is_alive()
    assert [r[:3] for r in runs()] == [("google", "success", "schedule")]  # later ticks: not due


def test_start_returns_a_running_thread_when_enabled(scheduled, monkeypatch):
    import app.db as dbmod
    from app import scheduler

    monkeypatch.setattr(scheduler, "TICK_SECONDS", 3600.0)
    sched = scheduler.start(dbmod.SessionLocal)
    try:
        assert sched is not None and sched.is_alive() and sched.daemon
    finally:
        sched.stop()
    assert not sched.is_alive()


# ---- the cross-process lock -------------------------------------------------------------


def test_sync_refuses_while_another_worker_holds_the_lease(scheduled, env):
    from app import leases

    other = leases.acquire(engine(), "directory", ttl=60, owner="worker-2")
    try:
        res = sync(env)
        assert res.status_code == 409
        assert tick() == {"google": "busy"}
    finally:
        leases.release(engine(), other)
    assert runs() == [] and scheduled.fetches == 0
    assert sync(env).json()["status"] == "success"


def test_rules_apply_refuses_while_another_worker_holds_the_lease(scheduled, env):
    from app import leases, models

    tick()
    db = session()
    org = db.query(models.Organization).first()
    t = models.SignatureTemplate(organization_id=org.id, name="Sales")
    db.add(t)
    db.commit()
    sales = t.id
    db.close()
    plan = preview(env, {"group_rules": [{"source": "google", "group_external_id": "sales", "template_id": sales}],
                         "ou_rules": []}).json()["plan"]
    other = leases.acquire(engine(), "directory", ttl=60, owner="worker-2")
    try:
        res = apply(env, plan["id"], plan["changes"])
    finally:
        leases.release(engine(), other)
    assert res.status_code == 409 and res.json()["detail"]["code"] == "sync_running"
    assert apply(env, plan["id"], plan["changes"]).status_code == 200


def test_a_sync_that_loses_its_lease_saves_nothing(scheduled, env):
    from app import directory_sync, leases

    taken = {}

    def takeover():  # our lease expires mid-fetch (e.g. a long GC pause) and worker-2 takes it
        with engine().begin() as conn:
            conn.execute(text("UPDATE app_leases SET expires_at = 0 WHERE name = 'directory'"))
        taken["lease"] = leases.acquire(engine(), "directory", ttl=60, owner="worker-2")

    scheduled.during_fetch = takeover
    run = sync(env).json()
    assert run["status"] == "failed" and run["error"] == directory_sync.LOST_LOCK_ERROR
    assert active_count() == 0  # nothing from the snapshot was written
    assert leases.is_held(engine(), taken["lease"])  # and worker-2's lease was not freed
    leases.release(engine(), taken["lease"])


def test_a_write_phase_longer_than_the_ttl_still_saves(scheduled, env, monkeypatch):
    """Devin #32 follow-up 1: the heartbeat can't renew while the sync holds the write lock, so a
    write phase longer than the TTL used to fail its own fence. Nobody took over, so it saves."""
    from app import directory_sync

    ttl = 1.0
    monkeypatch.setattr(directory_sync, "lease_ttl", lambda: ttl)
    original = directory_sync.apply_snapshot

    def slow_apply(db, *args, **kwargs):
        out = original(db, *args, **kwargs)
        db.flush()  # holds the SQLite write lock from here ...
        time.sleep(ttl * 1.8)  # ... for longer than the whole TTL: the lease row expires
        return out

    monkeypatch.setattr(directory_sync, "apply_snapshot", slow_apply)
    run = sync(env).json()
    assert run["status"] == "success", run
    assert active_count() == 3
    with engine().connect() as conn:  # released on exit as usual
        assert conn.execute(text("SELECT token FROM app_leases WHERE name = 'directory'")).scalar() == ""


def test_a_paused_holder_nobody_took_over_still_saves(scheduled, env, monkeypatch):
    """The lease expires mid-fetch (a long pause) and the heartbeat flags it lost, but no other
    worker took it. The fence renews it by token, so the sync saves."""
    from app import directory_sync, leases

    monkeypatch.setattr(directory_sync, "lease_ttl", lambda: 1.0)
    seen = {}
    original_acquire = leases.acquire

    def capture(*args, **kwargs):
        seen["lease"] = original_acquire(*args, **kwargs)
        return seen["lease"]

    monkeypatch.setattr(leases, "acquire", capture)

    def pause():
        with engine().begin() as conn:
            conn.execute(text("UPDATE app_leases SET expires_at = 0 WHERE name = 'directory'"))
        assert seen["lease"].lost.wait(3), "the heartbeat should flag the expired lease"

    scheduled.during_fetch = pause
    run = sync(env).json()
    assert run["status"] == "success", run
    assert active_count() == 3


def test_abandoned_running_rows_are_closed_and_audited(scheduled, env):
    from app import directory_sync, models

    db = session()
    org = db.query(models.Organization).first()
    db.add(models.DirectorySyncRun(organization_id=org.id, provider="google", status="running",
                                   started_at=datetime.now(timezone.utc) - timedelta(hours=3)))
    db.commit()
    db.close()
    assert sync(env).json()["status"] == "success"
    assert [r[1] for r in runs()] == ["failed", "success"]
    assert runs()[0][3] == directory_sync.ABANDONED_ERROR
    ev = [e for e in audit(env) if e["action"] == "directory_sync_abandoned"]
    assert len(ev) == 1 and ev[0]["actor"] == "system"


def test_due_is_rechecked_under_the_lock(scheduled):
    import app.db as dbmod
    from app import directory_sync, services

    db = dbmod.SessionLocal()
    try:
        org = services.get_or_bootstrap_org(db)
        out = directory_sync.run_sync(db, org, scheduled, trigger="schedule", due=lambda s: False)
    finally:
        db.close()
    assert out is None and runs() == [] and scheduled.fetches == 0


def test_two_threads_ticking_sync_once(scheduled):
    scheduled.delay = 0.5
    barrier = threading.Barrier(2)
    outcomes = []

    def go():
        barrier.wait()
        outcomes.append(tick()["google"])

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes)[-1] == "success" and sorted(outcomes)[0] in ("busy", "not_due", "skipped")
    assert outcomes.count("success") == 1 and len(runs()) == 1


WORKER = """
import sys, time
from datetime import datetime, timezone
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import directory_sync, scheduler
from app.providers.base import DirectoryPerson, DirectorySnapshot

class Slow:
    name = "google"
    def status(self):
        return {"missing": []}
    def fetch(self):
        time.sleep(float(sys.argv[3]))
        return DirectorySnapshot(provider="google", people=[
            DirectoryPerson(email=f"w{i}@acme.example", external_id=f"w{i}") for i in range(5)], groups=[])

directory_sync.get_sync_providers = lambda: {"google": Slow()}
engine = create_engine("sqlite:///" + sys.argv[1], connect_args={"check_same_thread": False})
factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
start = float(sys.argv[2])
while time.time() < start:
    time.sleep(0.002)
mode = sys.argv[4]
if mode == "tick":
    print(scheduler.tick(factory)["google"])
else:
    from app import services
    db = factory()
    try:
        run = directory_sync.run_sync(db, services.get_or_bootstrap_org(db), Slow())
        print(run.status)
    except directory_sync.SyncInProgress:
        print("busy")
    finally:
        db.close()
"""


def _workers(n, mode, delay="1.0", extra_env=None):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("SIGNOPS_", "DIRECTORY_", "DATABASE_URL", "LOCK_"))}
    env.update({"PYTHONPATH": str(ROOT), "DATABASE_URL": f"sqlite:///{db_path()}"})
    env.update(extra_env or {})
    start = time.time() + 2.5  # every interpreter is up and waiting by then
    procs = [subprocess.Popen([sys.executable, "-c", WORKER, db_path(), str(start), delay, mode], cwd=ROOT,
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for _ in range(n)]
    out = []
    for p in procs:
        stdout, stderr = p.communicate(timeout=120)
        assert p.returncode == 0, stderr[-2000:]
        out.append(stdout.strip().splitlines()[-1])
    return out


def test_processes_racing_manual_syncs_run_exactly_one(scheduled):
    outcomes = _workers(3, "sync")
    assert sorted(outcomes) == ["busy", "busy", "success"]
    assert [r[1] for r in runs()] == ["success"] and active_count() == 5


def test_processes_ticking_the_scheduler_sync_once(scheduled):
    from tests.session_fixtures import DEFAULT_SSO_ENV

    outcomes = _workers(3, "tick", extra_env={
        **DEFAULT_SSO_ENV,
        "DIRECTORY_SYNC_SCHEDULE_MINUTES": "60",
        "DIRECTORY_SYNC_SCHEDULE_PROVIDERS": "google",
    })
    assert outcomes.count("success") == 1
    assert set(outcomes) - {"success"} <= {"busy", "not_due", "skipped"}
    assert [r[:3] for r in runs()] == [("google", "success", "schedule")]


def test_init_db_adds_the_trigger_column_and_lease_table_to_an_old_database(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, inspect

    import app.db as dbmod

    old = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE organizations (id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL)"))
        conn.execute(text(
            "CREATE TABLE directory_sync_runs (id INTEGER PRIMARY KEY, organization_id INTEGER NOT NULL, "
            "provider VARCHAR(20) NOT NULL, status VARCHAR(20) NOT NULL)"))
        conn.execute(text("INSERT INTO directory_sync_runs VALUES (1, 1, 'google', 'success')"))
    monkeypatch.setattr(dbmod, "engine", old)
    dbmod.init_db()
    assert "app_leases" in inspect(old).get_table_names()
    with old.connect() as conn:
        assert conn.execute(text("SELECT \"trigger\" FROM directory_sync_runs")).scalar_one() == "manual"


# ---- IT sign-in as the guard (slice 2e) -------------------------------------------------


def test_it_sign_in_alone_guards_the_schedule(client, fake, monkeypatch):
    """With SSO on, the in-process scheduler doesn't need the break-glass token."""
    from app import scheduler
    from tests.test_it_signin import configure

    monkeypatch.delenv("SIGNOPS_ADMIN_TOKEN", raising=False)
    configure(monkeypatch, DIRECTORY_SYNC_SCHEDULE_MINUTES="60", DIRECTORY_SYNC_SCHEDULE_PROVIDERS="google")
    assert scheduler.guard_mode() == "sso" and scheduler.disabled_reason() is None
    assert tick() == {"google": "success"}
    assert [r[:3] for r in runs()] == [("google", "success", "schedule")]
    sched = scheduler.start(session)
    try:
        assert sched is not None and sched.is_alive()
    finally:
        sched.stop()


def test_schedule_stays_off_without_sign_in_or_token(client, fake, monkeypatch):
    from app import scheduler
    from tests.test_it_signin import configure

    monkeypatch.delenv("SIGNOPS_ADMIN_TOKEN", raising=False)
    configure(monkeypatch, SSO_PROVIDERS=None, DIRECTORY_SYNC_SCHEDULE_MINUTES="60",
              DIRECTORY_SYNC_SCHEDULE_PROVIDERS="google")
    assert scheduler.guard_mode() == ""
    assert scheduler.disabled_reason().startswith("set SSO_PROVIDERS")
    assert tick() == {} and runs() == []

