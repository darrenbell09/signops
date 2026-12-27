"""PATCH bodies: an explicit null for a NOT NULL column is a 422 (it used to 500 on the
IntegrityError); omitting a field leaves it unchanged; "" still clears text fields; nullable
columns (org logo, template legal notice) still accept null."""

import inspect

import pytest
from pydantic import BaseModel, ValidationError

from app import models, schemas
from tests.rules_fixtures import AUTH

UPDATE_SCHEMAS = {
    schemas.OrgUpdate: models.Organization,
    schemas.TemplateUpdate: models.SignatureTemplate,
    schemas.EmployeeUpdate: models.Employee,
    schemas.BrandKitUpdate: models.BrandKit,
}


def test_every_update_schema_is_audited():
    found = {cls for _, cls in inspect.getmembers(schemas, inspect.isclass)
             if issubclass(cls, BaseModel) and cls.__name__.endswith(("Update", "Patch"))}
    assert found == set(UPDATE_SCHEMAS)


@pytest.mark.parametrize("schema", list(UPDATE_SCHEMAS), ids=lambda c: c.__name__)
def test_null_is_refused_exactly_for_not_null_columns(schema):
    table = UPDATE_SCHEMAS[schema].__table__
    for field in schema.model_fields:
        # API-only control fields (e.g. Phase 5 restore_visual / confirm_detach) are not columns.
        if field not in table.c:
            continue
        column = table.c[field]
        try:
            schema.model_validate({field: None})
            accepted = True
        except ValidationError as exc:
            assert exc.errors()[0]["loc"] == (field,)
            accepted = False
        assert accepted == bool(column.nullable), f"{schema.__name__}.{field}"


ORG_FIELDS = [
    "name", "primary_color", "accent_color", "font_stack", "website_url",
    "internal_domains", "internal_signature_mode",
]
EMP_FIELDS = ["first_name", "last_name", "job_title", "department", "phone", "mobile",
              "linkedin_url", "x_url", "photo_url", "active", "is_shared_mailbox"]
TPL_FIELDS = ["name", "layout", "show_photo", "show_logo", "cta_label", "cta_url", "social_linkedin",
              "social_x", "social_website", "locked", "is_default",
              "compact_reply_enabled", "compact_include_legal"]


@pytest.mark.parametrize("field", ORG_FIELDS)
def test_org_null_is_422_and_unchanged(env, field):
    before = env.get("/api/org", headers=AUTH).json()
    r = env.patch("/api/org", json={field: None}, headers=AUTH)
    assert r.status_code == 422, r.text
    assert "may be omitted but not null" in r.text
    assert env.get("/api/org", headers=AUTH).json() == before


def test_org_empty_website_clears_and_null_logo_is_allowed(env):
    assert env.patch("/api/org", json={"website_url": "https://acme.example"}, headers=AUTH).status_code == 200
    r = env.patch("/api/org", json={"website_url": "", "logo_asset_id": None}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["website_url"] == "" and r.json()["logo_asset_id"] is None


@pytest.fixture()
def person(env):
    r = env.post("/api/employees/import", headers=AUTH, files={"file": (
        "p.csv", b"email,first_name,linkedin,x\nada@acme.example,Ada,https://www.linkedin.com/in/ada,https://x.com/ada\n",
        "text/csv")})
    assert r.status_code == 200, r.text
    return env.get("/api/employees", headers=AUTH).json()[0]


@pytest.mark.parametrize("field", EMP_FIELDS)
def test_employee_null_is_422_and_unchanged(env, person, field):
    r = env.patch(f"/api/employees/{person['id']}", json={field: None}, headers=AUTH)
    assert r.status_code == 422, r.text
    assert "may be omitted but not null" in r.text
    after = next(e for e in env.get("/api/employees", headers=AUTH).json() if e["id"] == person["id"])
    assert after == person


def test_employee_empty_string_clears_links(env, person):
    r = env.patch(f"/api/employees/{person['id']}", json={"linkedin_url": "", "x_url": ""}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["linkedin_url"] == "" and r.json()["x_url"] == ""


@pytest.mark.parametrize("field", TPL_FIELDS)
def test_template_null_is_422_and_unchanged(env, field):
    tpl = env.get("/api/templates", headers=AUTH).json()[0]
    r = env.patch(f"/api/templates/{tpl['id']}", json={field: None}, headers=AUTH)
    assert r.status_code == 422, r.text
    after = next(t for t in env.get("/api/templates", headers=AUTH).json() if t["id"] == tpl["id"])
    assert after == tpl


def test_template_null_legal_notice_still_clears(env):
    tpl = env.get("/api/templates", headers=AUTH).json()[0]
    r = env.patch(f"/api/templates/{tpl['id']}", json={"legal_notice_id": None}, headers=AUTH)
    assert r.status_code == 200 and r.json()["legal_notice_id"] is None
