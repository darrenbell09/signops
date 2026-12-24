"""GOOGLE_CUSTOMER_ID rules, first-read hint and the root OU (Google directory adapter)."""

import httpx
import pytest

from app.config import Settings
from app.providers.directory_google import (
    GoogleWorkspaceDirectoryProvider,
    customer_id_problem,
)
from app.providers.directory_http import DirectoryConfigError, DirectoryError
from tests.test_directory_google import CUSTOMER, Admin, key_file, provider  # noqa: F401

SUBJECT = "signops-reader@acme.example"
ADMIN_TOKEN = "admin-token-for-tests-0123456789abcdef"


def _settings(**kw):
    return Settings(_env_file=None, google_service_account_key_file="/etc/signops/sa.json", **kw)


@pytest.mark.parametrize(
    "customer, subject, ok",
    [
        ("C01abc23d", None, True),
        ("C0abcd12", None, True),  # 7 characters after C
        ("C01abc23d", SUBJECT, True),
        ("my_customer", SUBJECT, True),
        ("", SUBJECT, True),  # falls back to my_customer, which resolves for the subject
        ("my_customer", None, False),
        ("", None, False),
        ("  ", None, False),
        ("c01abc23d", None, False),  # lower-case c is not a customer ID
        ("C", None, False),
        ("C0", None, False),  # too short to be a customer ID
        ("C0abc1", None, False),  # 5 after C: still too short
        ("C0", SUBJECT, False),
        ("my_customer", "   ", False),  # a whitespace-only subject does not unlock my_customer
        ("", "\t ", False),
        ("C01ab-c23d", None, False),
        ("acme.example", None, False),
        ("acme.example", SUBJECT, False),
        ("C" + "a" * 40, None, False),
    ],
)
def test_customer_id_rules(customer, subject, ok):
    problem = customer_id_problem(_settings(google_customer_id=customer, google_admin_subject=subject))
    assert (problem is None) is ok
    if not ok:
        assert "Admin console > Account > Account settings > Customer ID" in problem


def test_default_is_unset_and_reported_missing():
    p = GoogleWorkspaceDirectoryProvider(_settings())
    assert p.missing_settings() == ["GOOGLE_CUSTOMER_ID"]
    status = p.status()
    assert status["configured"] is False
    assert any("GOOGLE_CUSTOMER_ID" in w and "Customer ID" in w for w in status["warnings"])


def test_my_customer_without_subject_fails_before_any_call(key_file):
    path, _ = key_file
    admin = Admin()
    with pytest.raises(DirectoryConfigError) as info:
        provider(admin, path, google_customer_id="my_customer").fetch()
    msg = str(info.value)
    assert "my_customer only works with GOOGLE_ADMIN_SUBJECT" in msg
    assert "Account settings > Customer ID" in msg
    assert admin.calls == []  # no token request, no Directory API call


def test_my_customer_with_subject_still_works(key_file):
    path, _ = key_file
    admin = Admin(customer="my_customer")
    snap = provider(admin, path, google_customer_id="my_customer", google_admin_subject=SUBJECT).fetch()
    assert len(snap.people) == 2


@pytest.mark.parametrize(
    "response, expected",
    [
        (
            httpx.Response(400, json={"error": {"code": 400, "message": "Invalid Input",
                                                "errors": [{"message": "Invalid Input", "domain": "global", "reason": "invalid"}]}}),
            "HTTP 400 invalid",
        ),
        (
            httpx.Response(404, json={"error": {"code": 404, "message": "Domain not found.", "status": "NOT_FOUND",
                                                "errors": [{"reason": "notFound"}]}}),
            "HTTP 404 NOT_FOUND notFound",
        ),
    ],
)
def test_first_read_400_or_404_hints_at_customer_id(key_file, response, expected):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/users"] = [response]
    with pytest.raises(DirectoryConfigError) as info:
        provider(admin, path).fetch()
    msg = str(info.value)
    assert f"({expected})" in msg
    assert "Check that GOOGLE_CUSTOMER_ID is correct" in msg
    assert "Invalid Input" not in msg and "Domain not found" not in msg  # no response text


def test_later_404_has_reason_but_no_customer_hint(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/groups"] = [
        httpx.Response(404, json={"error": {"code": 404, "message": "Domain not found.", "errors": [{"reason": "notFound"}]}})
    ]
    with pytest.raises(DirectoryError) as info:
        provider(admin, path).fetch()
    assert not isinstance(info.value, DirectoryConfigError)
    assert "(HTTP 404 notFound)" in str(info.value)
    assert "GOOGLE_CUSTOMER_ID" not in str(info.value)


# ---- root OU -------------------------------------------------------------------


def test_root_ou_is_mirrored_with_its_direct_members(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/users"] = [
        httpx.Response(200, json={"users": [
            {"id": "r1", "primaryEmail": "admin@acme.example", "orgUnitPath": "/"},
            {"id": "s1", "primaryEmail": "sam@acme.example", "orgUnitPath": "/Sales"},
        ]})
    ]
    snap = provider(admin, path).fetch()
    ous = {g.name: g for g in snap.groups if g.kind == "orgunit"}
    assert set(ous) == {"/", "/IT", "/Sales"}
    root = ous["/"]
    assert root.external_id == "/"
    assert root.member_external_ids == ["r1"]  # direct members only, not the whole tree
    assert ous["/Sales"].member_external_ids == ["s1"]


def test_root_ou_present_even_when_tenant_has_no_child_ous(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/users"] = [
        httpx.Response(200, json={"users": [{"id": "r1", "primaryEmail": "admin@acme.example", "orgUnitPath": "/"}]})
    ]
    admin.queue[f"/admin/directory/v1/customer/{CUSTOMER}/orgunits"] = [httpx.Response(200, json={})]
    snap = provider(admin, path).fetch()
    ous = [g for g in snap.groups if g.kind == "orgunit"]
    assert [(g.external_id, g.name, g.member_external_ids) for g in ous] == [("/", "/", ["r1"])]


def test_root_ou_keyed_slash_even_if_google_returns_an_id(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue[f"/admin/directory/v1/customer/{CUSTOMER}/orgunits"] = [
        httpx.Response(200, json={"organizationUnits": [{"orgUnitId": "root-id", "orgUnitPath": "/", "name": "Acme"}]})
    ]
    snap = provider(admin, path).fetch()
    roots = [g for g in snap.groups if g.kind == "orgunit" and g.name == "/"]
    assert len(roots) == 1 and roots[0].external_id == "/"
    assert not any(g.external_id == "root-id" for g in snap.groups)


def test_whitespace_subject_is_not_used_for_the_token(key_file):
    from tests.directory_fixtures import decode_jwt

    path, _ = key_file
    admin = Admin()
    p = provider(admin, path, google_admin_subject="   ")
    assert p.status()["auth_method"] == "service_account_role"
    p.fetch()
    _, claims, _, _ = decode_jwt(admin.assertions[0])
    assert "sub" not in claims


# ---- sync: root OU upgrade path ------------------------------------------------


def test_existing_root_row_keyed_by_orgunit_id_is_rekeyed_not_duplicated(client):
    import app.db as dbmod
    from app import models
    from app.directory_sync import apply_snapshot
    from app.providers.base import DirectoryGroup, DirectoryPerson, DirectorySnapshot
    from app.services import get_or_bootstrap_org

    db = dbmod.SessionLocal()
    try:
        org = get_or_bootstrap_org(db)
        person = DirectoryPerson(email="admin@acme.example", external_id="r1")

        def run_with(groups):
            run = models.DirectorySyncRun(organization_id=org.id, provider="google", status="running")
            db.add(run)
            db.flush()
            apply_snapshot(db, org, DirectorySnapshot(provider="google", people=[person], groups=groups), run)
            db.commit()

        # An older install stored the root OU under Google's orgUnitId.
        run_with([DirectoryGroup(external_id="id:root", name="/", kind="orgunit", member_external_ids=["r1"])])
        old = db.query(models.DirectoryGroup).filter_by(source="google", name="/").one()
        old_id = old.id

        run_with([DirectoryGroup(external_id="/", name="/", kind="orgunit", member_external_ids=["r1"])])
        rows = db.query(models.DirectoryGroup).filter_by(source="google", kind="orgunit", name="/").all()
        assert len(rows) == 1
        assert rows[0].id == old_id and rows[0].external_id == "/"
        admin_emp = db.query(models.Employee).filter_by(email="admin@acme.example").one()
        assert [m.employee_id for m in rows[0].members] == [admin_emp.id]

        # A third run is a no-op on the same row.
        run_with([DirectoryGroup(external_id="/", name="/", kind="orgunit", member_external_ids=["r1"])])
        assert db.query(models.DirectoryGroup).filter_by(source="google", name="/").one().id == old_id
    finally:
        db.close()


# ---- API: sync refuses to start with an unusable customer ID ------------------------


def test_sync_endpoint_reports_customer_id_missing(client, monkeypatch, tmp_path):
    from app.config import get_settings

    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_KEY_FILE", str(tmp_path / "sa.json"))
    monkeypatch.setenv("GOOGLE_CUSTOMER_ID", "my_customer")
    get_settings.cache_clear()
    auth = {"Authorization": f"Bearer {ADMIN_TOKEN}"}

    res = client.post("/api/directory/sync/google", headers=auth)
    assert res.status_code == 400
    assert "GOOGLE_CUSTOMER_ID" in res.json()["detail"]

    status = client.get("/api/directory/status", headers=auth).json()
    google = next(p for p in status["providers"] if p["provider"] == "google")
    assert google["configured"] is False and "GOOGLE_CUSTOMER_ID" in google["missing"]
    assert any("my_customer only works with GOOGLE_ADMIN_SUBJECT" in w for w in google["warnings"])
