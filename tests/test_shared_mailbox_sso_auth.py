"""R13: viewer and missing-CSRF gates for shared-mailbox create and link-m365."""

from tests.test_it_signin import add_user, csrf, idp, sign_in, sso_client  # noqa: F401

CREATE_BODY = {
    "email": "board@example.com",
    "external_id": "aaaaaaaa-1111-2222-3333-444444444444",
    "display_name": "Board",
}


def test_viewer_cannot_create_shared_mailbox(sso_client, idp):
    add_user("viewer@example.com", "viewer")
    assert sign_in(sso_client, idp, preferred_username="viewer@example.com", oid="oid-v").status_code == 303
    res = sso_client.post(
        "/api/employees/shared-mailbox",
        json=CREATE_BODY,
        headers=csrf(sso_client),
    )
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "read_only"


def test_create_shared_mailbox_requires_csrf(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    res = sso_client.post("/api/employees/shared-mailbox", json=CREATE_BODY)
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "csrf"


def _shared_csv_row(sso_client):
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        emp = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            source="csv",
            external_id="",
            shared_mailbox_flag_source="manual",
        )
        db.add(emp)
        db.commit()
        db.refresh(emp)
        return emp.id
    finally:
        db.close()


def test_viewer_cannot_link_m365(sso_client, idp):
    add_user("viewer@example.com", "viewer")
    assert sign_in(sso_client, idp, preferred_username="viewer@example.com", oid="oid-v").status_code == 303
    emp_id = _shared_csv_row(sso_client)
    res = sso_client.post(
        f"/api/employees/{emp_id}/link-m365",
        json={"external_id": "aaaaaaaa-1111-2222-3333-444444444444"},
        headers=csrf(sso_client),
    )
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "read_only"


def test_link_m365_requires_csrf(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    emp_id = _shared_csv_row(sso_client)
    res = sso_client.post(
        f"/api/employees/{emp_id}/link-m365",
        json={"external_id": "aaaaaaaa-1111-2222-3333-444444444444"},
    )
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "csrf"
