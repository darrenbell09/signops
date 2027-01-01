"""Slice 2c: directory sync assigns joiners by the rules, leaves movers as drift (S1, S7)."""

import pytest

from app.providers.base import DirectoryGroup, DirectoryPerson, DirectorySnapshot
from tests.rules_fixtures import AUTH, apply, audit, employee, preview, session


class FakeGoogle:
    name = "google"

    def __init__(self):
        self.people = [DirectoryPerson(email=f"u{i}@acme.example", external_id=f"x{i}", display_name=f"U {i}")
                       for i in range(3)]
        self.groups = [
            DirectoryGroup(external_id="sales", name="Sales", member_external_ids=["x0"]),
            DirectoryGroup(external_id="ou-root", name="/", kind="orgunit", member_external_ids=["x2"]),
            DirectoryGroup(external_id="ou-sales", name="/Sales", kind="orgunit", member_external_ids=["x0", "x1"]),
        ]

    def status(self):
        return {"provider": self.name, "label": "Fake Google", "configured": True, "auth_method": "keyless",
                "missing": [], "permissions": [], "warnings": []}

    def fetch(self):
        return DirectorySnapshot(provider=self.name, people=list(self.people), groups=list(self.groups))


@pytest.fixture()
def google(env, monkeypatch):
    provider = FakeGoogle()
    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"google": provider})
    return provider


def sync(client):
    res = client.post("/api/directory/sync/google", headers=AUTH)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "success", res.json()
    return res.json()


def templates(client):
    from app import models

    db = session()
    org = db.query(models.Organization).first()
    default = db.query(models.SignatureTemplate).filter_by(is_default=True).one()
    out = {"default": default.id}
    for name in ("Sales", "OU"):
        t = models.SignatureTemplate(organization_id=org.id, name=name)
        db.add(t)
        db.flush()
        out[name.lower()] = t.id
    db.commit()
    db.close()
    return out


def install_rules(client, tpl):
    data = preview(client, {
        "group_rules": [{"source": "google", "group_external_id": "sales", "template_id": tpl["sales"]}],
        "ou_rules": [{"group_external_id": "ou-sales", "template_id": tpl["ou"]}],
    }).json()
    res = apply(client, data["plan"]["id"], data["plan"]["changes"])
    assert res.status_code == 200, res.text


def test_joiners_get_their_rule_template_in_the_sync(google, env):
    sync(env)
    tpl = templates(env)
    install_rules(env, tpl)
    google.people.append(DirectoryPerson(email="new@acme.example", external_id="x9", display_name="New"))
    google.groups[2].member_external_ids.append("x9")
    sync(env)
    new = employee("new@acme.example")
    assert (new["template_id"], new["template_source"]) == (tpl["ou"], "rule")
    joined = [e for e in audit(env) if e["action"] == "rule_assignment_on_join"]
    assert len(joined) == 4  # the 3 from the first sync, then exactly the one new joiner
    assert "email=new@acme.example" in joined[0]["detail"] and "(rule)" in joined[0]["detail"]
    assert env.get("/api/rules", headers=AUTH).json()["drift"] is None  # null when nothing drifted


def test_movers_are_drift_for_review_not_moved(google, env):
    sync(env)
    tpl = templates(env)
    install_rules(env, tpl)
    assert employee("u1@acme.example")["template_id"] == tpl["ou"]
    google.groups[0].member_external_ids.append("x1")  # u1 joins Sales group
    sync(env)
    assert employee("u1@acme.example")["template_id"] == tpl["ou"]  # unchanged until IT reviews
    drift = env.get("/api/rules", headers=AUTH).json()["drift"]
    assert drift["changes"] == 1 and drift["detected_at"]
    ev = [e for e in audit(env) if e["action"] == "rule_drift_detected"]
    assert ev and "changes=1" in ev[0]["detail"] and ev[0]["actor"] == "admin@example.org"


def test_deleted_group_leaves_rule_missing_and_members_drift(google, env):
    sync(env)
    tpl = templates(env)
    install_rules(env, tpl)
    google.groups = [g for g in google.groups if g.external_id != "sales"]
    sync(env)
    overview = env.get("/api/rules", headers=AUTH).json()
    assert overview["group_rules"][0]["missing"] is True
    assert overview["drift"]["changes"] == 1  # u0 would fall back to the OU rule
    assert employee("u0@acme.example")["template_id"] == tpl["sales"]


def test_suspended_users_are_not_evaluated_or_moved(google, env):
    sync(env)
    tpl = templates(env)
    google.people = [p for p in google.people if p.external_id != "x0"]
    sync(env)
    assert employee("u0@acme.example")["active"] is False
    data = preview(env, {"group_rules": [{"source": "google", "group_external_id": "sales",
                                          "template_id": tpl["sales"]}], "ou_rules": []}).json()
    assert data["items"] == [] and data["plan"]["evaluated"] == 2


def test_csv_adopted_rows_are_not_joiners(google, env):
    from app import models, services

    db = session()
    org = services.get_or_bootstrap_org(db)
    default = db.query(models.SignatureTemplate).filter_by(is_default=True).one()
    db.add(models.Employee(organization_id=org.id, email="u0@acme.example", source="csv",
                           template_id=default.id, template_source="default"))
    db.commit()
    db.close()
    sync(env)
    joined = {e["detail"].split()[0] for e in audit(env) if e["action"] == "rule_assignment_on_join"}
    assert joined == {"email=u1@acme.example", "email=u2@acme.example"}


def test_a_drift_failure_does_not_fail_the_sync(google, env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("drift exploded")

    monkeypatch.setattr("app.rules.drift_summary", boom)
    result = sync(env)
    assert result["created"] == 3
    assert any(e["action"] == "rule_drift_failed" for e in audit(env))
