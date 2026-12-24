"""Follow-ups to the slice 2c review (S-a .. S-d): no default flip moves a NULL-template user
without a plan, a rules plan always names a default, a proposal must state both rule lists,
and failed upgrades keep at most three backups."""

import dataclasses
import os

import pytest
from sqlalchemy import event

from tests.rules_fixtures import AUTH, apply, employee, preview, seed_world, session

EMPTY = {"group_rules": [], "ou_rules": []}


def _null_template(email):
    """Simulate a row left NULL by pre-2c code after a downgrade/re-upgrade."""
    from app import models

    db = session()
    emp = db.query(models.Employee).filter_by(email=email).one()
    emp.template_id = None
    db.commit()
    eid = emp.id
    db.close()
    return eid


def _cta(client, eid):
    r = client.get(f"/api/employees/{eid}/signature", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["html"]


# ---- S-a: a default flip fills NULL rows with the OLD default first -------------------


def test_patch_default_flip_keeps_null_user_on_the_old_default(env):
    w = seed_world()
    tpl = w["tpl"]
    eid = _null_template("g0@acme.example")
    before = _cta(env, eid)
    r = env.patch(f"/api/templates/{tpl['sales']}", json={"is_default": True}, headers=AUTH)
    assert r.status_code == 200, r.text
    e = employee("g0@acme.example")
    assert (e["template_id"], e["template_source"]) == (tpl["default"], "default")
    assert _cta(env, eid) == before  # the signature did not change without a plan


def test_post_new_default_keeps_null_user_on_the_old_default(env):
    w = seed_world()
    eid = _null_template("g1@acme.example")
    before = _cta(env, eid)
    r = env.post("/api/templates", json={"name": "Brand new", "cta_label": "New", "is_default": True}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert employee("g1@acme.example")["template_id"] == w["tpl"]["default"]
    assert _cta(env, eid) == before


def test_unsetting_the_default_keeps_null_user_rendering(env):
    w = seed_world()
    eid = _null_template("g2@acme.example")
    before = _cta(env, eid)
    r = env.patch(f"/api/templates/{w['tpl']['default']}", json={"is_default": False}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert employee("g2@acme.example")["template_id"] == w["tpl"]["default"]
    assert _cta(env, eid) == before


def test_rules_plan_default_change_fills_null_rows_with_the_old_default(env):
    """Inactive users are not in a plan, so a plan's default change must not move them either."""
    w = seed_world()
    tpl = w["tpl"]
    _null_template("left0@acme.example")
    data = preview(env, {**EMPTY, "default_template_id": tpl["support"]}).json()
    apply(env, data["plan"]["id"], data["plan"]["changes"])
    assert employee("left0@acme.example")["template_id"] == tpl["default"]


def test_startup_fills_null_rows_after_migrating(env):
    from app import main

    w = seed_world()
    _null_template("g3@acme.example")
    main.on_startup()
    e = employee("g3@acme.example")
    assert (e["template_id"], e["template_source"]) == (w["tpl"]["default"], "default")
    r = env.get("/api/audit", params={"action": "template_default_filled"}, headers=AUTH)
    assert r.status_code == 200


def test_render_fallback_default_query_is_ordered(env):
    import app.db as dbmod
    from app import models, services

    seed_world()
    seen = []

    def grab(conn, cursor, statement, params, context, executemany):
        seen.append(statement)

    event.listen(dbmod.engine, "before_cursor_execute", grab)
    try:
        db = session()
        org = db.query(models.Organization).first()
        emp = models.Employee(organization_id=org.id, email="x@acme.example", template_id=None)
        services.build_render_context(db, org, emp)
        db.close()
    finally:
        event.remove(dbmod.engine, "before_cursor_execute", grab)
    fallback = [s for s in seen if "FROM signature_templates" in s and "is_default" in s]
    assert fallback and all("ORDER BY signature_templates.id" in s for s in fallback)


# ---- S-b: a rules plan cannot drop the default -----------------------------------------


def test_null_default_is_rejected_when_the_org_has_templates(env):
    seed_world()
    r = preview(env, {**EMPTY, "default_template_id": None})
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["code"] == "default_required"


def test_missing_default_is_rejected_when_none_is_set(env):
    w = seed_world()
    db = session()
    from app import models

    db.get(models.SignatureTemplate, w["tpl"]["default"]).is_default = False
    db.commit()
    db.close()
    r = preview(env, EMPTY)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "default_required"
    ok = preview(env, {**EMPTY, "default_template_id": w["tpl"]["sales"]})
    assert ok.status_code == 200, ok.text


def test_null_default_is_allowed_with_no_templates(env):
    from app import rules

    seed_world()
    db = session()
    org_id = env.get("/api/org", headers=AUTH).json()["id"]
    world = dataclasses.replace(rules.load_world(db, org_id), templates={})
    current = rules.RuleSet((), None)
    out = rules.parse_proposal({**EMPTY, "default_template_id": None}, world, current)
    assert out.default_template_id is None
    db.close()


# ---- S-c: the proposal must state both lists; booleans are strict -----------------------


@pytest.mark.parametrize("body", [
    {},
    {"group_rules": []},
    {"ou_rules": []},
    {"group_rules": None, "ou_rules": []},
    {"group_rules": [], "ou_rules": None},
    {"group_rules": {}, "ou_rules": []},
])
def test_proposal_must_include_both_rule_lists(env, body):
    seed_world()
    r = preview(env, body)
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["code"] == "invalid"


def test_empty_lists_still_stage_delete_all(env):
    seed_world()
    assert preview(env, EMPTY).status_code == 200


@pytest.mark.parametrize("field,value", [("enabled", "false"), ("enabled", 0), ("enabled", None),
                                         ("enabled", 1), ("include_sub_ous", "no")])
def test_rule_booleans_are_strict(env, field, value):
    w = seed_world()
    tpl = w["tpl"]
    g = {"source": "google", "group_external_id": "sales", "template_id": tpl["sales"]}
    o = {"group_external_id": "ou1", "template_id": tpl["sales"]}
    if field == "enabled":
        bodies = [{"group_rules": [{**g, field: value}], "ou_rules": []},
                  {"group_rules": [], "ou_rules": [{**o, field: value}]}]
    else:
        bodies = [{"group_rules": [], "ou_rules": [{**o, field: value}]}]
    for b in bodies:
        r = preview(env, b)
        assert r.status_code == 400, (b, r.text)
        assert r.json()["detail"]["code"] == "invalid"
    ok = preview(env, {"group_rules": [{**g, "enabled": False}], "ou_rules": [{**o, "include_sub_ous": False}]})
    assert ok.status_code == 200, ok.text


# ---- S-d: failed boots keep at most three pre-2c backups --------------------------------


def test_failed_boots_keep_at_most_three_backups(tmp_path, monkeypatch):
    import app.db as dbmod
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from tests.test_rules_migration import make_pre_2c_db

    path = tmp_path / "old.db"
    make_pre_2c_db(path)
    unrelated = [tmp_path / "old.db.pre-2c-manual.bak", tmp_path / "other.db.pre-2c-20200101T000000Z.bak"]
    for p in unrelated:
        p.write_text("keep me")
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(dbmod, "engine", eng)
    monkeypatch.setattr(dbmod, "SessionLocal", sessionmaker(bind=eng, autoflush=False))

    def boom(conn):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(dbmod, "_after_add_columns", boom)
    made = []
    for _ in range(5):
        before = set(os.listdir(tmp_path))
        with pytest.raises(RuntimeError):
            dbmod.init_db()
        made += sorted(set(os.listdir(tmp_path)) - before)
    ours = sorted(p for p in os.listdir(tmp_path) if p.startswith("old.db.pre-2c-2"))
    assert len(ours) == 3
    assert made[-1] in ours  # the newest copy is always kept
    assert all(p.exists() for p in unrelated)
    monkeypatch.setattr(dbmod, "_after_add_columns", None)
    before = set(os.listdir(tmp_path))
    dbmod.init_db()  # the good start snapshots once more (the marker was never written), then migrates
    fresh = sorted(set(os.listdir(tmp_path)) - before)
    after = sorted(p for p in os.listdir(tmp_path) if p.startswith("old.db.pre-2c-2"))
    assert len(fresh) == 1 and fresh[0] in after  # its name may reuse a pruned one; it is still kept
    assert len(after) == 3
    before = set(os.listdir(tmp_path))
    dbmod.init_db()  # migrated now: no further backup
    assert set(os.listdir(tmp_path)) == before


# ---- review nits on #15 -----------------------------------------------------------------


def test_prune_never_deletes_the_backup_just_written(tmp_path):
    """Clock skew: three future-stamped (2099) copies must not push out the real newest one."""
    from app.db import MAX_PRE_2C_BACKUPS, prune_pre_2c_backups

    db = tmp_path / "s.db"
    future = [tmp_path / f"s.db.pre-2c-2099010{i}T000000Z.bak" for i in (1, 2, 3)]
    for p in future:
        p.write_text("future")
    newest = tmp_path / "s.db.pre-2c-20261021T120000Z.bak"
    newest.write_text("real")
    removed = prune_pre_2c_backups(str(db), protect=str(newest))
    assert newest.exists()
    left = sorted(p.name for p in tmp_path.iterdir() if ".pre-2c-" in p.name)
    assert len(left) == MAX_PRE_2C_BACKUPS
    assert removed == [str(future[0])]  # the oldest of the future-stamped copies goes
    assert left == sorted([newest.name, future[1].name, future[2].name])


def test_prune_survives_an_unreadable_folder(tmp_path, monkeypatch, caplog):
    import app.db as dbmod

    def denied(_):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(dbmod.os, "listdir", denied)
    with caplog.at_level("WARNING", logger="signops.db"):
        assert dbmod.prune_pre_2c_backups(str(tmp_path / "s.db")) == []
    assert "could not list" in caplog.text


@pytest.mark.parametrize("field", ["is_default", "name", "locked"])
def test_patch_template_rejects_null_for_not_null_fields(env, field):
    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)
    tid = w["tpl"]["sales"]
    r = env.patch(f"/api/templates/{tid}", json={field: None}, headers=AUTH)
    assert r.status_code == 422, r.text
    tpl = next(t for t in env.get("/api/templates", headers=AUTH).json() if t["id"] == tid)
    assert tpl["is_default"] is False and tpl["name"] == "Sales"
    # omitting the field still means "unchanged", and legal_notice_id may still be cleared
    assert env.patch(f"/api/templates/{tid}", json={"cta_label": "Hi"}, headers=AUTH).status_code == 200
    assert env.patch(f"/api/templates/{tid}", json={"legal_notice_id": None}, headers=AUTH).status_code == 200
