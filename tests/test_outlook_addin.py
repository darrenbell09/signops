"""Slice 2d: Outlook add-in. No network: access tokens are signed with in-process RSA keys and
the tenant JWKS is served through httpx.MockTransport (same seam as the IT sign-in tests)."""

import hashlib
import json
import re
import struct
import time
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import httpx
import pytest

from tests.rules_fixtures import ADMIN, AUTH, session
from tests.test_it_signin import KEY, OTHER_KEY, jwk, make_jwt

TENANT = "11111111-2222-3333-4444-555555555555"
OTHER_TENANT = "99999999-2222-3333-4444-555555555555"
CLIENT = "0a0b0c0d-1111-2222-3333-444444444444"
ISS = f"https://login.microsoftonline.com/{TENANT}/v2.0"
JWKS = f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
OID = "6f1c2d3e-4a5b-4c6d-8e9f-0a1b2c3d4e5f"
ROOT = Path(__file__).resolve().parent.parent
SIG = "/api/addin/outlook/signature"


class FakeJwks:
    def __init__(self):
        self.fetches = 0
        self.keys = [jwk(KEY, "k1")]
        self.status = 200

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and str(request.url) == JWKS:
            self.fetches += 1
            if self.status != 200:
                return httpx.Response(self.status)
            return httpx.Response(200, json={"keys": self.keys})
        return httpx.Response(404)


@pytest.fixture()
def idp(monkeypatch):
    from app import outlook_addin, sso

    fake = FakeJwks()
    monkeypatch.setattr(sso, "http_client_factory", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle)))
    sso.jwks_cache.clear()
    outlook_addin.signature_cache.clear()
    yield fake
    sso.jwks_cache.clear()
    outlook_addin.signature_cache.clear()


def configure(monkeypatch, **extra):
    from app.config import get_settings

    values = {
        "PUBLIC_BASE_URL": "https://testserver",
        "OUTLOOK_ADDIN_ENABLED": "true",
        "OUTLOOK_ADDIN_CLIENT_ID": CLIENT,
        "OUTLOOK_ADDIN_TENANT_ID": TENANT,
    }
    values.update(extra)
    for name, value in values.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    get_settings.cache_clear()


@pytest.fixture()
def addin(env, monkeypatch, idp):
    configure(monkeypatch)
    yield env


def claims(**override):
    now = int(time.time())
    base = {"iss": ISS, "aud": CLIENT, "azp": CLIENT, "tid": TENANT, "ver": "2.0", "oid": OID,
            "scp": "access_as_user", "preferred_username": "Ada.Lovelace@contoso.example",
            "idp": ISS, "iat": now, "nbf": now, "exp": now + 3600, "sub": "s"}
    base.update(override)
    return {k: v for k, v in base.items() if v is not None}


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def add_employee(email="ada.lovelace@contoso.example", source="m365", ext=OID, active=True, **fields):
    from app import models, services

    db = session()
    try:
        org = services.get_or_bootstrap_org(db)
        emp = models.Employee(organization_id=org.id, email=email, first_name=fields.pop("first_name", "Ada"),
                              last_name="Lovelace", job_title=fields.pop("job_title", "Engineer"),
                              source=source, external_id=ext, active=active, **fields)
        db.add(emp)
        db.commit()
        return emp.id
    finally:
        db.close()


def set_employee(emp_id, **fields):
    from app import models

    db = session()
    try:
        emp = db.get(models.Employee, emp_id)
        for k, v in fields.items():
            setattr(emp, k, v)
        db.commit()
    finally:
        db.close()


# ---- off by default / misconfigured --------------------------------------------------------------

ICON_SIZES = (16, 32, 64, 80, 128)
# Public add-in URLs the manifest and Office runtime fetch. The manifest itself stays gated.
ADDIN_PUBLIC_ASSETS = [
    "/addin/outlook/commands.html",
    "/addin/outlook/launchevent.js",
    "/.well-known/microsoft-officeaddins-allowed.json",
    *(f"/addin/outlook/icon-{n}.png" for n in ICON_SIZES),
]
PUBLIC_ROUTES = [*ADDIN_PUBLIC_ASSETS, SIG]
# Logo A (static/logo.svg): deep forest, terracotta, white and light-sage signature lines.
LOGO_FOREST = (0x0B, 0x3D, 0x2E)
LOGO_TERRACOTTA = (0xC4, 0x5C, 0x26)
LOGO_WHITE = (0xFF, 0xFF, 0xFF)
LOGO_SAGE = (0xB8, 0xCF, 0xC6)
_HEAD_HEADERS = ("content-type", "content-length", "cache-control", "content-security-policy",
                 "x-content-type-options")


def test_everything_404s_when_off(env, idp):
    for path in PUBLIC_ROUTES:
        assert env.get(path).status_code == 404, path
    for path in ADDIN_PUBLIC_ASSETS:
        assert env.head(path).status_code == 404, path
    assert env.get("/addin/outlook/manifest.xml", headers=AUTH).status_code == 404
    assert env.options(SIG).status_code == 404
    assert env.get("/api/health").json()["outlook_addin"] == "off"
    assert idp.fetches == 0


@pytest.mark.parametrize("extra", [
    {"OUTLOOK_ADDIN_CLIENT_ID": "not-a-guid"},
    {"OUTLOOK_ADDIN_CLIENT_ID": None},
    {"OUTLOOK_ADDIN_TENANT_ID": "common"},
    {"OUTLOOK_ADDIN_TENANT_ID": "contoso.onmicrosoft.com"},
    {"PUBLIC_BASE_URL": "http://testserver"},
    {"PUBLIC_BASE_URL": "https://testserver/signops"},
])
def test_misconfigured_stays_off(env, monkeypatch, idp, extra):
    configure(monkeypatch, **extra)
    assert env.get("/api/health").json()["outlook_addin"] == "misconfigured"
    for path in PUBLIC_ROUTES:
        assert env.get(path).status_code == 404, path
    for path in ADDIN_PUBLIC_ASSETS:
        assert env.head(path).status_code == 404, path
    # Add-in off → 404; extras that also break SSO PUBLIC_BASE_URL may 503 at the console gate first.
    assert env.get("/addin/outlook/manifest.xml", headers=AUTH).status_code in {404, 503}


def test_health_on_shows_no_ids(addin):
    body = addin.get("/api/health")
    assert body.json()["outlook_addin"] == "on"
    assert CLIENT not in body.text and TENANT not in body.text


# ---- signature endpoint --------------------------------------------------------------------------


def test_happy_path_returns_own_signature(addin, idp):
    add_employee()
    res = addin.get(SIG, headers=bearer(make_jwt(claims())))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["email"] == "ada.lovelace@contoso.example"
    assert body["addresses"] == ["ada.lovelace@contoso.example"]
    assert "Ada" in body["html"] and "<script" not in body["html"].lower()
    assert res.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in res.headers
    assert res.headers["vary"] == "Authorization"
    assert res.headers["cache-control"] == "private, max-age=300"
    assert re.fullmatch(r'"[0-9a-f]{32}"', res.headers["etag"])
    assert res.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"


def test_compose_type_reply_uses_compact_when_enabled(addin):
    from app import models, outlook_addin, services

    add_employee()
    db = session()
    try:
        org = services.get_or_bootstrap_org(db)
        tpl = (
            db.query(models.SignatureTemplate)
            .filter(models.SignatureTemplate.organization_id == org.id)
            .first()
        )
        tpl.compact_reply_enabled = True
        tpl.compact_include_legal = False
        db.commit()
    finally:
        db.close()
    outlook_addin.signature_cache.clear()

    headers = bearer(make_jwt(claims()))
    full = addin.get(f"{SIG}?compose_type=new", headers=headers)
    reply = addin.get(f"{SIG}?compose_type=reply", headers=headers)
    forward = addin.get(f"{SIG}?compose_type=forward", headers=headers)
    invalid = addin.get(f"{SIG}?compose_type=nope", headers=headers)
    assert full.status_code == 200 and reply.status_code == 200, (full.text, reply.text)
    assert forward.status_code == 200 and invalid.status_code == 200
    assert "Ada" in full.json()["html"]
    assert reply.json()["html"] != full.json()["html"]
    assert forward.json()["html"] == reply.json()["html"]
    assert invalid.json()["html"] == full.json()["html"]  # unknown → new / full
    # Compact keeps the marker but omits the visible legal wall of text by default.
    assert "SIGNOPS-LEGAL" in reply.json()["html"]
    assert "Unauthorized use is prohibited" not in reply.json()["html"]
    assert "Unauthorized use is prohibited" in full.json()["html"]


def test_admin_token_is_not_needed_and_not_accepted(addin):
    add_employee()
    assert addin.get(SIG).json() == {"error": "missing_token"}
    res = addin.get(SIG, headers=AUTH)
    assert res.status_code == 401 and res.headers["www-authenticate"] == 'Bearer error="invalid_token"'
    assert ADMIN not in res.text


def test_upn_alias_is_listed_when_different(addin):
    add_employee(email="ada@contoso.example")
    body = addin.get(SIG, headers=bearer(make_jwt(claims()))).json()
    assert body["addresses"] == ["ada@contoso.example", "ada.lovelace@contoso.example"]


def test_falls_back_to_unique_upn_for_csv_rows(addin):
    add_employee(source="csv", ext="")
    res = addin.get(SIG, headers=bearer(make_jwt(claims(oid="00000000-0000-0000-0000-000000000001"))))
    assert res.status_code == 200 and res.json()["email"] == "ada.lovelace@contoso.example"


def test_ambiguous_upn_gets_nothing(addin):
    add_employee(source="csv", ext="")
    add_employee(email="ADA.LOVELACE@contoso.example", source="google", ext="g1")
    res = addin.get(SIG, headers=bearer(make_jwt(claims(oid="00000000-0000-0000-0000-000000000001"))))
    assert res.status_code == 404 and res.json() == {"error": "no_signature"}


def test_inactive_person_gets_nothing(addin):
    add_employee(active=False)
    # an active CSV row with the same UPN must not be picked up for a disabled synced person
    add_employee(source="csv", ext="")
    res = addin.get(SIG, headers=bearer(make_jwt(claims())))
    assert res.status_code == 404 and res.json() == {"error": "no_signature"}


def test_upn_never_claims_a_row_linked_to_another_entra_identity(addin, caplog):
    # Review BLOCKER (IDOR): Grace's synced row is bound to her object ID. A valid token for a
    # different object ID that carries her UPN (recreated account, reassigned address) must not
    # get her signature through the email fallback.
    grace_oid = "7a7a7a7a-1111-4222-8333-944444444444"
    add_employee(email="grace@contoso.example", ext=grace_oid, first_name="Grace")
    caplog.set_level("INFO", logger="signops.outlook_addin")
    tok = make_jwt(claims(oid="00000000-0000-0000-0000-000000000001", preferred_username="grace@contoso.example"))
    res = addin.get(SIG, headers=bearer(tok))
    assert res.status_code == 404 and res.json() == {"error": "no_signature"}
    assert "Grace" not in res.text and "grace@" not in res.text
    assert "linked_to_other_identity" in caplog.text
    assert grace_oid not in caplog.text and "grace@contoso.example" not in caplog.text
    # her own token still works
    own = make_jwt(claims(oid=grace_oid, preferred_username="grace@contoso.example"))
    assert addin.get(SIG, headers=bearer(own)).json()["email"] == "grace@contoso.example"


def test_upn_can_claim_an_m365_row_without_an_object_id(addin):
    add_employee(source="m365", ext="")
    res = addin.get(SIG, headers=bearer(make_jwt(claims(oid="00000000-0000-0000-0000-000000000001"))))
    assert res.status_code == 200 and res.json()["email"] == "ada.lovelace@contoso.example"


@pytest.mark.parametrize("source,ext", [("google", "103456789012345678901"), ("csv", "EMP-0042")])
def test_non_m365_rows_with_an_external_id_stay_claimable_by_email(addin, source, ext):
    """Devin #35 follow-up: only an m365 row with an object ID is bound to one Entra identity.
    A Google row (its external_id is a Google user ID) or a CSV row that still carries an ID has
    no Entra identity, so the token's UPN still claims it (the add-in signature lookup)."""
    add_employee(source=source, ext=ext)
    res = addin.get(SIG, headers=bearer(make_jwt(claims(oid="00000000-0000-0000-0000-000000000001"))))
    assert res.status_code == 200, res.text
    assert res.json()["email"] == "ada.lovelace@contoso.example"


def test_inactive_linked_row_sharing_an_email_with_an_active_csv_row(addin):
    """Documented in docs/phase2d-outlook-addin.md: the linked person's own token (matching object
    ID) gets nothing, while a token with a different object ID falls back to the email lookup,
    which only sees active rows, and gets the active CSV row."""
    add_employee(active=False)  # m365, linked to OID, disabled
    add_employee(source="csv", ext="", first_name="Csvada")
    own = addin.get(SIG, headers=bearer(make_jwt(claims())))
    assert own.status_code == 404 and own.json() == {"error": "no_signature"}
    other = addin.get(SIG, headers=bearer(make_jwt(claims(oid="00000000-0000-0000-0000-000000000001"))))
    assert other.status_code == 200 and "Csvada" in other.json()["html"]


def test_inactive_email_only_person_gets_nothing(addin):
    add_employee(source="csv", ext="", active=False)
    res = addin.get(SIG, headers=bearer(make_jwt(claims(oid="00000000-0000-0000-0000-000000000001"))))
    assert res.status_code == 404 and res.json() == {"error": "no_signature"}


def test_unknown_person_gets_nothing(addin):
    add_employee(email="someone.else@contoso.example", ext="6f1c2d3e-0000-4c6d-8e9f-0a1b2c3d4e5f")
    res = addin.get(SIG, headers=bearer(make_jwt(claims())))
    assert res.status_code == 404


def test_only_ever_the_callers_own_signature_without_authorization(addin):
    add_employee()
    add_employee(email="grace@contoso.example", ext="7f1c2d3e-4a5b-4c6d-8e9f-0a1b2c3d4e5f", first_name="Grace")
    # Legacy query names are ignored (not from_email).
    for q in ("?email=grace@contoso.example", "?id=2", "?oid=7f1c2d3e-4a5b-4c6d-8e9f-0a1b2c3d4e5f"):
        body = addin.get(SIG + q, headers=bearer(make_jwt(claims()))).json()
        assert body["email"] == "ada.lovelace@contoso.example" and "Grace" not in body["html"]
    # Spoofing a colleague via from_email must fail closed (403), never return their HTML.
    res = addin.get(SIG + "?from_email=grace@contoso.example", headers=bearer(make_jwt(claims())))
    assert res.status_code == 403 and res.json() == {"error": "shared_mailbox_forbidden"}
    assert "Grace" not in res.text


def test_from_email_own_mailbox_matches_today(addin):
    add_employee()
    tok = make_jwt(claims())
    own = addin.get(SIG, headers=bearer(tok)).json()
    for q in (
        "",
        "?from_email=ada.lovelace@contoso.example",
        "?from_email=Ada.Lovelace@Contoso.Example",
        "?from_email=ada.lovelace@contoso.example",  # preferred_username alias path covered below
    ):
        body = addin.get(SIG + q, headers=bearer(tok)).json()
        assert body["email"] == own["email"] and body["html"] == own["html"]


def test_from_email_preferred_username_alias_is_own(addin):
    add_employee(email="ada@contoso.example")
    tok = make_jwt(claims())  # preferred_username Ada.Lovelace@contoso.example
    body = addin.get(
        SIG + "?from_email=Ada.Lovelace@contoso.example", headers=bearer(tok)
    ).json()
    assert body["email"] == "ada@contoso.example"
    assert "ada.lovelace@contoso.example" in body["addresses"]


def _set_delegates(emp_id, delegates=(), *, shared=False):
    """Assign explicit delegates; optionally set the shared-mailbox badge."""
    from app import models, services

    db = session()
    try:
        org = services.get_or_bootstrap_org(db)
        emp = db.get(models.Employee, emp_id)
        emp.is_shared_mailbox = bool(shared)
        db.flush()
        services.replace_shared_mailbox_delegates(db, org, emp, list(delegates))
        db.commit()
    finally:
        db.close()


def _mark_shared(emp_id, delegates=()):
    _set_delegates(emp_id, delegates=delegates, shared=True)


def test_shared_mailbox_empty_title_phone_from_delegate_still_works(addin):
    caller = add_employee()
    shared = add_employee(
        email="board@contoso.example",
        ext="bbbbbbbb-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        job_title="",
    )
    set_employee(shared, first_name="", last_name="", phone="")
    _mark_shared(shared, delegates=[caller])
    res = addin.get(SIG + "?from_email=board@contoso.example", headers=bearer(make_jwt(claims())))
    assert res.status_code == 200, res.text
    assert res.json()["email"] == "board@contoso.example"


def test_authorized_shared_mailbox_via_delegate_mapping(addin):
    caller = add_employee()
    shared = add_employee(
        email="support@contoso.example",
        ext="aaaaaaaa-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Support",
        job_title="Help desk",
    )
    _mark_shared(shared, delegates=[caller])
    res = addin.get(SIG + "?from_email=support@contoso.example", headers=bearer(make_jwt(claims())))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["email"] == "support@contoso.example"
    assert body["addresses"] == ["support@contoso.example"]
    assert "Support" in body["html"] and "Ada" not in body["html"]


def test_user_mailbox_explicit_delegate_allows_ea_not_bob(addin):
    """Regular licensed user (executive) with an EA delegate: EA gets 200, unrelated caller 403."""
    ea = add_employee()  # ada = EA (token oid)
    ceo = add_employee(
        email="ceo@contoso.example",
        ext="cccccccc-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Casey",
        job_title="CEO",
    )
    bob = add_employee(
        email="bob@contoso.example",
        ext="dddddddd-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Bob",
    )
    _set_delegates(ceo, delegates=[ea], shared=False)
    ok = addin.get(SIG + "?from_email=ceo@contoso.example", headers=bearer(make_jwt(claims())))
    assert ok.status_code == 200, ok.text
    assert ok.json()["email"] == "ceo@contoso.example"
    assert "Casey" in ok.json()["html"]
    bob_tok = make_jwt(claims(oid="dddddddd-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
                               preferred_username="bob@contoso.example"))
    bad = addin.get(SIG + "?from_email=ceo@contoso.example", headers=bearer(bob_tok))
    assert bad.status_code == 403 and bad.json() == {"error": "shared_mailbox_forbidden"}
    assert "Casey" not in bad.text
    assert bob  # roster present; authorization is delegate-only


def test_executive_with_ea_can_also_be_board_shared_delegate(addin):
    """CEO has an EA, and CEO is also a delegate on board@ shared mailbox."""
    ea = add_employee()  # token user
    ceo = add_employee(
        email="ceo@contoso.example",
        ext="cccccccc-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Casey",
        job_title="CEO",
    )
    board = add_employee(
        email="board@contoso.example",
        ext="bbbbbbbb-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Board",
        job_title="Board mailbox",
    )
    _set_delegates(ceo, delegates=[ea], shared=False)
    _set_delegates(board, delegates=[ceo], shared=True)
    # EA may use CEO's signature.
    ea_ceo = addin.get(SIG + "?from_email=ceo@contoso.example", headers=bearer(make_jwt(claims())))
    assert ea_ceo.status_code == 200 and ea_ceo.json()["email"] == "ceo@contoso.example"
    # CEO may use board@ (shared) signature.
    ceo_tok = make_jwt(claims(oid="cccccccc-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
                              preferred_username="ceo@contoso.example"))
    ceo_board = addin.get(SIG + "?from_email=board@contoso.example", headers=bearer(ceo_tok))
    assert ceo_board.status_code == 200, ceo_board.text
    assert ceo_board.json()["email"] == "board@contoso.example"
    assert "Board" in ceo_board.json()["html"]
    # EA is not a board delegate → 403.
    ea_board = addin.get(SIG + "?from_email=board@contoso.example", headers=bearer(make_jwt(claims())))
    assert ea_board.status_code == 403 and ea_board.json() == {"error": "shared_mailbox_forbidden"}


def test_shared_mailbox_without_delegate_is_forbidden(addin):
    add_employee()
    shared = add_employee(
        email="support@contoso.example",
        ext="aaaaaaaa-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Support",
    )
    _mark_shared(shared, delegates=[])  # flagged shared, but no delegates
    res = addin.get(SIG + "?from_email=support@contoso.example", headers=bearer(make_jwt(claims())))
    assert res.status_code == 403 and res.json() == {"error": "shared_mailbox_forbidden"}
    assert "Support" not in res.text


def test_env_allowlist_authorizes_shared_mailbox_without_db_flag(addin, monkeypatch):
    add_employee()
    add_employee(
        email="support@contoso.example",
        ext="aaaaaaaa-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Support",
        job_title="Help desk",
    )
    configure(monkeypatch, OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES="support@contoso.example, info@contoso.example")
    res = addin.get(SIG + "?from_email=Support@Contoso.example", headers=bearer(make_jwt(claims())))
    assert res.status_code == 200, res.text
    assert res.json()["email"] == "support@contoso.example"
    assert "Support" in res.json()["html"]


def test_env_allowlist_does_not_open_personal_mailboxes(addin, monkeypatch):
    add_employee()
    add_employee(email="grace@contoso.example", ext="7f1c2d3e-4a5b-4c6d-8e9f-0a1b2c3d4e5f", first_name="Grace")
    # Listing a personal mailbox in the env is an IT misconfig; still only that listed address
    # is reachable — and Grace isn't listed, so spoofing her stays 403.
    configure(monkeypatch, OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES="support@contoso.example")
    res = addin.get(SIG + "?from_email=grace@contoso.example", headers=bearer(make_jwt(claims())))
    assert res.status_code == 403 and res.json() == {"error": "shared_mailbox_forbidden"}


def test_shared_mailbox_cross_org_isolation(addin):
    from app import models

    caller = add_employee()
    db = session()
    try:
        other = models.Organization(name="Other Co")
        db.add(other)
        db.flush()
        # Shared mailbox (and a delegate mapping) live in another org.
        shared = models.Employee(
            organization_id=other.id,
            email="support@other.example",
            first_name="Support",
            last_name="Desk",
            source="m365",
            external_id="bbbbbbbb-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
            active=True,
            is_shared_mailbox=True,
        )
        db.add(shared)
        db.flush()
        # Even with a forged delegate row pointing at our caller id, org filter must refuse.
        db.add(
            models.SharedMailboxDelegate(
                organization_id=other.id,
                shared_employee_id=shared.id,
                delegate_employee_id=caller,
            )
        )
        db.commit()
    finally:
        db.close()
    res = addin.get(SIG + "?from_email=support@other.example", headers=bearer(make_jwt(claims())))
    assert res.status_code == 403 and res.json() == {"error": "shared_mailbox_forbidden"}
    assert "Support" not in res.text
    # Our org's own lookup is unaffected.
    assert addin.get(SIG, headers=bearer(make_jwt(claims()))).json()["email"] == "ada.lovelace@contoso.example"


def test_invalid_from_email_is_400(addin):
    add_employee()
    res = addin.get(SIG + "?from_email=not-an-email", headers=bearer(make_jwt(claims())))
    assert res.status_code == 400 and res.json() == {"error": "invalid_from_email"}


def test_admin_shared_mailbox_delegates_api(addin):
    caller = add_employee()
    shared = add_employee(
        email="support@contoso.example",
        ext="aaaaaaaa-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Support",
    )
    # Delegates may be assigned without the shared-mailbox badge (user-mailbox / Send As case).
    put = addin.put(
        f"/api/employees/{shared}/shared-mailbox-delegates",
        headers=AUTH,
        json={"delegate_ids": [caller]},
    )
    assert put.status_code == 200, put.text
    assert [d["employee_id"] for d in put.json()["delegates"]] == [caller]
    assert put.json()["is_shared_mailbox"] is False
    # Badge can be toggled independently; delegates are preserved.
    patched = addin.patch(
        f"/api/employees/{shared}",
        headers=AUTH,
        json={"is_shared_mailbox": True},
    )
    assert patched.status_code == 200 and patched.json()["is_shared_mailbox"] is True
    got = addin.get(f"/api/employees/{shared}/shared-mailbox-delegates", headers=AUTH)
    assert got.status_code == 200 and got.json()["delegates"][0]["email"] == "ada.lovelace@contoso.example"
    addin.patch(f"/api/employees/{shared}", headers=AUTH, json={"is_shared_mailbox": False})
    after = addin.get(f"/api/employees/{shared}/shared-mailbox-delegates", headers=AUTH).json()
    assert [d["employee_id"] for d in after["delegates"]] == [caller]
    assert after["is_shared_mailbox"] is False
    # Explicit delegate still authorizes the add-in after the badge is cleared.
    res = addin.get(SIG + "?from_email=support@contoso.example", headers=bearer(make_jwt(claims())))
    assert res.status_code == 200 and res.json()["email"] == "support@contoso.example"
    # Clearing delegates (empty PUT) fails closed again.
    cleared = addin.put(
        f"/api/employees/{shared}/shared-mailbox-delegates",
        headers=AUTH,
        json={"delegate_ids": []},
    )
    assert cleared.status_code == 200 and cleared.json()["delegates"] == []
    denied = addin.get(SIG + "?from_email=support@contoso.example", headers=bearer(make_jwt(claims())))
    assert denied.status_code == 403


def test_delegate_invariants_reject_self_shared_and_inactive(addin):
    caller = add_employee()
    shared = add_employee(
        email="support@contoso.example",
        ext="aaaaaaaa-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Support",
    )
    other_shared = add_employee(
        email="info@contoso.example",
        ext="eeeeeeee-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Info",
    )
    inactive = add_employee(
        email="gone@contoso.example",
        ext="ffffffff-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
        first_name="Gone",
        active=False,
    )
    addin.patch(f"/api/employees/{shared}", headers=AUTH, json={"is_shared_mailbox": True})
    addin.patch(f"/api/employees/{other_shared}", headers=AUTH, json={"is_shared_mailbox": True})
    self_put = addin.put(
        f"/api/employees/{shared}/shared-mailbox-delegates",
        headers=AUTH,
        json={"delegate_ids": [shared]},
    )
    assert self_put.status_code == 400 and "own delegate" in self_put.json()["detail"].lower()
    shared_as_delegate = addin.put(
        f"/api/employees/{caller}/shared-mailbox-delegates",
        headers=AUTH,
        json={"delegate_ids": [shared]},
    )
    assert shared_as_delegate.status_code == 400
    assert "shared mailbox cannot be assigned as a delegate" in shared_as_delegate.json()["detail"].lower()
    inactive_put = addin.put(
        f"/api/employees/{shared}/shared-mailbox-delegates",
        headers=AUTH,
        json={"delegate_ids": [inactive]},
    )
    assert inactive_put.status_code == 400 and "inactive" in inactive_put.json()["detail"].lower()


@pytest.mark.parametrize("override,reason", [
    ({"tid": OTHER_TENANT}, "wrong_tenant"),
    ({"iss": f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0"}, "wrong_issuer"),
    ({"iss": f"https://sts.windows.net/{TENANT}/"}, "wrong_issuer"),
    ({"ver": "1.0"}, "wrong_token_version"),
    ({"ver": None}, "wrong_token_version"),
    ({"aud": f"api://{CLIENT}"}, "wrong_audience"),
    ({"aud": "00000003-0000-0000-c000-000000000000"}, "wrong_audience"),
    ({"aud": [CLIENT]}, "wrong_audience"),
    ({"azp": "deadbeef-1111-2222-3333-444444444444"}, "wrong_client"),
    ({"azp": None}, "wrong_client"),
    ({"scp": "User.Read"}, "missing_scope"),
    ({"scp": "access_as_user_x"}, "missing_scope"),
    ({"scp": None, "roles": ["access_as_user"]}, "missing_scope"),
    ({"idtyp": "app"}, "app_token"),
    ({"idp": "https://sts.windows.net/99999999-2222-3333-4444-555555555555/"}, "guest_account"),
    ({"idp": "live.com"}, "guest_account"),
    ({"acct": 1}, "guest_account"),
    ({"acct": "1"}, "guest_account"),
    ({"exp": int(time.time()) - 600}, "token_expired"),
    ({"exp": None}, "malformed_token"),
    ({"exp": True}, "malformed_token"),
    ({"iat": int(time.time()) + 600}, "token_not_yet_valid"),
    ({"nbf": int(time.time()) + 600}, "token_not_yet_valid"),
    ({"oid": None}, "missing_identity"),
    ({"oid": "not-a-guid"}, "missing_identity"),
])
def test_token_claims_refused(addin, override, reason):
    add_employee()
    res = addin.get(SIG, headers=bearer(make_jwt(claims(**override))))
    assert res.status_code == 401, res.text
    assert res.json() == {"error": reason}
    assert res.headers["access-control-allow-origin"] == "*"
    assert res.headers["cache-control"] == "no-store"


def test_member_idp_forms_accepted(addin):
    add_employee()
    for idp_value in (None, ISS, f"https://sts.windows.net/{TENANT}/"):
        assert addin.get(SIG, headers=bearer(make_jwt(claims(idp=idp_value)))).status_code == 200
    assert addin.get(SIG, headers=bearer(make_jwt(claims(acct=0)))).status_code == 200


def test_small_clock_skew_accepted(addin):
    add_employee()
    now = int(time.time())
    tok = make_jwt(claims(exp=now - 60, iat=now + 60, nbf=now + 60))
    assert addin.get(SIG, headers=bearer(tok)).status_code == 200


@pytest.mark.parametrize("make,reason", [
    (lambda: make_jwt(claims(), alg="HS256"), "bad_algorithm"),
    (lambda: make_jwt(claims(), alg="none"), "bad_algorithm"),
    (lambda: make_jwt(claims(), header_extra={"crit": ["exp"]}), "bad_algorithm"),
    (lambda: make_jwt(claims(), header_extra={"nonce": "graph-style"}), "wrong_audience"),
    (lambda: make_jwt(claims(), kid=None), "unknown_signing_key"),
    (lambda: make_jwt(claims(), kid="k-unknown"), "unknown_signing_key"),
    (lambda: make_jwt(claims(), key=OTHER_KEY), "bad_signature"),
    (lambda: "a.b", "malformed_token"),
    (lambda: "x" * 20000 + ".a.b", "malformed_token"),
    (lambda: "!!!.###.$$$", "malformed_token"),
])
def test_token_shape_refused(addin, make, reason):
    add_employee()
    res = addin.get(SIG, headers=bearer(make()))
    assert res.status_code == 401
    assert res.json() == {"error": reason}


def test_tampered_payload_refused(addin):
    add_employee()
    good = make_jwt(claims())
    h, _, s = good.split(".")
    import base64
    forged = base64.urlsafe_b64encode(json.dumps(claims(oid="7f1c2d3e-4a5b-4c6d-8e9f-0a1b2c3d4e5f")).encode())
    res = addin.get(SIG, headers=bearer(f"{h}.{forged.rstrip(b'=').decode()}.{s}"))
    assert res.status_code == 401 and res.json() == {"error": "bad_signature"}


def test_non_bearer_schemes_refused(addin):
    add_employee()
    tok = make_jwt(claims())
    for value in (f"Basic {tok}", tok, "Bearer ", "Bearer"):
        res = addin.get(SIG, headers={"Authorization": value})
        assert res.status_code == 401 and res.json() == {"error": "missing_token"}


def test_jwks_outage_is_503_and_reason_only(addin, idp):
    add_employee()
    idp.status = 500
    res = addin.get(SIG, headers=bearer(make_jwt(claims())))
    assert res.status_code == 503 and res.json() == {"error": "jwks_unavailable"}


def test_refusals_log_reason_not_token(addin, caplog):
    add_employee()
    tok = make_jwt(claims(tid=OTHER_TENANT))
    with caplog.at_level("INFO"):
        addin.get(SIG, headers=bearer(tok))
    text = caplog.text
    assert "wrong_tenant" in text
    assert tok not in text and tok.split(".")[1] not in text and OID not in text


def test_uses_only_configured_tenant_jwks(addin, idp):
    add_employee()
    addin.get(SIG, headers=bearer(make_jwt(claims())))
    addin.get(SIG, headers=bearer(make_jwt(claims())))
    assert idp.fetches == 1  # cached by the shared JWKS cache


# ---- cache and conditional requests --------------------------------------------------------------


def test_etag_304(addin):
    add_employee()
    tok = make_jwt(claims())
    first = addin.get(SIG, headers=bearer(tok))
    etag = first.headers["etag"]
    again = addin.get(SIG, headers={**bearer(tok), "If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == etag
    assert addin.get(SIG, headers={**bearer(tok), "If-None-Match": '"nope"'}).status_code == 200


def test_cache_serves_until_ttl_then_rerenders(addin, monkeypatch):
    emp = add_employee()
    tok = make_jwt(claims())
    first = addin.get(SIG, headers=bearer(tok)).json()
    set_employee(emp, job_title="Chief Analytical Engine Officer")
    assert addin.get(SIG, headers=bearer(tok)).json()["html"] == first["html"]  # within TTL
    from app import outlook_addin

    outlook_addin.signature_cache.clear()
    assert "Chief Analytical Engine Officer" in addin.get(SIG, headers=bearer(tok)).json()["html"]


def test_cache_zero_disables_cache(addin, monkeypatch):
    configure(monkeypatch, OUTLOOK_ADDIN_CACHE_SECONDS="0")
    emp = add_employee()
    tok = make_jwt(claims())
    res = addin.get(SIG, headers=bearer(tok))
    assert res.headers["cache-control"] == "no-store"
    set_employee(emp, job_title="Chief Analytical Engine Officer")
    assert "Chief Analytical Engine Officer" in addin.get(SIG, headers=bearer(tok)).json()["html"]


def test_cache_never_serves_a_leaver(addin):
    emp = add_employee()
    tok = make_jwt(claims())
    assert addin.get(SIG, headers=bearer(tok)).status_code == 200
    set_employee(emp, active=False)
    assert addin.get(SIG, headers=bearer(tok)).status_code == 404


def test_cache_hit_is_dropped_when_the_email_changes(addin):
    emp = add_employee()
    tok = make_jwt(claims())
    assert addin.get(SIG, headers=bearer(tok)).json()["email"] == "ada.lovelace@contoso.example"
    set_employee(emp, email="ada.byron@contoso.example")
    body = addin.get(SIG, headers=bearer(tok)).json()
    assert body["email"] == "ada.byron@contoso.example"
    assert body["addresses"] == ["ada.byron@contoso.example", "ada.lovelace@contoso.example"]
    assert "ada.byron@contoso.example" in body["html"]


def test_cache_ttl_is_clamped(monkeypatch, env):
    from app import outlook_addin

    configure(monkeypatch, OUTLOOK_ADDIN_CACHE_SECONDS="999999")
    assert outlook_addin.cache_seconds() == 3600
    configure(monkeypatch, OUTLOOK_ADDIN_CACHE_SECONDS="-5")
    assert outlook_addin.cache_seconds() == 0


def test_cache_is_bounded():
    from app import outlook_addin

    cache = outlook_addin._SignatureCache()
    item = outlook_addin.CachedSignature(
        expires=time.monotonic() + 60, html="x", etag='"e"', email="a@b.c", variant="full"
    )
    for i in range(outlook_addin.CACHE_MAX_ENTRIES + 50):
        cache.put((i, "full"), item)
    assert len(cache) == outlook_addin.CACHE_MAX_ENTRIES
    assert cache.get((0, "full")) is None
    assert cache.get((outlook_addin.CACHE_MAX_ENTRIES + 49, "full")) is item


def test_render_failure_is_404_not_unsafe_html(addin, monkeypatch):
    add_employee()
    from app import outlook_addin

    monkeypatch.setattr(outlook_addin, "render_for", lambda db, org, emp, **kwargs: None)
    res = addin.get(SIG, headers=bearer(make_jwt(claims())))
    assert res.status_code == 404 and res.json() == {"error": "render_failed"}


def test_sanitizer_hard_limit_keyword():
    from app.signature_html import GMAIL_SIGNATURE_MAX_CHARS, sanitize_signature

    html = "<p>" + ("a" * 15000) + "</p>"
    assert not sanitize_signature(html).ok  # Gmail default unchanged
    assert not sanitize_signature(html, 30000).ok  # max_chars alone can't raise the Gmail cap
    assert sanitize_signature(html, 30000, hard_limit=30000).ok
    assert not sanitize_signature("<p>" + "a" * 31000 + "</p>", 30000, hard_limit=30000).ok
    assert GMAIL_SIGNATURE_MAX_CHARS == 10000


# ---- CORS, CSP and the auth gate -----------------------------------------------------------------


def test_preflight(addin):
    res = addin.options(SIG, headers={"Origin": "https://outlook.office.com",
                                      "Access-Control-Request-Method": "GET",
                                      "Access-Control-Request-Headers": "authorization"})
    assert res.status_code == 204
    assert res.headers["access-control-allow-origin"] == "*"
    assert res.headers["access-control-allow-headers"] == "Authorization"
    assert res.headers["access-control-allow-methods"] == "GET, OPTIONS"
    assert res.headers["access-control-max-age"] == "600"
    assert "access-control-allow-credentials" not in res.headers


def test_commands_page_and_csp(addin):
    from app.security_headers import ADDIN_HTML_CSP, CSP

    res = addin.get("/addin/outlook/commands.html")
    assert res.status_code == 200
    assert '<script src="https://appsforoffice.microsoft.com/lib/1/hosted/office.js"></script>' in res.text
    assert '<script src="launchevent.js"></script>' in res.text
    assert re.search(r"<script>[^<]", res.text) is None  # no inline script
    csp = res.headers["content-security-policy"]
    assert csp == ADDIN_HTML_CSP
    # Outlook Android WebView loads Office platform scripts from these CDNs and uses inline
    # bridge scripts; without them Office.onReady() never resolves.
    assert "https://appsforoffice.microsoft.com" in csp
    assert "https://ajax.aspnetcdn.com" in csp
    assert "https://res.cdn.office.net" in csp
    assert "'unsafe-inline'" in csp
    assert "script-src 'self' 'unsafe-inline'" in csp
    assert "connect-src 'self' https://login.microsoftonline.com" in csp
    assert "frame-ancestors https://outlook.office.com" in csp
    assert "unsafe-eval" not in csp
    # Outlook hosts commands.html in a frame/WebView; DENY would block it.
    assert "x-frame-options" not in {k.lower() for k in res.headers.keys()}
    # Admin console stays on the strict policy (no Office CDN / no script unsafe-inline).
    assert addin.get("/").headers["content-security-policy"] == CSP
    assert addin.get("/directory").headers["content-security-policy"] == CSP
    assert "'unsafe-inline'" not in dict(
        (p.split(" ", 1) + [""])[:2] for p in CSP.split("; ")
    ).get("script-src", "")


def test_global_csp_unchanged(addin):
    from app.security_headers import CSP

    assert addin.get("/").headers["content-security-policy"] == CSP
    assert addin.get("/").headers["x-frame-options"] == "DENY"
    assert addin.get("/directory").headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in CSP
    assert "ajax.aspnetcdn.com" not in CSP
    assert "res.cdn.office.net" not in CSP


def test_script_injects_config_safely(addin, monkeypatch):
    res = addin.get("/addin/outlook/launchevent.js")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/javascript")
    first = res.text.split("\n", 1)[0]
    assert first == ('var SIGNOPS_ADDIN_CONFIG = {"apiBase":"https://testserver","clientId":"%s","tenantId":"%s"};'
                     % (CLIENT, TENANT))
    assert "onNewMessageComposeHandler" in res.text
    assert "onMessageFromChangedHandler" in res.text
    assert res.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    from app import outlook_addin

    cfg = outlook_addin.AddinConfig(client_id=CLIENT, tenant_id=TENANT, origin="https://x</script><b>&")
    out = outlook_addin.script_config(cfg)
    assert "<" not in out and ">" not in out and "&" not in out
    assert json.loads(out.split("=", 1)[1].strip().rstrip(";"))["apiBase"] == "https://x</script><b>&"


def test_well_known_allow_list(addin):
    res = addin.get("/.well-known/microsoft-officeaddins-allowed.json")
    assert res.json() == {"allowed": ["https://testserver/addin/outlook/launchevent.js"]}


def _png_opaque_colors(data: bytes) -> tuple[int, int, set[tuple[int, int, int]], list[int], set[int], set[int]]:
    """Decode a non-interlaced 8-bit RGB or RGBA PNG.

    Returns width, height, opaque colors, rows that hold a signature line, terracotta x
    positions and white x positions.
    """
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    pos = 8
    width = height = color_type = None
    idat = bytearray()
    saw_iend = False
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        crc = int.from_bytes(data[pos + 8 + length:pos + 12 + length], "big")
        assert crc == (zlib.crc32(kind + chunk) & 0xFFFFFFFF)
        if kind == b"IHDR":
            width, height, depth, color_type, comp, filt, inter = struct.unpack(">IIBBBBB", chunk)
            assert (depth, comp, filt, inter) == (8, 0, 0, 0)
            assert color_type in (2, 6)
        elif kind == b"IDAT":
            idat.extend(chunk)
        elif kind == b"IEND":
            saw_iend = True
            assert length == 0
            break
        pos += 12 + length
    assert saw_iend and width is not None and height is not None and color_type is not None
    raw = zlib.decompress(bytes(idat))
    channels = 4 if color_type == 6 else 3
    stride = 1 + width * channels
    assert len(raw) == stride * height
    colors: set[tuple[int, int, int]] = set()
    line_rows: list[int] = []
    terra_x: set[int] = set()
    white_x: set[int] = set()
    for y in range(height):
        row = raw[y * stride:(y + 1) * stride]
        assert row[0] == 0  # filter None, the bytes the icon generator writes
        line = False
        for x in range(width):
            i = 1 + x * channels
            if channels == 4 and row[i + 3] != 255:
                continue
            pixel = (row[i], row[i + 1], row[i + 2])
            colors.add(pixel)
            if pixel in (LOGO_WHITE, LOGO_SAGE):
                line = True
            if pixel == LOGO_TERRACOTTA:
                terra_x.add(x)
            elif pixel == LOGO_WHITE:
                white_x.add(x)
        if line:
            line_rows.append(y)
    return width, height, colors, line_rows, terra_x, white_x


def _line_bands(rows: list[int]) -> int:
    bands = 0
    prev = None
    for y in rows:
        if prev is None or y > prev + 1:
            bands += 1
        prev = y
    return bands


def test_icons_are_png(addin):
    for n in ICON_SIZES:
        res = addin.get(f"/addin/outlook/icon-{n}.png")
        assert res.status_code == 200 and res.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert int.from_bytes(res.content[16:20], "big") == n
        assert int.from_bytes(res.content[20:24], "big") == n
    assert addin.get("/addin/outlook/icon-48.png").status_code in (401, 404)


def test_head_root_returns_200(env):
    # Authenticated GET serves the console; HEAD stays an empty 200 for the Outlook support probe.
    got = env.get("/")
    head = env.head("/")
    assert got.status_code == 200
    assert head.status_code == 200
    assert head.content == b""
    assert int(got.headers.get("content-length", len(got.content))) == len(got.content) > 0


def test_public_addin_assets_answer_head(addin):
    for path in ADDIN_PUBLIC_ASSETS:
        got = addin.get(path)
        head = addin.head(path)
        assert got.status_code == 200, path
        assert head.status_code == 200, path
        assert head.content == b"", path
        assert len(got.content) > 0, path
        for name in _HEAD_HEADERS:
            assert head.headers[name] == got.headers[name], (path, name)
        assert int(head.headers["content-length"]) == len(got.content)


def test_manifest_head_does_not_bypass_the_admin_gate(addin):
    res = addin.head("/addin/outlook/manifest.xml")
    assert res.status_code in (401, 405)
    assert b"OfficeApp" not in res.content


def test_addin_icons_are_logo_a(addin):
    for n in ICON_SIZES:
        res = addin.get(f"/addin/outlook/icon-{n}.png")
        width, height, colors, line_rows, terra_x, white_x = _png_opaque_colors(res.content)
        assert (width, height) == (n, n)
        assert LOGO_FOREST in colors and LOGO_TERRACOTTA in colors
        assert LOGO_WHITE in colors and LOGO_SAGE in colors
        assert _line_bands(line_rows) == 3  # white, light sage, white
        assert terra_x and white_x and max(terra_x) < min(white_x)  # terracotta rail sits left of the lines
        assert (0x1F, 0x4E, 0x79) not in colors  # the old plain navy square


def test_manifest_needs_admin(client, monkeypatch, idp):
    configure(monkeypatch)
    # Unauthenticated console client (no SSO session) cannot download the manifest.
    assert client.get("/addin/outlook/manifest.xml").status_code in {401, 503}
    # Add-in employee bearer tokens are not a console admin session.
    assert client.get("/addin/outlook/manifest.xml", headers=bearer(make_jwt(claims()))).status_code in {401, 503}


def test_manifest_content(addin):
    res = addin.get("/addin/outlook/manifest.xml", headers=AUTH)
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/xml")
    assert "attachment" in res.headers["content-disposition"]
    root = ET.fromstring(res.content)
    ns = {"o": "http://schemas.microsoft.com/office/appforoffice/1.1",
          "v": "http://schemas.microsoft.com/office/mailappversionoverrides/1.1",
          "bt": "http://schemas.microsoft.com/office/officeappbasictypes/1.0"}
    assert root.find("o:Permissions", ns).text == "ReadWriteItem"
    assert root.find("o:Version", ns).text == "1.0.3.0"
    # Mailbox 1.5 on purpose: Outlook on iOS/Android only supports up to 1.5 for event-based add-ins
    # (setSignatureAsync is an exception there), so a higher DefaultMinVersion would drop mobile.
    # OnMessageFromChanged / OnMessageRecipientsChanged are listed anyway; clients that lack them
    # simply never fire those events.
    (sets,) = root.iter("{%s}Sets" % ns["bt"])
    assert sets.get("DefaultMinVersion") == "1.5"
    assert [s.get("Name") for s in sets] == ["Mailbox"]
    from app import outlook_addin

    cfg = outlook_addin.config()
    assert root.find("o:Id", ns).text == outlook_addin.manifest_id(cfg)
    events = [e.attrib for e in root.iter("{%s}LaunchEvent" % ns["v"])]
    expected_event = [
        {"Type": "OnNewMessageCompose", "FunctionName": "onNewMessageComposeHandler"},
        {"Type": "OnMessageFromChanged", "FunctionName": "onMessageFromChangedHandler"},
        {"Type": "OnMessageRecipientsChanged", "FunctionName": "onMessageRecipientsChangedHandler"},
    ]
    assert events == expected_event * 2  # desktop + mobile
    assert "<SupportsSharedFolders>true</SupportsSharedFolders>" in res.text
    # mailappversionoverrides schema: SupportsSharedFolders must precede FunctionFile in DesktopFormFactor
    # (office-addin-manifest validate fails if FunctionFile comes first).
    desktop = next(h for h in root.iter("{%s}DesktopFormFactor" % ns["v"]))
    desktop_kids = [c.tag.rsplit("}", 1)[-1] for c in list(desktop)]
    assert "SupportsSharedFolders" in desktop_kids and "FunctionFile" in desktop_kids
    assert desktop_kids.index("SupportsSharedFolders") < desktop_kids.index("FunctionFile")
    urls = {u.get("id"): u.get("DefaultValue") for u in root.iter("{%s}Url" % ns["bt"])}
    assert urls == {"SignOps.Runtime.Url": "https://testserver/addin/outlook/commands.html",
                    "SignOps.Script.Url": "https://testserver/addin/outlook/launchevent.js"}
    text = res.text
    assert "ReadWriteMailbox" not in text and "ExtensionPoint xsi:type=\"MessageComposeCommandSurface\"" not in text
    assert CLIENT not in text and TENANT not in text  # IDs live in the served script, not the manifest
    assert all(u.startswith("https://testserver/") for u in re.findall(r'DefaultValue="(https://[^"]+)"', text))


def test_manifest_id_is_stable_and_install_specific(monkeypatch, env):
    from app import outlook_addin

    a = outlook_addin.AddinConfig(CLIENT, TENANT, "https://a.example")
    assert outlook_addin.manifest_id(a) == outlook_addin.manifest_id(outlook_addin.AddinConfig(CLIENT, TENANT, "https://a.example"))
    assert outlook_addin.manifest_id(a) != outlook_addin.manifest_id(outlook_addin.AddinConfig(CLIENT, TENANT, "https://b.example"))


def test_manifest_escapes_provider_name(addin, monkeypatch):
    from app import outlook_addin

    xml = outlook_addin.manifest_xml(outlook_addin.config(), 'Acme <"&">')
    assert "<ProviderName>Acme &lt;\"&amp;\"&gt;</ProviderName>" in xml
    ET.fromstring(xml.encode())


def test_manifest_provider_name_is_cut_before_escaping(addin):
    from app import outlook_addin

    xml = outlook_addin.manifest_xml(outlook_addin.config(), "A" * 124 + "&B")
    root = ET.fromstring(xml.encode())
    names = [e.text for e in root.iter() if e.tag.endswith("ProviderName")]
    assert names == ["A" * 124 + "&"]


def test_other_console_routes_still_gated(client, monkeypatch, idp):
    configure(monkeypatch)
    # Without a console session, management APIs stay closed (add-in bearer is not enough).
    assert client.get("/api/employees").status_code in {401, 503}
    assert client.get("/addin/outlook/../../api/employees").status_code in (401, 404, 503)
    assert client.get("/api/employees", headers=bearer(make_jwt(claims()))).status_code in {401, 503}


# ---- committed bundle ----------------------------------------------------------------------------


def test_bundle_matches_source_and_lockfile():
    bundle = (ROOT / "addin/outlook/launchevent.bundle.js").read_text(encoding="utf-8")
    src = (ROOT / "addin/outlook/src/launchevent.js").read_bytes()
    header = bundle.split("\n", 1)[0]
    m = re.search(r"sha256=([0-9a-f]{64}); @azure/msal-browser (\S+) \(MIT\)", header)
    assert m, header
    assert m.group(1) == hashlib.sha256(src).hexdigest(), "rebuild with addin/outlook/build.sh"
    lock = json.loads((ROOT / "addin/outlook/package-lock.json").read_text())
    assert lock["packages"]["node_modules/@azure/msal-browser"]["version"] == m.group(2)
    pkg = json.loads((ROOT / "addin/outlook/package.json").read_text())
    assert pkg["dependencies"]["@azure/msal-browser"] == m.group(2)  # exact pin, no ranges
    assert "eval(" not in src.decode()
    assert "localStorage" not in src.decode()


def test_web_runtime_calls_office_onready_before_associate():
    # Outlook on the web / new Outlook / mobile load launchevent.js from commands.html. office.js
    # only sets up nested app auth (window.__initializeNestedAppAuth) after Office.onReady() or
    # Office.initialize; without it MSAL has no NAA bridge (found in the 2026-10-22 live test).
    # Classic Windows needs top-level associate; mobile also needs associate inside onReady and
    # the handlers on globalThis. createNestablePublicClientApplication must wait for onReady.
    src = (ROOT / "addin/outlook/src/launchevent.js").read_text(encoding="utf-8")
    assert "globalThis.onNewMessageComposeHandler" in src
    assert "globalThis.onMessageFromChangedHandler" in src
    assert "window.onNewMessageComposeHandler" in src
    assert "window.onMessageFromChangedHandler" in src
    assert "Office.actions.associate(\"onNewMessageComposeHandler\"" in src
    assert "Office.actions.associate(\"onMessageFromChangedHandler\"" in src
    assert "Office.onReady(" in src
    assert "ensureOfficeReady()" in src
    assert "ONREADY_TIMEOUT_MS" in src
    # associate runs both at top level and inside the onReady callback.
    assert "associateComposeHandler();" in src
    assert src.count("associateComposeHandler()") >= 3  # define call sites: onReady + top-level kickoff
    get_pca = src[src.index("function getPca"):src.index("// Drop the cached client")]
    assert "ensureOfficeReady()" in get_pca
    assert get_pca.index("ensureOfficeReady()") < get_pca.index("createNestablePublicClientApplication")
    # Boot sequence at end of file (outside any function).
    boot = src[src.rindex("exposeComposeHandler();"):]
    assert "associateComposeHandler();" in boot
    assert "ensureOfficeReady();" in boot
    assert "function " not in boot
    bundle = (ROOT / "addin/outlook/launchevent.bundle.js").read_text(encoding="utf-8")
    assert ".onReady(" in bundle
    assert "onNewMessageComposeHandler" in bundle
    assert "onMessageFromChangedHandler" in bundle


def test_from_check_fails_closed():
    src = (ROOT / "addin/outlook/src/launchevent.js").read_text(encoding="utf-8")
    body = src[src.index("function fromAddress(item)"):src.index("function setSignature(")]
    assert "userProfile" not in src  # never the mailbox owner's address in place of From
    assert body.count('resolve("")') == 3
    assert "from_email=" in src
    assert "onMessageFromChangedHandler" in src


def test_third_party_notices_match_the_lockfile():
    notices = (ROOT / "addin/outlook/THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    lock = json.loads((ROOT / "addin/outlook/package-lock.json").read_text())
    for name in ("@azure/msal-browser", "@azure/msal-common"):
        version = lock["packages"][f"node_modules/{name}"]["version"]
        assert f"## {name} {version}" in notices
    assert notices.count("Permission is hereby granted, free of charge") == 2


def test_bundle_ci_workflow_is_locked_down():
    wf = (ROOT / ".github/workflows/addin-bundle.yml").read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in wf
    assert "secrets." not in wf and "pull_request_target" not in wf
    uses = re.findall(r"uses: (\S+)", wf)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses)
    assert "git diff --exit-code" in wf and "bash addin/outlook/build.sh" in wf
    assert wf.index("bash addin/outlook/build.sh") < wf.index("node --test test/bundle-naa.test.js")
