"""Slice 2c API: preview / apply plans, atomicity, staleness, overrides, B3 writers, audit."""

import sqlite3
import threading
import time

import pytest
from sqlalchemy.exc import IntegrityError

from tests.rules_fixtures import (
    AUTH, add_group, apply, audit, delete_group, employee, preview, seed_world, session, set_members,
)


def body(tpl, groups=(), ous=(), default=None):
    out = {
        "group_rules": [{"source": s, "group_external_id": g, "template_id": tpl[t], "enabled": True}
                        for s, g, t in groups],
        "ou_rules": [{"group_external_id": g, "template_id": tpl[t], "include_sub_ous": True, "enabled": True}
                     for g, t in ous],
    }
    if default:
        out["default_template_id"] = tpl[default]
    return out


@pytest.fixture()
def world(env):
    w = seed_world()
    add_group("sales", ["g0@acme.example", "g1@acme.example"], email="sales@acme.example", name="Sales team")
    add_group("support", ["g1@acme.example", "g2@acme.example"], name="Support")
    add_group("mlegal", ["m0@acme.example"], source="m365", name="Legal (M365)")
    add_group("ou-root", ["g3@acme.example"], kind="orgunit", name="/")
    add_group("ou-sales", ["g0@acme.example", "g1@acme.example", "g2@acme.example"], kind="orgunit", name="/Sales")
    return w


def db_path():
    import app.db as dbmod

    return dbmod.engine.url.database


# ---- access ---------------------------------------------------------------------------


@pytest.mark.parametrize("method,path", [
    ("get", "/api/rules"), ("post", "/api/rules/preview"), ("get", "/api/rules/plans/1"),
    ("post", "/api/rules/plans/1/apply"), ("get", "/api/rules/plans/1/items.csv"),
    ("get", "/api/employees/1/template-explain"), ("post", "/api/employees/1/template-override/preview"),
    ("post", "/api/rules/release-legacy/preview"),
])
def test_endpoints_refuse_a_wrong_token(env, method, path):
    assert getattr(env, method)(path, headers={"Authorization": "Bearer nope"}).status_code == 401


# ---- preview --------------------------------------------------------------------------


def test_preview_lists_exactly_the_users_that_change_and_writes_nothing(env, world):
    tpl = world["tpl"]
    before = {e: employee(e) for e in world["ids"]}
    res = preview(env, body(tpl, [("google", "sales", "sales"), ("google", "support", "support"),
                                  ("m365", "mlegal", "legal")]))
    assert res.status_code == 200, res.text
    data = res.json()
    plan = data["plan"]
    items = {i["email"]: i for i in data["items"]}
    assert set(items) == {"g0@acme.example", "g1@acme.example", "g2@acme.example", "m0@acme.example"}
    assert plan["changes"] == data["confirm_required"] == 4
    assert plan["evaluated"] == 6  # active only: 4 Google, 1 M365, 1 CSV
    g1 = items["g1@acme.example"]
    assert (g1["from_template_name"], g1["to_template_name"]) == ("Portrait and campaign", "Sales")
    assert "multi_group" in g1["flags"] and plan["conflicts"] == 1
    assert g1["gmail_eligible"] is True and items["m0@acme.example"]["gmail_eligible"] is False
    assert items["m0@acme.example"]["source"] == "m365"  # S5: M365 users are tagged
    assert "group rule #1: Sales team" in g1["reason"]
    assert {e: employee(e) for e in world["ids"]} == before  # nothing stored
    assert data["breakdown_by_source"] == [{"source": "google", "count": 3}, {"source": "m365", "count": 1}]


def test_preview_validates_templates_sources_and_duplicates(env, world):
    tpl = world["tpl"]
    from app import models

    db = session()
    other = models.Organization(name="Other")
    db.add(other)
    db.flush()
    foreign = models.SignatureTemplate(organization_id=other.id, name="Foreign")
    db.add(foreign)
    db.commit()
    foreign_id = foreign.id
    db.close()
    cases = [
        ({"group_rules": [{"source": "google", "group_external_id": "sales", "template_id": foreign_id}],
          "ou_rules": []}, "unknown_template"),
        ({"group_rules": [{"source": "google", "group_external_id": "sales", "template_id": 999}],
          "ou_rules": []}, "unknown_template"),
        ({"group_rules": [{"source": "okta", "group_external_id": "sales", "template_id": tpl["sales"]}],
          "ou_rules": []}, "unknown_source"),
        ({"group_rules": [], "ou_rules": [{"source": "m365", "group_external_id": "x", "template_id": tpl["sales"]}]},
         "unknown_source"),
        ({"group_rules": [{"source": "google", "group_external_id": "sales", "template_id": tpl["sales"]}] * 2,
          "ou_rules": []}, "duplicate_rule"),
        ({"group_rules": [{"source": "google", "group_external_id": "", "template_id": tpl["sales"]}],
          "ou_rules": []}, "invalid_group"),
        ({"group_rules": [], "ou_rules": [], "default_template_id": foreign_id}, "unknown_template"),
    ]
    for b, code in cases:
        r = preview(env, b)
        assert r.status_code == 400, (b, r.text)
        assert r.json()["detail"]["code"] == code


def test_preview_flags_missing_and_empty_groups(env, world):
    tpl = world["tpl"]
    add_group("empty", [], name="Empty")
    data = preview(env, body(tpl, [("google", "gone", "sales"), ("google", "empty", "support")])).json()
    codes = {w["code"] for w in data["plan"]["warnings"]}
    assert {"missing_group", "zero_members"} <= codes
    assert data["plan"]["orphaned_rules"] == 1


def test_large_change_warning(env):
    seed_world(n_google=60, m365=0, csv=0, inactive=0)
    add_group("all", [f"g{i}@acme.example" for i in range(60)])
    data = preview(env, {"group_rules": [{"source": "google", "group_external_id": "all", "template_id": 2}],
                         "ou_rules": []}).json()
    assert data["plan"]["changes"] == 60
    assert any(w["code"] == "large_change" for w in data["plan"]["warnings"])


# ---- apply ----------------------------------------------------------------------------


def test_apply_needs_the_exact_count_then_writes_rules_assignments_and_audit(env, world):
    tpl = world["tpl"]
    plan = preview(env, body(tpl, [("google", "sales", "sales")])).json()["plan"]
    bad = apply(env, plan["id"], plan["changes"] + 1)
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "confirm_mismatch"
    assert employee("g0@acme.example")["template_id"] == tpl["default"]
    ok = apply(env, plan["id"], plan["changes"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["plan"]["status"] == "applied"
    g0 = employee("g0@acme.example")
    assert (g0["template_id"], g0["template_source"]) == (tpl["sales"], "rule") and g0["template_rule_id"]
    rules_now = env.get("/api/rules", headers=AUTH).json()
    assert [r["group_external_id"] for r in rules_now["group_rules"]] == ["sales"]
    assert rules_now["group_rules"][0]["governs"] == 2
    events = audit(env, plan_id=plan["id"])
    actions = [e["action"] for e in events]
    assert actions.count("template_assignment_changed") == 2
    assert {"rules_previewed", "rules_applied", "rules_apply_refused"} <= set(actions)
    applied = next(e for e in events if e["action"] == "rules_applied")
    assert "diff=+group:google:sales" in applied["detail"] and all(e["actor"] == "admin@example.org" for e in events)
    # Re-preview the same rules: nothing left to change.
    again = preview(env, body(tpl, [("google", "sales", "sales")])).json()["plan"]
    assert again["changes"] == 0 and again["reassignments"] == 0 and not again["rules_changed"]
    # Old rule set is stored as JSON on the plan (S7).
    from app import models

    db = session()
    assert '"rules": []' in db.get(models.RulePlan, plan["id"]).previous_rules_json
    db.close()


def test_a_plan_applies_once(env, world):
    plan = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()["plan"]
    assert apply(env, plan["id"], 2).status_code == 200
    again = apply(env, plan["id"], 2)
    assert again.status_code == 409 and again.json()["detail"]["code"] == "already_used"


def test_expired_plan_is_refused(env, world):
    from datetime import timedelta

    from app import models

    plan = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()["plan"]
    db = session()
    p = db.get(models.RulePlan, plan["id"])
    p.expires_at = p.created_at - timedelta(seconds=1)
    db.commit()
    db.close()
    res = apply(env, plan["id"], 2)
    assert res.status_code == 409 and res.json()["detail"]["code"] == "expired"
    assert employee("g0@acme.example")["template_source"] == "default"


@pytest.mark.parametrize("change", ["membership", "override_edit", "deactivate", "other_apply", "default_flip"])
def test_plan_goes_stale_when_any_resolver_input_changes(env, world, change):
    tpl = world["tpl"]
    plan = preview(env, body(tpl, [("google", "sales", "sales")])).json()["plan"]
    if change == "membership":
        set_members("sales", ["g0@acme.example"])
    elif change == "override_edit":
        p2 = env.post(f"/api/employees/{world['ids']['g3@acme.example']}/template-override/preview",
                      json={"template_id": tpl["legal"]}, headers=AUTH).json()["plan"]
        assert apply(env, p2["id"], 1).status_code == 200
    elif change == "deactivate":
        assert env.patch(f"/api/employees/{world['ids']['g0@acme.example']}", json={"active": False},
                         headers=AUTH).status_code == 200
    elif change == "other_apply":
        p2 = preview(env, body(tpl, [("google", "support", "support")])).json()["plan"]
        assert apply(env, p2["id"], p2["changes"]).status_code == 200
    elif change == "default_flip":
        assert env.patch(f"/api/templates/{tpl['legal']}", json={"is_default": True}, headers=AUTH).status_code == 200
    res = apply(env, plan["id"], plan["changes"])
    assert res.status_code == 409 and res.json()["detail"]["code"] == "stale"
    detail = env.get(f"/api/rules/plans/{plan['id']}", headers=AUTH).json()
    assert detail["plan"]["status"] == "stale"
    refused = [e for e in audit(env, plan_id=plan["id"]) if e["action"] == "rules_apply_refused"]
    assert refused and "reason=stale" in refused[0]["detail"]


def test_apply_is_refused_while_a_directory_sync_runs(env, world):
    from app import directory_sync

    plan = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()["plan"]
    assert directory_sync._sync_lock.acquire(blocking=False)
    try:
        res = apply(env, plan["id"], 2)
    finally:
        directory_sync._sync_lock.release()
    assert res.status_code == 409 and res.json()["detail"]["code"] == "sync_running"
    assert apply(env, plan["id"], 2).status_code == 200  # the plan itself is still usable


def test_database_locked_maps_to_409(env, world, monkeypatch):
    monkeypatch.setattr("app.rules.APPLY_BUSY_TIMEOUT_MS", 50)
    plan = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()["plan"]
    holder = sqlite3.connect(db_path(), timeout=0.05)
    holder.execute("BEGIN IMMEDIATE")
    try:
        res = apply(env, plan["id"], 2)
    finally:
        holder.rollback()
        holder.close()
    assert res.status_code == 409 and res.json()["detail"]["code"] == "db_locked"
    assert apply(env, plan["id"], 2).status_code == 200


def test_no_other_writer_can_commit_between_fingerprint_and_write(env, world, monkeypatch):
    """Devin's probe: a concurrent commit after the fingerprint check would make the applied
    plan disagree with the data. BEGIN IMMEDIATE holds the write lock for the whole apply."""
    outcome = {}

    def try_write(_db):
        other = sqlite3.connect(db_path(), timeout=0.05)
        try:
            other.execute("UPDATE employees SET active = 0 WHERE email = 'g0@acme.example'")
            other.commit()
            outcome["wrote"] = True
        except sqlite3.OperationalError as exc:
            outcome["error"] = str(exc)
        finally:
            other.close()

    monkeypatch.setattr("app.rules._after_fingerprint", try_write)
    plan = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()["plan"]
    assert apply(env, plan["id"], 2).status_code == 200
    assert "wrote" not in outcome and "locked" in outcome["error"]
    assert employee("g0@acme.example")["active"] is True


def test_concurrent_applies_of_the_same_plan_write_once(env, world):
    plan = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()["plan"]
    results = []

    def go():
        results.append(apply(env, plan["id"], 2).status_code)

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(200) == 1 and all(r == 409 for r in results if r != 200)
    changed = [e for e in audit(env, plan_id=plan["id"], limit=200) if e["action"] == "template_assignment_changed"]
    assert len(changed) == 2


# ---- priorities, reorder, reason-only changes ----------------------------------------


def test_naive_priority_swap_raises_integrity_error(env, world):
    """Probe: swapping two unique priorities in one flush collides; apply must not do this."""
    from app import models

    plan = preview(env, body(world["tpl"], [("google", "sales", "sales"), ("google", "support", "support")])).json()["plan"]
    assert apply(env, plan["id"], plan["changes"]).status_code == 200
    db = session()
    a, b = db.query(models.TemplateRule).order_by(models.TemplateRule.priority).all()
    a.priority, b.priority = b.priority, a.priority
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    db.close()


def test_reorder_swaps_priorities_and_moves_overlapping_users(env, world):
    tpl = world["tpl"]
    p1 = preview(env, body(tpl, [("google", "sales", "sales"), ("google", "support", "support")])).json()["plan"]
    assert apply(env, p1["id"], p1["changes"]).status_code == 200
    assert employee("g1@acme.example")["template_id"] == tpl["sales"]
    p2 = preview(env, body(tpl, [("google", "support", "support"), ("google", "sales", "sales")])).json()
    assert [i["email"] for i in p2["items"]] == ["g1@acme.example"]  # only the overlapping user
    assert apply(env, p2["plan"]["id"], 1).status_code == 200
    assert employee("g1@acme.example")["template_id"] == tpl["support"]
    prios = {r["group_external_id"]: r["priority"] for r in env.get("/api/rules", headers=AUTH).json()["group_rules"]}
    assert prios == {"support": 1, "sales": 2}


def test_rule_only_change_applies_with_confirm_zero(env, world):
    tpl = world["tpl"]
    p1 = preview(env, body(tpl, [("google", "sales", "sales")])).json()["plan"]
    assert apply(env, p1["id"], 2).status_code == 200
    # Add a rule on an empty group: rule set changes, no user changes.
    add_group("empty", [])
    p2 = preview(env, body(tpl, [("google", "sales", "sales"), ("google", "empty", "legal")])).json()["plan"]
    assert p2["changes"] == 0 and p2["rules_changed"] and p2["applicable"]
    assert apply(env, p2["id"], 0).status_code == 200
    assert len(env.get("/api/rules", headers=AUTH).json()["group_rules"]) == 2


def test_reason_only_change_is_applied_without_counting(env, world):
    """Same template from a different rule: stored reason moves, confirm count stays 0."""
    tpl = world["tpl"]
    p1 = preview(env, body(tpl, [("google", "sales", "sales")])).json()["plan"]
    apply(env, p1["id"], 2)
    p2 = preview(env, body(tpl, [], [("ou-sales", "sales")])).json()
    kinds = {i["email"]: i["kind"] for i in p2["items"]}
    assert kinds["g0@acme.example"] == "reassign" and p2["plan"]["changes"] == 1  # g2 changes template
    assert apply(env, p2["plan"]["id"], 1).status_code == 200
    rid = env.get("/api/rules", headers=AUTH).json()["ou_rules"][0]["id"]
    assert employee("g0@acme.example")["template_rule_id"] == rid
    reasons = [e for e in audit(env, plan_id=p2["plan"]["id"]) if e["action"] == "template_assignment_reason_changed"]
    assert len(reasons) == 2


def test_nothing_to_apply(env, world):
    plan = preview(env, body(world["tpl"])).json()["plan"]
    assert not plan["applicable"]
    res = apply(env, plan["id"], 0)
    assert res.status_code == 400 and res.json()["detail"]["code"] == "nothing_to_apply"


def test_org_default_change_goes_through_a_plan(env, world):
    tpl = world["tpl"]
    data = preview(env, body(tpl, default="legal")).json()
    assert data["plan"]["changes"] == 6
    assert apply(env, data["plan"]["id"], 6).status_code == 200
    assert employee("c0@acme.example")["template_id"] == tpl["legal"]
    assert employee("left0@acme.example")["template_id"] == tpl["default"]  # inactive: untouched
    ts = {t["id"]: t["is_default"] for t in env.get("/api/templates", headers=AUTH).json()}
    assert ts[tpl["legal"]] and not ts[tpl["default"]]


# ---- drift and missing groups ------------------------------------------------------------


def test_deleted_group_becomes_drift_listing_exactly_its_members(env, world):
    tpl = world["tpl"]
    p1 = preview(env, body(tpl, [("google", "sales", "sales")])).json()["plan"]
    apply(env, p1["id"], 2)
    delete_group("sales")
    overview = env.get("/api/rules", headers=AUTH).json()
    assert overview["group_rules"][0]["missing"] is True
    assert overview["drift"]["changes"] == 2 and overview["drift"]["orphaned"] == 1
    assert employee("g0@acme.example")["template_id"] == tpl["sales"]  # nothing moved yet
    drift = preview(env).json()
    assert drift["plan"]["kind"] == "drift"
    assert {i["email"] for i in drift["items"]} == {"g0@acme.example", "g1@acme.example"}
    assert all("drift" in i["flags"] for i in drift["items"])
    assert apply(env, drift["plan"]["id"], 2).status_code == 200
    assert employee("g0@acme.example")["template_source"] == "default"


def test_template_default_flip_changes_no_one_and_shows_drift(env, world):
    tpl = world["tpl"]
    before = {e: employee(e)["template_id"] for e in world["ids"]}
    assert env.patch(f"/api/templates/{tpl['legal']}", json={"is_default": True}, headers=AUTH).status_code == 200
    assert {e: employee(e)["template_id"] for e in world["ids"]} == before
    assert env.get("/api/rules", headers=AUTH).json()["drift"]["changes"] == 6
    new = env.post("/api/templates", json={"name": "New default", "is_default": True}, headers=AUTH)
    assert new.status_code == 200
    assert {e: employee(e)["template_id"] for e in world["ids"]} == before


# ---- overrides (one-user plans) and B3 writers -------------------------------------------


def test_override_is_a_one_user_plan(env, world):
    tpl = world["tpl"]
    add_group("allg", ["g0@acme.example", "g3@acme.example"])
    p0 = preview(env, body(tpl, [("google", "allg", "support")])).json()["plan"]
    assert apply(env, p0["id"], 2).status_code == 200
    delete_group("allg")  # drift for g0 and g3 exists; the override plan must not touch g3
    eid = world["ids"]["g0@acme.example"]
    res = env.post(f"/api/employees/{eid}/template-override/preview", json={"template_id": tpl["legal"]}, headers=AUTH)
    data = res.json()
    assert data["plan"]["kind"] == "override" and data["plan"]["changes"] == 1
    assert [i["email"] for i in data["items"]] == ["g0@acme.example"]
    assert apply(env, data["plan"]["id"], 1).status_code == 200
    assert employee("g0@acme.example")["template_source"] == "override"
    assert employee("g3@acme.example")["template_id"] == tpl["support"]  # drift left for review
    set_ev = [e for e in audit(env, category="overrides") if e["action"] == "template_override_set"]
    assert set_ev and set_ev[0]["plan_id"] == data["plan"]["id"]
    # Clear: falls back to what the rules give (the org default now).
    clr = env.post(f"/api/employees/{eid}/template-override/preview", json={"template_id": None}, headers=AUTH).json()
    assert clr["items"][0]["to_source"] == "default"
    assert apply(env, clr["plan"]["id"], 1).status_code == 200
    assert any(e["action"] == "template_override_cleared" for e in audit(env, category="overrides"))


def test_override_preview_refusals(env, world):
    ids, tpl = world["ids"], world["tpl"]
    r = env.post(f"/api/employees/{ids['left0@acme.example']}/template-override/preview",
                 json={"template_id": tpl["legal"]}, headers=AUTH)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "inactive"
    r = env.post(f"/api/employees/{ids['g0@acme.example']}/template-override/preview",
                 json={"template_id": None}, headers=AUTH)
    assert r.json()["detail"]["code"] == "no_override"
    r = env.post(f"/api/employees/{ids['g0@acme.example']}/template-override/preview",
                 json={"template_id": 999}, headers=AUTH)
    assert r.json()["detail"]["code"] == "unknown_template"
    assert env.post("/api/employees/9999/template-override/preview", json={"template_id": 1},
                    headers=AUTH).status_code == 404


def test_patch_employee_can_no_longer_set_template_id(env, world):
    eid = world["ids"]["g0@acme.example"]
    res = env.patch(f"/api/employees/{eid}", json={"template_id": world["tpl"]["legal"]}, headers=AUTH)
    assert res.status_code == 422
    assert employee("g0@acme.example")["template_id"] == world["tpl"]["default"]


def test_active_changes_are_audited(env, world):
    eid = world["ids"]["g0@acme.example"]
    env.patch(f"/api/employees/{eid}", json={"active": False}, headers=AUTH)
    ev = [e for e in audit(env) if e["action"] == "employee_active_changed"]
    assert ev and "active=True->False" in ev[0]["detail"]


def test_department_assign_pins_overrides_with_per_user_audit(env, world):
    from app import models

    db = session()
    for e in db.query(models.Employee).filter(models.Employee.email.in_(["g0@acme.example", "g1@acme.example"])):
        e.department = "Legal"
    db.commit()
    db.close()
    res = env.post("/api/employees/assign-department", json={"department": "Legal", "template_id": world["tpl"]["legal"]},
                   headers=AUTH)
    assert res.json()["updated"] == 2
    assert employee("g0@acme.example")["template_source"] == "override"
    ev = [e for e in audit(env, category="overrides") if e["action"] == "template_override_set"]
    assert len(ev) == 2 and all("via=department:Legal" in e["detail"] for e in ev)


def test_new_default_fills_only_null_templates(env):
    from app import models, services

    db = session()
    org = services.get_or_bootstrap_org(db)
    for t in db.query(models.SignatureTemplate):
        t.is_default = False
    db.add(models.Employee(organization_id=org.id, email="null@acme.example", template_id=None))
    db.commit()
    db.close()
    res = env.post("/api/templates", json={"name": "Fresh", "is_default": True}, headers=AUTH)
    assert employee("null@acme.example")["template_id"] == res.json()["id"]
    assert any(e["action"] == "template_default_filled" for e in audit(env, category="rules"))


# ---- legacy pins --------------------------------------------------------------------------


def test_legacy_pins_are_kept_then_released_by_their_own_plan(env, world):
    from app import models

    tpl = world["tpl"]
    db = session()
    db.query(models.Employee).filter(models.Employee.email == "g0@acme.example").one().template_source = "legacy"
    db.commit()
    db.close()
    data = preview(env, body(tpl, [("google", "sales", "sales")])).json()
    assert [i["email"] for i in data["items"]] == ["g1@acme.example"]
    assert data["plan"]["legacy_pinned"] == 1
    assert any(w["code"] == "legacy_pins" for w in data["plan"]["warnings"])
    apply(env, data["plan"]["id"], 1)
    rel = env.post("/api/rules/release-legacy/preview", headers=AUTH).json()
    assert rel["plan"]["kind"] == "release_legacy"
    assert [(i["email"], i["from_source"], i["to_source"]) for i in rel["items"]] == [("g0@acme.example", "legacy", "rule")]
    assert apply(env, rel["plan"]["id"], 1).status_code == 200
    assert employee("g0@acme.example")["template_id"] == tpl["sales"]


# ---- read models --------------------------------------------------------------------------


def test_explain_shows_every_level_and_the_fallback(env, world):
    tpl = world["tpl"]
    p = preview(env, body(tpl, [("google", "sales", "sales"), ("google", "support", "support")],
                          [("ou-sales", "legal")])).json()["plan"]
    apply(env, p["id"], p["changes"])
    eid = world["ids"]["g1@acme.example"]
    ex = env.get(f"/api/employees/{eid}/template-explain", headers=AUTH).json()
    assert [g["template_name"] for g in ex["levels"]["group_rules"]] == ["Sales", "Support"]
    assert ex["levels"]["ou_rule"]["match"]["path"] == "/Sales"
    assert ex["resolved"]["template_name"] == "Sales" and "multi_group" in ex["resolved"]["flags"]
    assert ex["stored"]["source"] == "rule" and ex["drift"] is False
    assert ex["fallback_if_override_cleared"]["template_name"] == "Sales"
    m = env.get(f"/api/employees/{world['ids']['m0@acme.example']}/template-explain", headers=AUTH).json()
    assert m["levels"]["ou_rule"] is None


def test_rules_overview_version_changes_after_apply(env, world):
    v0 = env.get("/api/rules", headers=AUTH).json()["rules_version"]
    p = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()["plan"]
    assert env.get("/api/rules", headers=AUTH).json()["rules_version"] == v0  # preview stores nothing
    apply(env, p["id"], 2)
    assert env.get("/api/rules", headers=AUTH).json()["rules_version"] != v0


def test_plan_paging_filters_and_csv(env, world):
    tpl = world["tpl"]
    data = preview(env, body(tpl, [("google", "sales", "sales"), ("google", "support", "support"),
                                   ("m365", "mlegal", "legal")])).json()
    pid = data["plan"]["id"]
    page = env.get(f"/api/rules/plans/{pid}?page=2&page_size=2", headers=AUTH).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    assert env.get(f"/api/rules/plans/{pid}?source=m365", headers=AUTH).json()["total"] == 1
    assert env.get(f"/api/rules/plans/{pid}?flag=multi_group", headers=AUTH).json()["total"] == 1
    assert env.get(f"/api/rules/plans/{pid}?q=G2", headers=AUTH).json()["total"] == 1
    assert env.get(f"/api/rules/plans/{pid}?to_template_id={tpl['legal']}", headers=AUTH).json()["total"] == 1
    csv_text = env.get(f"/api/rules/plans/{pid}/items.csv", headers=AUTH).text
    assert csv_text.splitlines()[0].startswith("name,email,source")
    assert len(csv_text.strip().splitlines()) == 5


def test_csv_neutralises_formulas():
    from app.rules import safe_csv_cell

    assert safe_csv_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and safe_csv_cell("ok") == "ok"


def test_audit_filters_paging_and_csv(env, world):
    p = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()["plan"]
    apply(env, p["id"], 2)
    rules_ev = audit(env, category="rules")
    assert rules_ev and all(e["action"] in {"rules_previewed", "rules_applied", "template_assignment_changed",
                                            "rules_apply_refused"} for e in rules_ev)
    first = audit(env, limit=1)
    older = audit(env, before_id=first[0]["id"], limit=200)
    assert all(e["id"] < first[0]["id"] for e in older)
    assert audit(env, q="g0@acme")[0]["action"] == "template_assignment_changed"
    assert env.get("/api/audit?category=nope", headers=AUTH).status_code == 400
    csv_text = env.get(f"/api/audit.csv?plan_id={p['id']}", headers=AUTH).text
    assert csv_text.splitlines()[0] == "time,actor,action,plan_id,detail"
    assert sum(1 for line in csv_text.splitlines() if "template_assignment_changed" in line) == 2


def test_template_preview_uses_a_sample_person(env, world):
    r = env.get(f"/api/templates/{world['tpl']['sales']}/preview", headers=AUTH)
    assert r.status_code == 200 and "Julia" in r.json()["html"] and "acme.example" not in r.json()["html"]
    assert env.get("/api/templates/9999/preview", headers=AUTH).status_code == 404


def test_apply_changes_rendered_signatures_only_for_changed_users(env, world):
    """2b premise: after apply, only the changed users' desired Gmail signature differs."""
    from app import gmail_push, models
    from app.gmail_push import content_hash
    
    # Give templates distinct CTAs so they render differently (empty bootstrap default)
    db = session()
    for name in ["Sales", "Support", "Legal"]:
        tpl = db.query(models.SignatureTemplate).filter_by(name=name).first()
        if tpl:
            tpl.cta_label = f"{name} CTA"
            tpl.cta_url = f"https://{name.lower()}.acme.example"
    db.commit()
    db.close()

    def hashes():
        db = session()
        org = db.query(models.Organization).first()
        out = {e.email: content_hash(gmail_push.desired_signature(db, org, e).html)
               for e in db.query(models.Employee).filter(models.Employee.active.is_(True))}
        db.close()
        return out

    before = hashes()
    data = preview(env, body(world["tpl"], [("google", "sales", "sales")])).json()
    apply(env, data["plan"]["id"], 2)
    after = hashes()
    assert {e for e in before if before[e] != after[e]} == {i["email"] for i in data["items"]}


# ---- consistency and scale ----------------------------------------------------------------


def test_random_rule_sets_preview_equals_apply_and_converges(env):
    import random

    w = seed_world(n_google=30, m365=5, csv=2, inactive=2)
    tpl = w["tpl"]
    rnd = random.Random(2026)
    users = [f"g{i}@acme.example" for i in range(30)]
    for k in range(6):
        add_group(f"grp{k}", rnd.sample(users, rnd.randint(0, 12)))
    add_group("m-grp", [f"m{i}@acme.example" for i in range(3)], source="m365")
    paths = ["/", "/A", "/A/B", "/A/B/C", "/AB", "/D"]
    for p in paths:
        add_group(f"ou{p}", [u for i, u in enumerate(users) if paths[i % len(paths)] == p], kind="orgunit", name=p)
    names = ["default", "sales", "support", "legal"]
    for _ in range(5):
        groups = rnd.sample([("google", f"grp{k}") for k in range(6)] + [("m365", "m-grp")], rnd.randint(0, 5))
        b = {
            "group_rules": [{"source": s, "group_external_id": g, "template_id": tpl[rnd.choice(names)],
                             "enabled": rnd.random() > 0.2} for s, g in groups],
            "ou_rules": [{"group_external_id": f"ou{p}", "template_id": tpl[rnd.choice(names)],
                          "include_sub_ous": rnd.random() > 0.3, "enabled": rnd.random() > 0.2}
                         for p in rnd.sample(paths, rnd.randint(0, 4))],
        }
        data = preview(env, b).json()
        before = {e: employee(e) for e in w["ids"]}
        if data["plan"]["applicable"]:
            assert apply(env, data["plan"]["id"], data["plan"]["changes"]).status_code == 200
        changed = {e for e in w["ids"] if employee(e)["template_id"] != before[e]["template_id"]}
        assert changed == {i["email"] for i in data["items"] if i["kind"] == "change"}
        again = preview(env, b).json()["plan"]
        assert again["changes"] == 0 and again["reassignments"] == 0


def test_preview_scales_to_300_users(env):
    w = seed_world(n_google=300, m365=0, csv=0, inactive=0)
    users = [f"g{i}@acme.example" for i in range(300)]
    for k in range(60):
        add_group(f"grp{k}", users[k * 5:(k * 5) + 20])
    deep = ["/", "/L1", "/L1/L2", "/L1/L2/L3", "/L1/L2/L3/L4", "/L1/L2/L3/L4/L5"]
    for i, p in enumerate(deep):
        add_group(f"ou{i}", users[i::6], kind="orgunit", name=p)
    b = {"group_rules": [{"source": "google", "group_external_id": f"grp{k}", "template_id": w["tpl"]["sales"]}
                         for k in range(60)],
         "ou_rules": [{"group_external_id": "ou1", "template_id": w["tpl"]["legal"]}]}
    start = time.perf_counter()
    data = preview(env, b).json()
    assert time.perf_counter() - start < 3.0
    assert data["plan"]["evaluated"] == 300
