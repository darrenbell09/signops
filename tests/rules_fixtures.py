"""Shared seeding helpers for the slice 2c rule tests."""

from tests.session_fixtures import ADMIN_EMAIL, csrf_headers, issue_session

# Historical names kept so existing imports keep working. AUTH is empty: the env fixture
# attaches a signed-in session cookie; CSRF is added by helpers that mutate.
ADMIN = ADMIN_EMAIL
AUTH: dict[str, str] = {}


def session():
    import app.db as dbmod

    return dbmod.SessionLocal()


def seed_world(n_google=4, m365=1, csv=1, inactive=1):
    """Templates Default/Sales/Support/Legal; Google users g0..; M365 user; CSV user; leaver.
    Returns dict with template ids and employee ids by email."""
    from app import models, services

    db = session()
    org = services.get_or_bootstrap_org(db)
    default = db.query(models.SignatureTemplate).filter_by(organization_id=org.id, is_default=True).one()
    tpl = {"default": default.id}
    for name in ("Sales", "Support", "Legal"):
        t = models.SignatureTemplate(organization_id=org.id, name=name, legal_notice_id=default.legal_notice_id)
        db.add(t)
        db.flush()
        tpl[name.lower()] = t.id

    def add(email, source, ext, active=True):
        db.add(models.Employee(organization_id=org.id, email=email, first_name=email.split("@")[0].title(),
                               last_name="Test", source=source, external_id=ext, active=active,
                               template_id=default.id, template_source="default"))

    for i in range(n_google):
        add(f"g{i}@acme.example", "google", f"gid{i}")
    for i in range(m365):
        add(f"m{i}@acme.example", "m365", f"mid{i}")
    for i in range(csv):
        add(f"c{i}@acme.example", "csv", "")
    for i in range(inactive):
        add(f"left{i}@acme.example", "google", f"gleft{i}", active=False)
    db.commit()
    ids = {e.email: e.id for e in db.query(models.Employee).all()}
    org_id = org.id
    db.close()
    return {"tpl": tpl, "ids": ids, "org_id": org_id}


def add_group(ext, emails, *, source="google", kind="group", name=None, email=""):
    from app import models

    db = session()
    org_id = db.query(models.Organization).first().id
    g = models.DirectoryGroup(organization_id=org_id, source=source, external_id=ext, kind=kind,
                              name=name or ext, email=email)
    db.add(g)
    db.flush()
    for e in emails:
        emp = db.query(models.Employee).filter_by(email=e).one()
        db.add(models.DirectoryGroupMember(group_id=g.id, employee_id=emp.id))
    db.commit()
    gid = g.id
    db.close()
    return gid


def set_members(ext, emails):
    from app import models

    db = session()
    g = db.query(models.DirectoryGroup).filter_by(external_id=ext).one()
    for m in list(g.members):
        g.members.remove(m)
    db.flush()
    for e in emails:
        emp = db.query(models.Employee).filter_by(email=e).one()
        g.members.append(models.DirectoryGroupMember(employee_id=emp.id))
    db.commit()
    db.close()


def delete_group(ext):
    from app import models

    db = session()
    db.delete(db.query(models.DirectoryGroup).filter_by(external_id=ext).one())
    db.commit()
    db.close()


def employee(email):
    from app import models

    db = session()
    e = db.query(models.Employee).filter_by(email=email).one()
    out = {"template_id": e.template_id, "template_source": e.template_source,
           "template_rule_id": e.template_rule_id, "active": e.active, "id": e.id}
    db.close()
    return out


def _headers(client, extra=None):
    headers = dict(AUTH)
    if extra:
        headers.update(extra)
    # Mutating calls need CSRF when a session cookie is present.
    try:
        headers.update(csrf_headers(client))
    except AssertionError:
        pass
    return headers


def preview(client, body=None):
    headers = _headers(client)
    if body is None:
        return client.post("/api/rules/preview", headers=headers)
    return client.post("/api/rules/preview", json=body, headers=headers)


def apply(client, plan_id, confirm):
    return client.post(
        f"/api/rules/plans/{plan_id}/apply",
        json={"confirm": confirm},
        headers=_headers(client),
    )


def audit(client, **params):
    return client.get("/api/audit", params=params, headers=AUTH).json()
