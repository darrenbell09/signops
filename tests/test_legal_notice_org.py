"""A template may only reference a legal notice of its own organization (create, patch, and render)."""

import json

import httpx
import pytest

from tests.rules_fixtures import AUTH, seed_world, session
from tests.directory_fixtures import key_pem, make_key
from tests.test_gmail_push import FakeGmail

THEIR_TEXT = "OTHER-ORG-LEGAL-TEXT-7f3a"


@pytest.fixture()
def notices(env):
    """Our org's active notice, plus a notice belonging to a second organization."""
    from app import models

    w = seed_world(n_google=1, m365=0, csv=0, inactive=0)
    db = session()
    ours = db.query(models.LegalNotice).filter_by(organization_id=w["org_id"]).first().id
    other_org = models.Organization(name="Other Co")
    db.add(other_org)
    db.flush()
    theirs = models.LegalNotice(organization_id=other_org.id, title="Theirs", body_html=f"<p>{THEIR_TEXT}</p>")
    db.add(theirs)
    db.commit()
    out = {"ours": ours, "theirs": theirs.id, "missing": theirs.id + 1000, "tpl": w["tpl"]["sales"],
           "default": w["tpl"]["default"], "g0": w["ids"]["g0@acme.example"],
           "our_text": db.get(models.LegalNotice, ours).body_html}
    db.close()
    return out


def _refused(r):
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["code"] == "unknown_legal_notice"


@pytest.mark.parametrize("which", ["theirs", "missing"])
def test_create_rejects_cross_org_and_missing_notice(env, notices, which):
    before = len(env.get("/api/templates", headers=AUTH).json())
    _refused(env.post("/api/templates", json={"name": "X", "legal_notice_id": notices[which]}, headers=AUTH))
    assert len(env.get("/api/templates", headers=AUTH).json()) == before


@pytest.mark.parametrize("which", ["theirs", "missing"])
def test_patch_rejects_cross_org_and_missing_notice(env, notices, which):
    _refused(env.patch(f"/api/templates/{notices['tpl']}", json={"legal_notice_id": notices[which]}, headers=AUTH))
    tpl = next(t for t in env.get("/api/templates", headers=AUTH).json() if t["id"] == notices["tpl"])
    assert tpl["legal_notice_id"] != notices[which]


def test_same_org_notice_and_null_are_accepted(env, notices):
    r = env.post("/api/templates", json={"name": "Y", "legal_notice_id": notices["ours"]}, headers=AUTH)
    assert r.status_code == 200 and r.json()["legal_notice_id"] == notices["ours"]
    r = env.patch(f"/api/templates/{notices['tpl']}", json={"legal_notice_id": notices["ours"]}, headers=AUTH)
    assert r.status_code == 200 and r.json()["legal_notice_id"] == notices["ours"]
    r = env.patch(f"/api/templates/{notices['tpl']}", json={"legal_notice_id": None}, headers=AUTH)
    assert r.status_code == 200 and r.json()["legal_notice_id"] is None
    r = env.post("/api/templates", json={"name": "Z"}, headers=AUTH)  # omitted: the active notice is used
    assert r.status_code == 200 and r.json()["legal_notice_id"] == notices["ours"]


@pytest.mark.parametrize("bad", ["1", True, 1.0])
def test_legal_notice_id_must_be_a_real_integer(env, notices, bad):
    """StrictInt: a numeric string, a boolean or a float is a validation error, not a coerced id."""
    if bad == "1":
        bad = str(notices["ours"])
    elif bad == 1.0:
        bad = float(notices["ours"])
    r = env.post("/api/templates", json={"name": "S", "legal_notice_id": bad}, headers=AUTH)
    assert r.status_code == 422, r.text
    r = env.patch(f"/api/templates/{notices['tpl']}", json={"legal_notice_id": bad}, headers=AUTH)
    assert r.status_code == 422, r.text


def test_stored_cross_org_notice_is_never_rendered(env, notices, monkeypatch, tmp_path):
    """A template row that already points at another org's notice (stored before the API check,
    or written directly) must not render that notice in the signature API, the template preview,
    or the Gmail push body."""
    from app import models
    from app.config import get_settings
    from app.providers.deploy_gmail import GmailDeployProvider

    assert notices["our_text"] and THEIR_TEXT not in notices["our_text"]
    sig_url = f"/api/employees/{notices['g0']}/signature"
    preview_url = f"/api/templates/{notices['default']}/preview"
    # Control: our own notice renders before the row is tampered with.
    assert notices["our_text"] in env.get(sig_url, headers=AUTH).json()["html"]

    db = session()
    db.get(models.SignatureTemplate, notices["default"]).legal_notice_id = notices["theirs"]
    db.commit()
    db.close()

    sig = env.get(sig_url, headers=AUTH)
    assert sig.status_code == 200, sig.text
    assert THEIR_TEXT not in sig.json()["html"] and THEIR_TEXT not in sig.json()["plain_text"]
    pv = env.get(preview_url, headers=AUTH)
    assert pv.status_code == 200, pv.text
    assert THEIR_TEXT not in pv.json()["html"] and THEIR_TEXT not in pv.json()["plain_text"]

    key_file = tmp_path / "gmail-sa.json"  # a throwaway key generated for this test
    key_file.write_text(json.dumps({
        "type": "service_account", "client_email": "signops-push@customer.iam.gserviceaccount.com",
        "private_key_id": "kid-push", "private_key": key_pem(make_key()).decode(),
    }))
    key_file.chmod(0o600)
    monkeypatch.setenv("GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE", str(key_file))
    get_settings.cache_clear()
    fake = FakeGmail(["g0@acme.example"])
    monkeypatch.setattr(
        "app.gmail_push.get_gmail_provider",
        lambda: GmailDeployProvider(client=httpx.Client(transport=httpx.MockTransport(fake)), sleep=lambda s: None),
    )
    res = env.post("/api/gmail/preview", json={"target": "user", "employee_id": notices["g0"]}, headers=AUTH)
    assert res.status_code == 200, res.text
    assert THEIR_TEXT not in res.text
    run = res.json()["run"]
    out = env.post(f"/api/gmail/runs/{run['id']}/push", json={"confirm": 1}, headers=AUTH)
    assert out.status_code == 200, out.text
    assert [u for u, _ in fake.patches] == ["g0@acme.example"]
    assert THEIR_TEXT not in fake.patches[0][1]["signature"]
