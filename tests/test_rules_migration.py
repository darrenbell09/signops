"""Slice 2c migration (B1, S9, S10): atomic backfill keyed on an app_meta marker, classified by
what each user renders today, with a pre-migration backup."""

import os
import sqlite3
import stat

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

NEW_TABLES = ("rule_plan_items", "rule_plans", "template_rules", "app_meta")
NEW_EMP_COLS = ("template_source", "template_rule_id", "template_assigned_at")


def make_pre_2c_db(path, *, with_default=True):
    """Create today's schema, then strip it back to the 1.x/2g shape and seed fixtures:
    one org (+ a second org), templates, and employees with null / dangling / cross-org /
    default / non-default template_ids."""
    import app.db as dbmod
    from app import models

    eng = create_engine(f"sqlite:///{path}")
    dbmod.Base.metadata.create_all(bind=eng)
    db = sessionmaker(bind=eng)()
    db.add_all([models.Organization(id=1, name="Acme"), models.Organization(id=2, name="Other")])
    db.flush()
    db.add_all([
        models.SignatureTemplate(id=10, organization_id=1, name="Default", is_default=with_default, cta_label="Default"),
        models.SignatureTemplate(id=11, organization_id=1, name="Sales", is_default=False, cta_label="Sales"),
        models.SignatureTemplate(id=20, organization_id=2, name="Foreign", is_default=True, cta_label="Foreign"),
    ])
    db.flush()
    rows = [("null@a.example", None), ("dangling@a.example", 999), ("cross@a.example", 20),
            ("default@a.example", 10), ("sales@a.example", 11)]
    for email, tid in rows:
        db.add(models.Employee(organization_id=1, email=email, first_name="X", template_id=tid,
                               active=True, source="csv"))
    db.commit()
    db.close()
    eng.dispose()
    con = sqlite3.connect(path)
    for t in NEW_TABLES:
        con.execute(f"DROP TABLE {t}")
    con.execute("DROP INDEX IF EXISTS ix_audit_events_plan_id")
    con.execute("ALTER TABLE audit_events DROP COLUMN plan_id")
    for c in NEW_EMP_COLS:
        con.execute(f"ALTER TABLE employees DROP COLUMN {c}")
    con.commit()
    con.close()


@pytest.fixture()
def upgrade(tmp_path, monkeypatch):
    import app.db as dbmod

    path = tmp_path / "old.db"

    def run(**kw):
        if not path.exists():
            make_pre_2c_db(path, **kw)
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        monkeypatch.setattr(dbmod, "engine", eng)
        monkeypatch.setattr(dbmod, "SessionLocal", sessionmaker(bind=eng, autoflush=False))
        dbmod.init_db()
        return eng

    run.path = path
    return run


def state(path):
    con = sqlite3.connect(path)
    out = {r[0]: (r[1], r[2]) for r in con.execute("SELECT email, template_id, template_source FROM employees")}
    con.close()
    return out


def test_backfill_classifies_by_what_renders_today(upgrade):
    upgrade()
    assert state(upgrade.path) == {
        "null@a.example": (10, "default"),
        "dangling@a.example": (10, "default"),
        "cross@a.example": (10, "default"),
        "default@a.example": (10, "legacy"),
        "sales@a.example": (11, "override"),
    }


def test_backfill_with_no_default_template(upgrade):
    upgrade(with_default=False)
    assert state(upgrade.path) == {
        "null@a.example": (None, "default"),
        "dangling@a.example": (None, "default"),
        "cross@a.example": (None, "default"),
        "default@a.example": (10, "override"),  # 10 is not a default in this org: a pin
        "sales@a.example": (11, "override"),
    }


@pytest.mark.parametrize("with_default", [True, False])
def test_rules_preview_right_after_upgrade_changes_nobody(upgrade, with_default):
    from app import models, rules

    eng = upgrade(with_default=with_default)
    db = sessionmaker(bind=eng)()
    org = db.get(models.Organization, 1)
    plan = rules.preview_rules(db, org, None)
    assert (plan.changes, plan.reassignments) == (0, 0)
    db.close()


def test_upgrade_renders_the_same_html(upgrade):
    """Every user renders exactly what they rendered before the upgrade."""
    from app import models, services

    eng = upgrade()
    db = sessionmaker(bind=eng)()
    org = db.get(models.Organization, 1)
    names = {e.email: services.build_render_context(db, org, e).cta_label
             for e in db.query(models.Employee)}
    assert names == {"null@a.example": "Default", "dangling@a.example": "Default", "cross@a.example": "Default",
                     "default@a.example": "Default", "sales@a.example": "Sales"}
    db.close()


def test_marker_makes_the_backfill_run_once(upgrade):
    upgrade()
    con = sqlite3.connect(upgrade.path)
    con.execute("UPDATE employees SET template_source = 'rule' WHERE email = 'sales@a.example'")
    con.commit()
    con.close()
    upgrade()  # second start: marker present, backfill skipped
    assert state(upgrade.path)["sales@a.example"] == (11, "rule")
    con = sqlite3.connect(upgrade.path)
    assert con.execute("SELECT count(*) FROM app_meta").fetchone()[0] == 2
    con.close()


def test_failed_migration_rolls_back_the_alters_too(upgrade, monkeypatch):
    """Devin's probe: pysqlite autocommits ALTER TABLE unless a BEGIN is explicit. A failure
    after the ALTERs must leave neither the columns nor the marker behind."""
    import app.db as dbmod

    def boom(conn):
        raise RuntimeError("fail after ALTER")

    monkeypatch.setattr(dbmod, "_after_add_columns", boom)
    with pytest.raises(RuntimeError):
        upgrade()
    con = sqlite3.connect(upgrade.path)
    cols = {r[1] for r in con.execute("PRAGMA table_info(employees)")}
    assert not (set(NEW_EMP_COLS) & cols)
    assert con.execute("SELECT 1 FROM app_meta").fetchone() is None
    con.close()
    monkeypatch.setattr(dbmod, "_after_add_columns", None)
    upgrade()
    assert state(upgrade.path)["sales@a.example"] == (11, "override")


def test_alter_without_explicit_begin_autocommits(tmp_path):
    """The pysqlite behaviour the explicit BEGIN IMMEDIATE guards against (documents the probe)."""
    path = tmp_path / "probe.db"
    sqlite3.connect(path).execute("CREATE TABLE t (a)").connection.close()
    eng = create_engine(f"sqlite:///{path}")
    with pytest.raises(RuntimeError):
        with eng.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE t ADD COLUMN b")
            raise RuntimeError
    con = sqlite3.connect(path)
    assert "b" in {r[1] for r in con.execute("PRAGMA table_info(t)")}
    con.close()


def test_backup_is_written_once_owner_only(upgrade):
    upgrade()
    backups = [p for p in os.listdir(upgrade.path.parent) if ".pre-2c-" in p]
    assert len(backups) == 1
    bak = upgrade.path.parent / backups[0]
    assert stat.S_IMODE(bak.stat().st_mode) == 0o600
    con = sqlite3.connect(bak)
    cols = {r[1] for r in con.execute("PRAGMA table_info(employees)")}
    assert "template_source" not in cols  # a true pre-migration copy
    assert con.execute("SELECT count(*) FROM employees").fetchone()[0] == 5
    con.close()
    upgrade()
    assert len([p for p in os.listdir(upgrade.path.parent) if ".pre-2c-" in p]) == 1


def test_shared_flag_source_backfill_marks_existing_shared_rows_manual(tmp_path, monkeypatch):
    import app.db as dbmod
    from app import models

    path = tmp_path / "shared-flag.db"
    eng = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(dbmod, "engine", eng)
    dbmod.init_db()
    db = sessionmaker(bind=eng)()
    db.add(models.Organization(id=1, name="Acme"))
    db.flush()
    db.add(
        models.Employee(
            organization_id=1,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            source="csv",
            shared_mailbox_flag_source="sync",
        )
    )
    db.commit()
    db.close()
    con = sqlite3.connect(path)
    con.execute("DELETE FROM app_meta WHERE key = 'migration:shared_mailbox_flag_source'")
    con.commit()
    con.close()
    dbmod.migrate(eng)
    con = sqlite3.connect(path)
    assert con.execute(
        "SELECT shared_mailbox_flag_source FROM employees WHERE email = 'board@example.com'"
    ).fetchone() == ("manual",)
    con.close()


def test_no_backup_for_a_fresh_database(tmp_path, monkeypatch):
    import app.db as dbmod

    path = tmp_path / "fresh.db"
    eng = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(dbmod, "engine", eng)
    dbmod.init_db()
    assert not [p for p in os.listdir(tmp_path) if ".pre-2c-" in p]
    con = sqlite3.connect(path)
    keys = {row[0] for row in con.execute("SELECT key FROM app_meta").fetchall()}
    assert "migration:2c_assignment_rules" in keys
    assert "migration:shared_mailbox_flag_source" in keys
    con.close()
