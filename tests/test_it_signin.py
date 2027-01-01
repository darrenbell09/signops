"""Slice 2e: IT sign-in (OIDC) for the admin console. No network: a local IdP stub signs ID
tokens with in-process RSA keys and serves JWKS and token responses via httpx.MockTransport."""

import base64
import hashlib
import json
import os
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

from tests.rules_fixtures import AUTH
from tests.session_fixtures import ADMIN_EMAIL as FIXTURE_ADMIN

TENANT = "11111111-2222-3333-4444-555555555555"
ENTRA_CLIENT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
GOOGLE_CLIENT = "1234567890-abc.apps.googleusercontent.com"
ENTRA_ISS = f"https://login.microsoftonline.com/{TENANT}/v2.0"
ENTRA_TOKEN = f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
ENTRA_JWKS = f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS = "https://www.googleapis.com/oauth2/v3/certs"
ADMIN_EMAIL = "it.admin@contoso.example"
G_ADMIN = "it.admin@example.org"
SESSION = "__Host-signops_session"
LOGIN = "__Host-signops_login"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwk(key, kid):
    nums = key.public_key().public_numbers()
    return {"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256",
            "n": b64(nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")),
            "e": b64(nums.e.to_bytes(3, "big"))}


def make_jwt(claims, key=KEY, kid="k1", alg="RS256", header_extra=None):
    header = {"alg": alg, "typ": "JWT", **({"kid": kid} if kid else {}), **(header_extra or {})}
    signing = b64(json.dumps(header).encode()) + "." + b64(json.dumps(claims).encode())
    if alg == "RS256":
        sig = b64(key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256()))
    elif alg == "HS256":
        import hmac as _h
        sig = b64(_h.new(b"secret", signing.encode(), hashlib.sha256).digest())
    else:
        sig = ""
    return signing + "." + sig


class FakeIdP:
    """Token + JWKS endpoints for both providers. Records every request it sees."""

    def __init__(self):
        self.requests = []
        self.jwks_fetches = 0
        self.nonce = ""
        self.challenge = ""
        self.claims_override = {}
        self.drop_claims = ()
        self.token_override = None  # callable(claims) -> raw id_token
        self.token_status = 200
        self.token_error = None
        self.keys = [jwk(KEY, "k1")]

    def claims(self, provider):
        now = int(time.time())
        if provider == "entra":
            base = {"iss": ENTRA_ISS, "aud": ENTRA_CLIENT, "tid": TENANT, "ver": "2.0", "oid": "oid-admin",
                    "preferred_username": "IT.Admin@contoso.example", "name": "IT Admin"}
        else:
            base = {"iss": "https://accounts.google.com", "aud": GOOGLE_CLIENT, "sub": "g-admin",
                    "email": G_ADMIN, "email_verified": True, "hd": "example.org", "name": "IT Admin"}
        base.update({"iat": now, "nbf": now, "exp": now + 3600, "nonce": self.nonce})
        base.update(self.claims_override)
        for name in self.drop_claims:
            base.pop(name, None)
        return base

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(request)
        if request.method == "GET" and url in (ENTRA_JWKS, GOOGLE_JWKS):
            self.jwks_fetches += 1
            return httpx.Response(200, json={"keys": self.keys})
        if request.method == "POST" and url in (ENTRA_TOKEN, GOOGLE_TOKEN):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.last_form = form
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": self.token_error or "invalid_grant",
                                                               "error_description": "leaky detail"})
            assert form["grant_type"] == "authorization_code"
            assert b64(hashlib.sha256(form["code_verifier"].encode()).digest()) == self.challenge
            provider = "entra" if url == ENTRA_TOKEN else "google"
            claims = self.claims(provider)
            token = self.token_override(claims) if self.token_override else make_jwt(claims)
            return httpx.Response(200, json={"id_token": token, "access_token": "at-not-used",
                                             "token_type": "Bearer"})
        return httpx.Response(404)


@pytest.fixture()
def idp(monkeypatch):
    from app import sso

    fake = FakeIdP()
    monkeypatch.setattr(sso, "http_client_factory", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle)))
    sso.jwks_cache.clear()
    sso._unbound_failures.clear()
    sso._login_starts.clear()
    yield fake
    sso.jwks_cache.clear()


def configure(monkeypatch, **extra):
    from app.config import get_settings

    values = {
        "PUBLIC_BASE_URL": "https://testserver",
        "SSO_PROVIDERS": "entra,google",
        "SSO_ENTRA_TENANT_ID": TENANT,
        "SSO_ENTRA_CLIENT_ID": ENTRA_CLIENT,
        "SSO_ENTRA_CLIENT_SECRET": "entra-test-secret",
        "SSO_GOOGLE_CLIENT_ID": GOOGLE_CLIENT,
        "SSO_GOOGLE_CLIENT_SECRET": "google-test-secret",
        "SSO_GOOGLE_HOSTED_DOMAINS": "example.org",
        "SSO_ADMIN_EMAILS": f"{ADMIN_EMAIL},{G_ADMIN}",
    }
    values.update(extra)
    for k, v in values.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    get_settings.cache_clear()


@pytest.fixture()
def sso_client(client, monkeypatch, idp):
    configure(monkeypatch)
    client.base_url = "https://testserver"  # Secure cookies need https
    return client


def start(client, idp, provider="entra"):
    res = client.get(f"/auth/login/{provider}", follow_redirects=False)
    assert res.status_code == 303, res.text
    q = {k: v[0] for k, v in parse_qs(urlsplit(res.headers["location"]).query).items()}
    idp.nonce, idp.challenge = q["nonce"], q["code_challenge"]
    return res, q


def sign_in(client, idp, provider="entra", /, **overrides):
    idp.claims_override = overrides
    _, q = start(client, idp, provider)
    return client.get(f"/auth/callback/{provider}", params={"code": "auth-code", "state": q["state"]},
                      follow_redirects=False)


def session_token(res):
    for header in res.headers.get_list("set-cookie"):
        if header.startswith(SESSION + "=") and "Max-Age=0" not in header:
            return header.split(";", 1)[0].split("=", 1)[1]
    return None


def use_session(client, token):
    client.cookies.clear()
    if token:
        client.cookies.set(SESSION, token)


def me(client):
    return client.get("/auth/me")


def csrf(client):
    return {"X-CSRF-Token": me(client).json()["csrf_token"]}


def db():
    import app.db as dbmod

    return dbmod.SessionLocal()


def audits(action=None):
    from app import models

    s = db()
    try:
        q = s.query(models.AuditEvent).order_by(models.AuditEvent.id)
        if action:
            q = q.filter(models.AuditEvent.action == action)
        return [(e.actor, e.action, e.detail) for e in q.all()]
    finally:
        s.close()


def add_user(email, role):
    from app import models

    s = db()
    s.add(models.ConsoleUser(email=email, role=role, added_by="test", updated_at=time.time()))
    s.commit()
    s.close()


# ---- off by default: nothing changes -------------------------------------------------------------


def test_off_by_default_and_token_path_unchanged(client, idp):
    health = client.get("/api/health").json()
    assert health["sso_enabled"] is False
    assert "admin_token_accepted" not in health
    assert client.get("/auth/config").json() == {"enabled": False, "ready": False, "providers": []}
    assert client.get("/auth/login/entra", follow_redirects=False).status_code == 404
    assert client.get("/auth/me").status_code == 404
    assert client.get("/api/employees").status_code == 503
    assert idp.requests == []


def test_signed_in_session_opens_management_apis(env, idp):
    health = env.get("/api/health").json()
    assert health["sso_enabled"] is True
    assert env.get("/api/employees").status_code == 200
    assert env.get("/api/directory/status").status_code == 200
    assert env.patch("/api/org", json={"name": "Session Co"}, headers=AUTH).status_code == 200
    assert audits("org_update")[-1][0] == FIXTURE_ADMIN
    assert idp.requests == []


def test_csv_install_without_token_or_sso_fails_closed(client):
    assert client.get("/api/employees").status_code == 503
    assert client.get("/api/health").json()["admin_required"] is True
    # console-user management stays behind the gate too (503, not an open 403)
    assert client.put("/api/admins/x@y.example", json={"role": "admin"}).status_code == 503


# ---- happy paths ----------------------------------------------------------------------------


def test_entra_happy_path(sso_client, idp):
    res, q = start(sso_client, idp, "entra")
    loc = urlsplit(res.headers["location"])
    assert f"{loc.scheme}://{loc.netloc}{loc.path}" == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize"
    assert q["scope"] == "openid profile"  # Entra's email claim is ignored, so it isn't requested
    assert q["response_type"] == "code" and q["code_challenge_method"] == "S256"
    assert q["redirect_uri"] == "https://testserver/auth/callback/entra"
    assert q["client_id"] == ENTRA_CLIENT and q["prompt"] == "select_account"
    assert len(q["state"]) >= 40 and len(q["nonce"]) >= 40
    login_cookie = [h for h in res.headers.get_list("set-cookie") if h.startswith(LOGIN + "=")][0]
    for attr in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):  # must ride the IdP's cross-site redirect
        assert attr.lower() in login_cookie.lower()

    cb = sso_client.get("/auth/callback/entra", params={"code": "c1", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303 and cb.headers["location"] == "/"
    cookie = [h for h in cb.headers.get_list("set-cookie") if h.startswith(SESSION + "=")][0]
    for attr in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert attr.lower() in cookie.lower()
    assert "domain=" not in cookie.lower()
    form = idp.last_form
    assert form["client_secret"] == "entra-test-secret" and form["scope"] == "openid profile"
    assert form["redirect_uri"] == "https://testserver/auth/callback/entra" and form["code"] == "c1"

    who = me(sso_client).json()
    assert who["email"] == ADMIN_EMAIL and who["role"] == "admin" and who["provider"] == "entra"
    assert len(who["csrf_token"]) >= 40
    assert sso_client.get("/api/employees").status_code == 200
    assert sso_client.get("/api/directory/status").status_code == 200  # require_admin via session
    assert ("it.admin@contoso.example", "signin_success", "entra: it.admin@contoso.example") in audits()
    # only the hash is stored
    from app import models
    s = db()
    row = s.query(models.ConsoleSession).one()
    assert row.token_hash == hashlib.sha256(session_token(cb).encode()).hexdigest()
    assert session_token(cb) not in (row.token_hash, row.csrf_token)
    s.close()


def test_google_happy_path(sso_client, idp):
    res, q = start(sso_client, idp, "google")
    assert res.headers["location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert q["hd"] == "example.org" and q["scope"] == "openid email profile"
    cb = sso_client.get("/auth/callback/google", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303
    assert idp.last_form["client_secret"] == "google-test-secret"
    assert me(sso_client).json()["email"] == G_ADMIN
    assert sso_client.get("/api/employees").status_code == 200


def test_config_and_health_expose_no_ids_or_secrets(sso_client):
    cfg = sso_client.get("/auth/config").json()
    assert cfg == {"enabled": True, "ready": True,
                   "providers": [{"id": "entra", "label": "Microsoft"}, {"id": "google", "label": "Google"}]}
    health = sso_client.get("/api/health").json()
    assert health["admin_required"] is True and health["sso_enabled"] is True
    blob = json.dumps(cfg) + json.dumps(health)
    for value in (TENANT, ENTRA_CLIENT, GOOGLE_CLIENT, "entra-test-secret", "google-test-secret"):
        assert value not in blob


def test_no_session_means_401(sso_client):
    res = sso_client.get("/api/employees")
    assert res.status_code == 401 and res.json()["detail"]["code"] == "signin_required"
    assert sso_client.get("/auth/me").status_code == 401
    use_session(sso_client, "forged-session-value")
    assert sso_client.get("/api/employees").status_code == 401


# ---- refusals ------------------------------------------------------------------------------------


def _forged(**kw):
    return lambda claims: make_jwt(claims, **kw)


ENTRA_FAILURES = [
    ("bad_signature", {"token": _forged(key=OTHER_KEY)}),
    ("bad_algorithm", {"token": _forged(alg="none")}),
    ("bad_algorithm", {"token": _forged(alg="HS256")}),
    ("bad_algorithm", {"token": _forged(header_extra={"crit": ["exp"]})}),
    ("unknown_signing_key", {"token": _forged(kid="nope")}),
    ("unknown_signing_key", {"token": _forged(kid=None)}),
    ("wrong_issuer", {"claims": {"iss": "https://login.microsoftonline.com/99999999-2222-3333-4444-555555555555/v2.0"}}),
    ("wrong_issuer", {"claims": {"iss": "https://evil.example"}}),
    ("wrong_audience", {"claims": {"aud": "someone-else"}}),
    ("wrong_audience", {"claims": {"aud": [ENTRA_CLIENT, "other"]}}),
    ("token_expired", {"claims": {"exp": int(time.time()) - 600}}),
    ("token_not_yet_valid", {"claims": {"nbf": int(time.time()) + 3600}}),
    ("nonce_mismatch", {"claims": {"nonce": "attacker-nonce"}}),
    ("nonce_mismatch", {"drop": ("nonce",)}),
    ("wrong_tenant", {"claims": {"tid": "99999999-2222-3333-4444-555555555555"}}),
    ("wrong_token_version", {"claims": {"ver": "1.0"}}),
    ("guest_account", {"claims": {"idp": "https://sts.windows.net/99999999-2222-3333-4444-555555555555/"}}),
    ("guest_account", {"claims": {"acct": 1}}),  # optional claim: 1 = guest
    ("guest_account", {"claims": {"acct": "1"}}),
    ("not_authorized", {"claims": {"preferred_username": "someone@contoso.example"}}),
    # the unverified Entra "email" claim never grants access (nOAuth)
    ("not_authorized", {"claims": {"preferred_username": "someone@contoso.example", "email": ADMIN_EMAIL}}),
    ("missing_email", {"drop": ("preferred_username",)}),
    ("malformed_token", {"token": lambda c: "not-a-jwt"}),
]


@pytest.mark.parametrize("reason,case", ENTRA_FAILURES, ids=[f"{r}-{i}" for i, (r, _) in enumerate(ENTRA_FAILURES)])
def test_entra_refusals(sso_client, idp, reason, case):
    idp.token_override = case.get("token")
    idp.drop_claims = case.get("drop", ())
    res = sign_in(sso_client, idp, "entra", **case.get("claims", {}))
    assert res.status_code == 403, res.text
    assert session_token(res) is None
    assert "login-host" in res.text
    if reason != "not_authorized":
        assert reason not in res.text
    failures = audits("signin_failure")
    assert failures and failures[-1][2].startswith(f"entra: {reason}")
    assert audits("signin_success") == []
    assert me(sso_client).status_code == 401
    assert sso_client.get("/api/employees").status_code == 401


GOOGLE_FAILURES = [
    ("wrong_hosted_domain", {"hd": "evil.example"}),
    ("wrong_hosted_domain", {"hd": None}),
    ("email_not_verified", {"email_verified": False}),
    ("email_not_verified", {"email_verified": "false"}),
    ("email_not_verified", {"email_verified": 1}),  # only a JSON true (or "true") counts
    ("email_not_verified", {"email_verified": "True"}),
    ("email_not_verified", {"email_verified": None}),
    ("wrong_audience", {"aud": "other.apps.googleusercontent.com"}),
    ("wrong_issuer", {"iss": ENTRA_ISS}),
    ("not_authorized", {"email": "someone@example.org"}),
]


@pytest.mark.parametrize("reason,claims", GOOGLE_FAILURES, ids=[f"{r}-{i}" for i, (r, _) in enumerate(GOOGLE_FAILURES)])
def test_google_refusals(sso_client, idp, reason, claims):
    if claims.get("hd", "") is None:
        idp.drop_claims = ("hd",)
        claims = {}
    res = sign_in(sso_client, idp, "google", **claims)
    assert res.status_code == 403 and session_token(res) is None
    assert audits("signin_failure")[-1][2].startswith(f"google: {reason}")
    assert me(sso_client).status_code == 401


def test_failure_audit_names_email_only_after_signature_check(sso_client, idp):
    sign_in(sso_client, idp, "entra", preferred_username="someone@contoso.example")
    assert audits("signin_failure")[-1] == ("someone@contoso.example", "signin_failure",
                                            "entra: not_authorized (someone@contoso.example)")
    idp.token_override = _forged(key=OTHER_KEY)
    sign_in(sso_client, idp, "entra", preferred_username="forged@contoso.example")
    actor, _, detail = audits("signin_failure")[-1]
    assert actor == "anonymous" and "forged" not in detail


def test_state_mismatch_and_replay(sso_client, idp):
    _, q = start(sso_client, idp)
    bad = sso_client.get("/auth/callback/entra", params={"code": "c", "state": "x" * 43}, follow_redirects=False)
    assert bad.status_code == 400 and "state_unknown" not in bad.text
    assert not [r for r in idp.requests if r.method == "POST"]  # no code exchange
    ok = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert ok.status_code == 303
    replay = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert replay.status_code == 400 and session_token(replay) is None
    missing = sso_client.get("/auth/callback/entra", params={"code": "c"}, follow_redirects=False)
    assert missing.status_code == 400 and "state_missing" not in missing.text


def test_forged_callback_does_not_cancel_a_pending_login(sso_client, idp):
    _, q = start(sso_client, idp)
    junk = sso_client.get("/auth/callback/entra", params={"code": "c", "state": "attacker"}, follow_redirects=False)
    assert junk.status_code == 400
    assert not [h for h in junk.headers.get_list("set-cookie") if h.startswith(LOGIN + "=")]
    ok = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert ok.status_code == 303


def test_state_bound_to_browser(sso_client, idp):
    _, q = start(sso_client, idp)
    sso_client.cookies.clear()  # the callback arrives in another browser (stolen URL / login CSRF)
    res = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert res.status_code == 400 and "state_not_bound_to_browser" not in res.text
    assert session_token(res) is None


def test_state_expiry_and_provider_mismatch(sso_client, idp):
    from app import models

    _, q = start(sso_client, idp)
    s = db()
    s.query(models.SsoLoginState).update({"expires_at": time.time() - 1})
    s.commit()
    s.close()
    res = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert res.status_code == 400 and "state_expired" not in res.text
    _, q = start(sso_client, idp, "entra")
    res = sso_client.get("/auth/callback/google", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert res.status_code == 400 and "state_provider_mismatch" not in res.text


def test_pending_logins_are_capped(sso_client, idp, monkeypatch):
    from app import models, sso

    monkeypatch.setattr(sso, "MAX_PENDING_LOGINS", 5)
    for _ in range(12):
        start(sso_client, idp)
    s = db()
    assert s.query(models.SsoLoginState).count() == 5
    s.close()


def test_idp_error_and_token_endpoint_error(sso_client, idp):
    _, q = start(sso_client, idp)
    res = sso_client.get("/auth/callback/entra", params={"error": "access_denied", "state": q["state"],
                                                         "error_description": "<script>x</script>"},
                         follow_redirects=False)
    assert res.status_code == 403 and "idp_error:access_denied" not in res.text and "<script>x" not in res.text
    idp.token_status, idp.token_error = 400, "invalid_grant"
    res = sign_in(sso_client, idp)
    assert res.status_code == 403 and "token_exchange_failed:invalid_grant" not in res.text
    assert "leaky detail" not in json.dumps(audits())


def test_unbound_failures_are_rate_limited_in_audit(sso_client, idp):
    for i in range(30):
        sso_client.get("/auth/callback/entra", params={"code": "c", "state": f"probe-{i}"}, follow_redirects=False)
    assert len(audits("signin_failure")) == 20


def test_unknown_or_disabled_provider(sso_client, monkeypatch):
    assert sso_client.get("/auth/login/okta", follow_redirects=False).status_code == 404
    configure(monkeypatch, SSO_PROVIDERS="google")
    assert sso_client.get("/auth/login/entra", follow_redirects=False).status_code == 404
    assert sso_client.get("/auth/callback/entra", follow_redirects=False).status_code == 404


def test_jwks_cached_and_unknown_kid_refetch_is_rate_limited(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    assert sign_in(sso_client, idp).status_code == 303
    assert idp.jwks_fetches == 1
    idp.token_override = _forged(kid="rotated")
    assert sign_in(sso_client, idp).status_code == 403
    assert idp.jwks_fetches == 1  # fetched < 60 s ago: no refetch for an unknown kid


def test_key_rotation_refetches_jwks(sso_client, idp, monkeypatch):
    from app import sso

    assert sign_in(sso_client, idp).status_code == 303
    idp.keys = [jwk(KEY, "k1"), jwk(OTHER_KEY, "k2")]
    monkeypatch.setattr(sso, "JWKS_REFETCH_MIN_SECONDS", 0)
    idp.token_override = _forged(key=OTHER_KEY, kid="k2")
    assert sign_in(sso_client, idp).status_code == 303
    assert idp.jwks_fetches == 2


def test_verify_id_token_unit_cases(sso_client, idp):
    from app import sso

    cfg = sso.provider_config("entra")
    now = int(time.time())
    base = {"iss": ENTRA_ISS, "aud": [ENTRA_CLIENT], "iat": now, "exp": now + 60, "nonce": "n"}
    assert sso.verify_id_token(cfg, make_jwt(base), "n")["aud"] == [ENTRA_CLIENT]
    multi = {**base, "aud": [ENTRA_CLIENT, "x"], "azp": ENTRA_CLIENT}
    assert sso.verify_id_token(cfg, make_jwt(multi), "n")
    skew = {**base, "exp": now - 60}  # inside the two-minute skew
    assert sso.verify_id_token(cfg, make_jwt(skew), "n")
    with pytest.raises(sso.TokenError, match="malformed_token"):
        sso.verify_id_token(cfg, make_jwt({**base, "exp": "soon"}), "n")
    with pytest.raises(sso.TokenError, match="malformed_token"):
        sso.verify_id_token(cfg, make_jwt({**base, "nbf": True}), "n")
    with pytest.raises(sso.TokenError, match="malformed_token"):
        sso.verify_id_token(cfg, make_jwt({**base, "exp": True}), "n")
    weak = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    idp.keys = [jwk(weak, "weak")]
    sso.jwks_cache.clear()
    with pytest.raises(sso.TokenError, match="bad_signing_key"):
        sso.verify_id_token(cfg, make_jwt(base, key=weak, kid="weak"), "n")


# ---- roles ---------------------------------------------------------------------------------------


def test_entra_app_roles_grant_admin_or_viewer(sso_client, idp):
    res = sign_in(sso_client, idp, preferred_username="helpdesk@contoso.example", oid="oid-h",
                  roles=["SignOps.Viewer"])
    assert res.status_code == 303 and me(sso_client).json()["role"] == "viewer"
    res = sign_in(sso_client, idp, preferred_username="ops@contoso.example", oid="oid-o",
                  roles=["SignOps.Admin", "Other"])
    assert res.status_code == 303 and me(sso_client).json()["role"] == "admin"


def test_viewer_is_read_only(sso_client, idp):
    add_user("viewer@contoso.example", "viewer")
    assert sign_in(sso_client, idp, preferred_username="viewer@contoso.example", oid="oid-v").status_code == 303
    assert sso_client.get("/api/employees").status_code == 200
    res = sso_client.patch("/api/org", json={"name": "Nope"}, headers=csrf(sso_client))
    assert res.status_code == 403 and res.json()["detail"]["code"] == "read_only"
    assert sso_client.get("/api/admins").status_code == 403


def test_viewer_cannot_get_exchange_preview(sso_client, idp):
    """L3: GET /api/directory/exchange/preview is admin-only (viewer → 403)."""
    add_user("viewer@contoso.example", "viewer")
    assert sign_in(sso_client, idp, preferred_username="viewer@contoso.example", oid="oid-v").status_code == 303
    res = sso_client.get("/api/directory/exchange/preview")
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "read_only"


def test_console_user_management_is_audited(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    h = csrf(sso_client)
    assert sso_client.put("/api/admins/Bob@Contoso.example", json={"role": "viewer"}, headers=h).json()["role"] == "viewer"
    assert sso_client.put("/api/admins/bob@contoso.example", json={"role": "admin"}, headers=h).status_code == 200
    assert sso_client.put("/api/admins/bob@contoso.example", json={"role": "owner"}, headers=h).status_code == 422
    assert sso_client.put("/api/admins/not-an-email", json={"role": "admin"}, headers=h).status_code == 422
    env_change = sso_client.put(f"/api/admins/{ADMIN_EMAIL}", json={"role": "viewer"}, headers=h)
    assert env_change.status_code == 409 and env_change.json()["detail"]["code"] == "env_admin"
    assert sso_client.delete(f"/api/admins/{ADMIN_EMAIL}", headers=h).status_code == 409
    listing = sso_client.get("/api/admins").json()
    assert listing["env_admins"] == sorted([ADMIN_EMAIL, G_ADMIN])
    assert [u["email"] for u in listing["users"]] == ["bob@contoso.example"]
    assert listing["users"][0]["added_by"] == ADMIN_EMAIL
    assert listing["entra_roles"] == {"admin": "SignOps.Admin", "viewer": "SignOps.Viewer"}
    sets = audits("console_user_set")
    assert sets == [(ADMIN_EMAIL, "console_user_set", "bob@contoso.example: none -> viewer"),
                    (ADMIN_EMAIL, "console_user_set", "bob@contoso.example: viewer -> admin")]
    # mutations need CSRF too
    assert sso_client.put("/api/admins/carol@contoso.example", json={"role": "admin"}).status_code == 403


def test_removal_revokes_sessions_immediately(sso_client, idp):
    add_user("bob@contoso.example", "admin")
    bob = session_token(sign_in(sso_client, idp, preferred_username="bob@contoso.example", oid="oid-b"))
    sso_client.cookies.clear()  # the admin signs in from another browser
    admin = session_token(sign_in(sso_client, idp))
    use_session(sso_client, bob)
    assert sso_client.get("/api/employees").status_code == 200
    use_session(sso_client, admin)
    res = sso_client.delete("/api/admins/bob@contoso.example", headers=csrf(sso_client))
    assert res.json() == {"email": "bob@contoso.example", "removed": True, "sessions_revoked": 1}
    assert audits("console_user_removed")[-1][0] == ADMIN_EMAIL
    use_session(sso_client, bob)
    assert sso_client.get("/api/employees").status_code == 401


def test_role_change_applies_on_next_request(sso_client, idp):
    add_user("bob@contoso.example", "admin")
    bob = session_token(sign_in(sso_client, idp, preferred_username="bob@contoso.example", oid="oid-b"))
    from app import models
    s = db()
    s.get(models.ConsoleUser, "bob@contoso.example").role = "viewer"
    s.commit()
    s.close()
    use_session(sso_client, bob)
    assert sso_client.patch("/api/org", json={"name": "x"}, headers=csrf(sso_client)).status_code == 403
    s = db()
    s.delete(s.get(models.ConsoleUser, "bob@contoso.example"))
    s.commit()
    s.close()
    res = sso_client.get("/api/employees")
    assert res.status_code == 401 and res.json()["detail"]["code"] == "access_removed"


def test_last_console_admin_cannot_be_removed(sso_client, idp, monkeypatch):
    configure(monkeypatch, SSO_ADMIN_EMAILS=None)
    add_user("solo@contoso.example", "admin")
    assert sign_in(sso_client, idp, preferred_username="solo@contoso.example", oid="oid-s").status_code == 303
    h = csrf(sso_client)
    for res in (sso_client.delete("/api/admins/solo@contoso.example", headers=h),
                sso_client.put("/api/admins/solo@contoso.example", json={"role": "viewer"}, headers=h)):
        assert res.status_code == 409 and res.json()["detail"]["code"] == "last_admin"
    assert sso_client.put("/api/admins/two@contoso.example", json={"role": "admin"}, headers=h).status_code == 200
    assert sso_client.put("/api/admins/solo@contoso.example", json={"role": "viewer"}, headers=h).status_code == 200


def test_identity_pin_blocks_reused_email_until_reset(sso_client, idp):
    first = session_token(sign_in(sso_client, idp))
    assert first
    sso_client.cookies.clear()  # the reused account signs in from another browser
    res = sign_in(sso_client, idp, oid="a-different-account")
    assert res.status_code == 403 and session_token(res) is None
    assert audits("signin_failure")[-1][2] == f"entra: identity_changed ({ADMIN_EMAIL})"
    use_session(sso_client, first)
    h = csrf(sso_client)
    assert sso_client.delete(f"/api/admins/{ADMIN_EMAIL}/pin", headers=h).json()["pins_cleared"] == 1
    assert audits("console_user_pin_reset")[-1][0] == ADMIN_EMAIL
    assert sso_client.delete(f"/api/admins/{ADMIN_EMAIL}/pin", headers=h).status_code == 404
    assert sign_in(sso_client, idp, oid="a-different-account").status_code == 303


# ---- sessions, CSRF, logout --------------------------------------------------------------------


def _age_session(**fields):
    from app import models

    s = db()
    s.query(models.ConsoleSession).update(fields)
    s.commit()
    s.close()


def test_idle_timeout(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    _age_session(last_seen_at=time.time() - 31 * 60)
    res = sso_client.get("/api/employees")
    assert res.status_code == 401 and res.json()["detail"]["code"] == "session_expired"
    from app import models
    s = db()
    assert s.query(models.ConsoleSession).count() == 0
    s.close()


def test_absolute_timeout(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    _age_session(expires_at=time.time() - 1)
    assert sso_client.get("/api/employees").json()["detail"]["code"] == "session_expired"


def test_activity_extends_idle_but_not_absolute(sso_client, idp, monkeypatch):
    configure(monkeypatch, SSO_SESSION_IDLE_MINUTES="10", SSO_SESSION_MAX_HOURS="2")
    assert sign_in(sso_client, idp).status_code == 303
    from app import models
    s = db()
    row = s.query(models.ConsoleSession).one()
    assert row.expires_at - row.created_at == 2 * 3600
    s.close()
    _age_session(last_seen_at=time.time() - 9 * 60)
    assert sso_client.get("/api/employees").status_code == 200
    s = db()
    assert time.time() - s.query(models.ConsoleSession).one().last_seen_at < 5
    s.close()
    assert me(sso_client).json()["idle_minutes"] == 10


def test_csrf_required_for_unsafe_methods(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    token = csrf(sso_client)
    res = sso_client.patch("/api/org", json={"name": "No header"})
    assert res.status_code == 403 and res.json()["detail"]["code"] == "csrf"
    assert sso_client.patch("/api/org", json={"name": "Wrong"}, headers={"X-CSRF-Token": "x" * 43}).status_code == 403
    evil = {**token, "Origin": "https://evil.example"}
    assert sso_client.patch("/api/org", json={"name": "Evil"}, headers=evil).status_code == 403
    cross = {**token, "Sec-Fetch-Site": "cross-site"}
    assert sso_client.patch("/api/org", json={"name": "Cross"}, headers=cross).status_code == 403
    same = {**token, "Origin": "https://testserver", "Sec-Fetch-Site": "same-origin"}
    assert sso_client.patch("/api/org", json={"name": "Signed In Co"}, headers=same).status_code == 200
    assert sso_client.get("/api/org").json()["name"] == "Signed In Co"


def test_audit_names_the_signed_in_person(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    assert sso_client.patch("/api/org", json={"name": "Named"}, headers=csrf(sso_client)).status_code == 200
    assert audits("org_update")[-1][0] == ADMIN_EMAIL
    events = sso_client.get("/api/audit").json()
    assert any(e.get("actor") == ADMIN_EMAIL for e in events)


def test_logout(sso_client, idp):
    token = session_token(sign_in(sso_client, idp))
    assert sso_client.post("/auth/logout").status_code == 403  # CSRF
    res = sso_client.post("/auth/logout", headers=csrf(sso_client))
    assert res.status_code == 204
    cleared = [h for h in res.headers.get_list("set-cookie") if h.startswith(SESSION + "=")][0]
    assert "max-age=0" in cleared.lower()
    assert audits("signout")[-1] == (ADMIN_EMAIL, "signout", f"entra: {ADMIN_EMAIL}")
    use_session(sso_client, token)  # the old cookie is dead server-side
    assert sso_client.get("/api/employees").status_code == 401
    assert sso_client.post("/auth/logout").status_code == 204  # idempotent without a session


def test_new_sign_in_replaces_old_session_in_browser(sso_client, idp):
    first = session_token(sign_in(sso_client, idp))
    second = session_token(sign_in(sso_client, idp))
    assert first != second
    use_session(sso_client, first)
    assert sso_client.get("/api/employees").status_code == 401


# ---- the admin token with SSO on ---------------------------------------------------------------


LEFTOVER = {"Authorization": "Bearer leftover-admin-token-0123456789abcdef"}


def test_bearer_refused_by_default_with_sso(sso_client, monkeypatch):
    configure(monkeypatch, SIGNOPS_ADMIN_TOKEN="leftover-admin-token-0123456789abcdef")
    for path in ("/api/employees", "/api/directory/status", "/api/rules"):
        res = sso_client.get(path, headers=LEFTOVER)
        assert res.status_code == 401 and res.json()["detail"]["code"] == "token_removed", path
    health = sso_client.get("/api/health").json()
    assert "admin_token_accepted" not in health


def test_break_glass_token_works_and_is_audited(sso_client, monkeypatch):
    configure(monkeypatch, SIGNOPS_ADMIN_TOKEN="leftover-admin-token-0123456789abcdef",
              SSO_ALLOW_ADMIN_TOKEN="true")
    assert "admin_token_accepted" not in sso_client.get("/auth/config").json()
    assert sso_client.get("/api/employees", headers=LEFTOVER).status_code == 401
    assert sso_client.get("/api/directory/status", headers=LEFTOVER).status_code == 401
    bad = {"Authorization": "Bearer " + "x" * 40}
    assert sso_client.get("/api/employees", headers=bad).status_code == 401
    assert sso_client.patch("/api/org", json={"name": "Glass"}, headers=LEFTOVER).status_code == 401
    assert sso_client.put("/api/admins/new@contoso.example", json={"role": "admin"}, headers=LEFTOVER).status_code == 401


def test_break_glass_works_when_sso_is_misconfigured(sso_client, monkeypatch):
    configure(monkeypatch, SIGNOPS_ADMIN_TOKEN="leftover-admin-token-0123456789abcdef",
              SSO_ALLOW_ADMIN_TOKEN="true", SSO_ENTRA_TENANT_ID="common")
    assert sso_client.get("/api/employees").status_code == 503
    refused = sso_client.get("/api/employees", headers=LEFTOVER)
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "token_removed"


@pytest.mark.parametrize("extra,needle", [
    ({"SSO_ENTRA_TENANT_ID": "common"}, "SSO_ENTRA_TENANT_ID"),
    ({"SSO_ENTRA_CLIENT_ID": ""}, "SSO_ENTRA_CLIENT_ID"),
    ({"SSO_ENTRA_CLIENT_SECRET": None}, "SSO_ENTRA_CLIENT_CERT_PATH"),
    ({"SSO_GOOGLE_CLIENT_SECRET": None}, "SSO_GOOGLE_CLIENT_SECRET"),
    ({"SSO_GOOGLE_CLIENT_ID": "abc"}, "SSO_GOOGLE_CLIENT_ID"),
    ({"SSO_GOOGLE_HOSTED_DOMAINS": ""}, "SSO_GOOGLE_HOSTED_DOMAINS"),
    ({"SSO_PROVIDERS": "entra,okta"}, "SSO_PROVIDERS"),
    ({"PUBLIC_BASE_URL": "http://signops.corp.example"}, "PUBLIC_BASE_URL"),
    ({"PUBLIC_BASE_URL": "https://signops.corp.example/console"}, "PUBLIC_BASE_URL"),
])
def test_misconfiguration_fails_closed(sso_client, idp, monkeypatch, extra, needle):
    configure(monkeypatch, **extra, ALLOWED_HOSTS="testserver")
    res = sso_client.get("/api/employees")
    assert res.status_code == 503 and needle in res.json()["detail"]
    assert "entra-test-secret" not in res.text and "google-test-secret" not in res.text
    assert sso_client.get("/auth/config").json()["ready"] is False
    assert sso_client.get("/auth/login/entra", follow_redirects=False).status_code in (503, 404)
    assert idp.requests == []


def test_localhost_http_is_allowed_for_trials(monkeypatch):
    from app import sso

    configure(monkeypatch, PUBLIC_BASE_URL="http://localhost:8742")
    assert sso.config_errors() == []
    assert sso.redirect_uri("entra") == "http://localhost:8742/auth/callback/entra"


def test_entra_certificate_credential(sso_client, idp, monkeypatch, tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "signops-signin")])
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + dt.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    pem = tmp_path / "signin.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM))
    configure(monkeypatch, SSO_ENTRA_CLIENT_SECRET=None, SSO_ENTRA_CLIENT_CERT_PATH=str(pem))
    assert sign_in(sso_client, idp).status_code == 303
    form = idp.last_form
    assert "client_secret" not in form
    assert form["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    h64, p64, s64 = form["client_assertion"].split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    header = json.loads(base64.urlsafe_b64decode(pad(h64)))
    claims = json.loads(base64.urlsafe_b64decode(pad(p64)))
    assert header["alg"] == "PS256" and "x5t#S256" in header
    assert claims["aud"] == ENTRA_TOKEN and claims["iss"] == claims["sub"] == ENTRA_CLIENT
    key.public_key().verify(base64.urlsafe_b64decode(pad(s64)), f"{h64}.{p64}".encode(),
                            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
    configure(monkeypatch, SSO_ENTRA_CLIENT_SECRET=None, SSO_ENTRA_CLIENT_CERT_PATH=str(tmp_path / "missing.pem"))
    res = sign_in(sso_client, idp)
    assert res.status_code == 403 and "client_credential_unusable" not in res.text


def test_sso_secrets_never_logged(sso_client, idp, caplog):
    caplog.set_level("DEBUG")
    sign_in(sso_client, idp)
    idp.token_status = 401
    sign_in(sso_client, idp)
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("signops")]
    text = "\n".join(ours) + json.dumps(audits())
    for secret in ("entra-test-secret", "google-test-secret", "at-not-used", "auth-code"):
        assert secret not in text


# ---- console wiring (static checks; the console is plain ES modules) ----------------------------


def _static(name):
    from pathlib import Path

    return (Path(__file__).resolve().parent.parent / "static" / name).read_text()


def test_console_sends_csrf_and_keeps_read_only_users_signed_in():
    common = _static("common.js")
    assert 'headers["X-CSRF-Token"] = csrfToken' in common
    assert 'code !== "read_only"' in common
    assert "localStorage" not in common and "sessionStorage" not in common
    app_js = _static("app.js")
    assert 'rawFetch("/auth/me")' in app_js
    assert "await endSession()" in app_js and '"/auth/logout"' in common
    assert 'window.location.replace("/login")' in app_js


def test_directory_page_ids_exist():
    import re

    html = _static("index.html")
    ids = set(re.findall(r'id="([^"]+)"', html))
    for ref in re.findall(r'\$\("#([A-Za-z][\w-]*)', _static("directory.js")):
        assert ref in ids, f"directory.js looks up #{ref}, which index.html lacks"
    assert 'X-CSRF-Token' in _static("common.js")


# ---- review follow-ups (#33) --------------------------------------------------------------------


def test_entra_member_acct_claim_is_accepted(sso_client, idp):
    res = sign_in(sso_client, idp, "entra", acct=0)
    assert res.status_code == 303 and session_token(res)


def test_google_email_verified_string_true_is_accepted(sso_client, idp):
    res = sign_in(sso_client, idp, "google", email_verified="true")
    assert res.status_code == 303 and session_token(res)


def test_delete_revokes_an_entra_role_session_with_no_console_row(sso_client, idp):
    """An app-role user has no console row; DELETE still ends their sessions at once (the role in
    the session is a sign-in snapshot, so removing it in Entra alone only blocks new sign-ins)."""
    eve = session_token(sign_in(sso_client, idp, preferred_username="eve@contoso.example", oid="oid-e",
                                roles=["SignOps.Admin"]))
    assert eve
    sso_client.cookies.clear()
    admin = session_token(sign_in(sso_client, idp))
    use_session(sso_client, eve)
    assert sso_client.get("/api/employees").status_code == 200
    use_session(sso_client, admin)
    res = sso_client.delete("/api/admins/eve@contoso.example", headers=csrf(sso_client))
    assert res.status_code == 200
    assert res.json() == {"email": "eve@contoso.example", "removed": False, "sessions_revoked": 1}
    assert "eve@contoso.example (was none); sessions revoked: 1" in audits("console_user_removed")[-1][2]
    use_session(sso_client, eve)
    assert sso_client.get("/api/employees").status_code == 401


def test_require_admin_refuses_the_token_when_sso_disallows_it(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request

    from app import auth, sso

    configure(monkeypatch, SIGNOPS_ADMIN_TOKEN="leftover-admin-token-0123456789abcdef")
    request = Request({"type": "http", "method": "POST", "path": "/api/directory/sync/entra",
                       "headers": [], "query_string": b""})
    request.state.console_auth = None
    with pytest.raises(HTTPException) as exc:
        auth.require_admin(request, "Bearer leftover-admin-token-0123456789abcdef")
    assert exc.value.status_code == 401 and exc.value.detail["code"] == "token_removed"
    request.state.console_auth = sso.ConsoleAuth(kind="session", role="admin", email=ADMIN_EMAIL, actor=ADMIN_EMAIL)
    assert auth.require_admin(request, None) is None  # a signed-in admin passes without a token
    configure(monkeypatch, SIGNOPS_ADMIN_TOKEN="leftover-admin-token-0123456789abcdef",
              SSO_ALLOW_ADMIN_TOKEN="true")
    request.state.console_auth = None
    with pytest.raises(HTTPException) as exc:
        auth.require_admin(request, "Bearer leftover-admin-token-0123456789abcdef")
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException) as exc:
        auth.require_admin(request, "Bearer " + "x" * 40)
    assert exc.value.status_code == 401


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_cookie_get_from_another_site_is_refused_before_side_effects(sso_client, idp, site):
    """/api/export/all is a GET that writes a bulk_export audit row. The Strict session cookie
    keeps other sites' links from carrying the session; Sec-Fetch-Site refuses what remains
    (a sibling subdomain is same-site, so Strict alone would let it through)."""
    assert sign_in(sso_client, idp).status_code == 303
    res = sso_client.get("/api/export/all", headers={"Sec-Fetch-Site": site})
    assert res.status_code == 403 and res.json()["detail"]["code"] == "cross_site"
    assert audits("bulk_export") == []
    assert sso_client.get("/auth/me", headers={"Sec-Fetch-Site": site}).status_code == 403
    for ok in ("same-origin", "none", None):
        headers = {"Sec-Fetch-Site": ok} if ok else {}
        assert sso_client.get("/api/export/all", headers=headers).status_code == 200
    assert len(audits("bulk_export")) == 3
    assert audits("bulk_export")[-1][0] == ADMIN_EMAIL


def test_unsafe_request_from_a_sibling_subdomain_is_refused(sso_client, idp):
    assert sign_in(sso_client, idp).status_code == 303
    headers = {**csrf(sso_client), "Sec-Fetch-Site": "same-site"}
    res = sso_client.patch("/api/org", json={"name": "Sibling"}, headers=headers)
    assert res.status_code == 403


def test_sign_in_works_when_the_callback_does_not_carry_the_strict_cookie(sso_client, idp):
    """Real browsers don't send the Strict session cookie on the IdP's cross-site redirect to the
    callback. Starting the sign-in (same-origin) ends the old session; the callback sets the new one."""
    first = session_token(sign_in(sso_client, idp))
    _, q = start(sso_client, idp, "entra")  # the old session cookie rides this same-origin click
    login_cookie = sso_client.cookies.get(LOGIN)
    sso_client.cookies.clear()
    sso_client.cookies.set(LOGIN, login_cookie)  # only the Lax login cookie reaches the callback
    cb = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303 and session_token(cb)
    assert me(sso_client).json()["email"] == ADMIN_EMAIL
    use_session(sso_client, first)
    assert sso_client.get("/api/employees").status_code == 401  # no fixation: the old one is gone


def test_login_from_another_site_does_not_end_the_session(sso_client, idp):
    token = session_token(sign_in(sso_client, idp))
    res = sso_client.get("/auth/login/entra", headers={"Sec-Fetch-Site": "same-site"}, follow_redirects=False)
    assert res.status_code == 303
    use_session(sso_client, token)
    assert sso_client.get("/api/employees").status_code == 200


def test_login_starts_are_rate_limited_per_ip(sso_client, idp, monkeypatch):
    from app import models, sso

    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IP", 3)
    for _ in range(3):
        assert sso_client.get("/auth/login/entra", follow_redirects=False).status_code == 303
    res = sso_client.get("/auth/login/google", follow_redirects=False)
    assert res.status_code == 429 and res.headers["Retry-After"] == str(sso.LOGIN_RATE_WINDOW_SECONDS)
    assert sso.LOGIN_COOKIE not in res.headers.get("set-cookie", "")
    s = db()
    assert s.query(models.SsoLoginState).count() == 3  # the flood never reached the pending table
    s.close()
    # another address is unaffected
    assert sso._login_start_allowed("203.0.113.9") is True
    # the window slides
    stamps = sso._login_starts["testclient"]
    for i in range(len(stamps)):
        stamps[i] -= sso.LOGIN_RATE_WINDOW_SECONDS + 1
    assert sso_client.get("/auth/login/entra", follow_redirects=False).status_code == 303


def test_one_ip_cannot_evict_other_pending_logins(sso_client, idp, monkeypatch):
    from app import sso

    monkeypatch.setattr(sso, "MAX_PENDING_LOGINS", 10)
    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IP", 5)
    _, q = start(sso_client, idp, "entra")  # a real user's pending login
    victim = sso_client.cookies.get(LOGIN)
    for _ in range(50):  # an attacker hammering from one address
        sso_client.get("/auth/login/entra", follow_redirects=False)
    sso_client.cookies.clear()
    sso_client.cookies.set(LOGIN, victim)
    cb = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303 and session_token(cb)


def test_login_rate_limiter_bounds_tracked_addresses(monkeypatch):
    """Devin #36 follow-up: a table full of live entries no longer refuses new addresses for the
    whole window; it drops the least recently used entry instead (stale ones go first)."""
    from app import sso

    now = [1_000_000.0]
    monkeypatch.setattr(sso.time, "time", lambda: now[0])
    monkeypatch.setattr(sso, "LOGIN_RATE_MAX_TRACKED_IPS", 3)
    sso._login_starts.clear()
    for ip in ("198.51.100.1", "198.51.100.2", "198.51.100.3"):
        assert sso._login_start_allowed(ip)
    now[0] += 1
    assert sso._login_start_allowed("198.51.100.1")  # .1 is now the most recently used
    now[0] += 1
    assert sso._login_start_allowed("198.51.100.4") is True  # full of live entries: evict, don't refuse
    assert list(sso._login_starts) == ["198.51.100.3", "198.51.100.1", "198.51.100.4"]  # .2 was LRU
    assert len(sso._login_starts["198.51.100.1"]) == 2  # survivors keep their counts
    now[0] += sso.LOGIN_RATE_WINDOW_SECONDS - 1.5  # .3 (last start at t0) is now stale, .1 is not
    assert sso._login_start_allowed("198.51.100.5") is True
    assert list(sso._login_starts) == ["198.51.100.1", "198.51.100.4", "198.51.100.5"]  # stale first
    now[0] += 10 * sso.LOGIN_RATE_WINDOW_SECONDS  # all stale now
    assert sso._login_start_allowed("198.51.100.6") is True
    assert set(sso._login_starts) == {"198.51.100.6"}  # every stale entry at the front is swept


def test_stale_entries_are_swept_beyond_the_room_one_start_needs(monkeypatch):
    """Devin #39: at the cap, every expired entry at the front goes, not just the one entry the
    new start needs, so the table doesn't stay full of dead entries. The entries here are
    1.5 windows old: stale under the real threshold, live under a doubled one."""
    from app import sso

    now = [1_000_000.0]
    monkeypatch.setattr(sso.time, "time", lambda: now[0])
    monkeypatch.setattr(sso, "LOGIN_RATE_MAX_TRACKED_IPS", 5)
    sso._login_starts.clear()
    for ip in ("198.51.100.1", "198.51.100.2", "198.51.100.3"):
        assert sso._login_start_allowed(ip)
    now[0] += 1.5 * sso.LOGIN_RATE_WINDOW_SECONDS
    for ip in ("198.51.100.4", "198.51.100.5"):  # table now exactly full, nothing swept yet
        assert sso._login_start_allowed(ip)
    assert len(sso._login_starts) == 5
    assert sso._login_start_allowed("198.51.100.6")  # needs one slot; all 3 stale entries go
    assert list(sso._login_starts) == ["198.51.100.4", "198.51.100.5", "198.51.100.6"]


@pytest.mark.parametrize("breakage", ["corrupt", "directory", "dangling-symlink"])
def test_a_start_that_fails_on_a_bad_install_key_is_not_rate_counted(sso_client, idp, monkeypatch, tmp_path,
                                                                    caplog, breakage):
    """Devin #39/#40: a corrupt key file, or a key path that can't be read at all, makes sign-in
    unavailable (503 without the path; the path is logged, once, never content) and the failed
    start doesn't use up the client's quota, so fixing the file is enough."""
    import logging

    from app import install_key, sso
    from app.config import get_settings

    if breakage == "dangling-symlink" and os.name != "posix":
        pytest.skip("POSIX symlinks")
    bad = tmp_path / "bad-install-key-file"
    if breakage == "corrupt":
        bad.write_bytes(b"secret-looking-but-wrong")
    elif breakage == "directory":
        bad.mkdir()
    else:
        bad.symlink_to(tmp_path / "missing-target")
    monkeypatch.setenv("SIGNOPS_INSTALL_KEY_FILE", str(bad))
    get_settings.cache_clear()
    monkeypatch.setattr(install_key, "_masters", {})
    monkeypatch.setattr(install_key, "_logged", {})
    sso._login_starts.clear()
    with caplog.at_level(logging.ERROR, logger="signops.sso"):
        for _ in range(sso.LOGIN_STARTS_PER_IP + 2):
            res = sso_client.get("/auth/login/entra", follow_redirects=False)
            assert res.status_code == 503 and "Sign-in is unavailable" in res.text
            assert "secret-looking" not in res.text
            assert str(tmp_path) not in res.text and "bad-install-key-file" not in res.text  # no path
            assert "set-cookie" not in res.headers and res.headers["cache-control"] == "no-store"
    errors = [r.getMessage() for r in caplog.records if r.name == "signops.sso" and "sign-in unavailable" in r.getMessage()]
    assert len(errors) == 1 and str(bad) in errors[0]  # logged once, not once per attempt
    assert len(sso._login_starts) == 0  # nothing counted
    if breakage == "directory":
        bad.rmdir()
    else:
        bad.unlink()  # fixed: a new key is generated and sign-in works at once
    start(sso_client, idp)


def test_a_nul_in_the_install_key_path_is_a_503_and_not_rate_counted(sso_client, idp, monkeypatch, caplog):
    """Devin #42: a non-OSError key path (NUL) gave a bare 500; it is a 503 like any broken key."""
    import logging
    from types import SimpleNamespace

    from app import install_key, sso

    real = install_key.get_settings()
    monkeypatch.setattr(install_key, "get_settings",
                        lambda: SimpleNamespace(signops_install_key_file="/srv/signops/a\0b.key"))
    monkeypatch.setattr(install_key, "_masters", {})
    monkeypatch.setattr(install_key, "_logged", {})
    sso._login_starts.clear()
    with caplog.at_level(logging.ERROR, logger="signops.sso"):
        for _ in range(sso.LOGIN_STARTS_PER_IP + 2):
            res = sso_client.get("/auth/login/entra", follow_redirects=False)
            assert res.status_code == 503 and "Sign-in is unavailable" in res.text
            assert "NUL" not in res.text and "set-cookie" not in res.headers
    errors = [r.getMessage() for r in caplog.records if r.name == "signops.sso" and "sign-in unavailable" in r.getMessage()]
    assert len(errors) == 1 and "NUL character" in errors[0]
    assert len(sso._login_starts) == 0  # nothing counted
    monkeypatch.setattr(install_key, "get_settings", lambda: real)  # fixed: sign-in works at once
    start(sso_client, idp)


def test_tracking_table_keeps_every_entry_up_to_exactly_the_cap(monkeypatch):
    """The cap is inclusive: filling it exactly evicts nothing (catches a `>=` off-by-one)."""
    from app import sso

    monkeypatch.setattr(sso, "LOGIN_RATE_MAX_TRACKED_IPS", 3)
    sso._login_starts.clear()
    for ip in ("198.51.100.1", "198.51.100.2", "198.51.100.3"):
        assert sso._login_start_allowed(ip)
    assert list(sso._login_starts) == ["198.51.100.1", "198.51.100.2", "198.51.100.3"]
    monkeypatch.setattr(sso, "LOGIN_RATE_MAX_TRACKED_IPS", 4)
    sso._login_starts.clear()
    sso._login_start_allowed("198.51.100.1")
    sso._login_starts["198.51.100.1"][0] -= sso.LOGIN_RATE_WINDOW_SECONDS + 1  # stale, but under the cap
    assert sso._login_start_allowed("2001:db8:1:1::/64")  # 1 + 3 = exactly the cap: no sweep yet
    assert len(sso._login_starts) == 4 and "198.51.100.1" in sso._login_starts


def test_tracking_eviction_never_drops_the_requesters_own_buckets(monkeypatch):
    """Evicting to make room must not reset the client's own wider quota: a /64 in the same /48
    keeps counting against that /48."""
    from app import sso

    monkeypatch.setattr(sso, "LOGIN_RATE_MAX_TRACKED_IPS", 3)
    sso._login_starts.clear()
    assert sso._login_start_allowed("2001:db8:1:1::/64")  # /64, /56, /48: table full
    sso._login_starts.move_to_end("2001:db8:1::/48", last=False)  # the /48 is now the LRU entry
    assert sso._login_start_allowed("2001:db8:1:100::/64")  # new /64 and /56, same /48
    assert set(sso._login_starts) == {"2001:db8:1:100::/64", "2001:db8:1:100::/56", "2001:db8:1::/48"}
    assert len(sso._login_starts["2001:db8:1::/48"]) == 2


class _CountingOrderedDict(__import__("collections").OrderedDict):
    """Counts every entry handed out by iteration, so a test can bound the work per call
    without timing anything."""

    inspected = 0

    def __iter__(self):
        for key in super().__iter__():
            type(self).inspected += 1
            yield key

    def keys(self):
        return list(iter(self))

    def items(self):
        return [(k, self[k]) for k in iter(self)]

    def values(self):
        return [self[k] for k in iter(self)]


def test_tracking_eviction_is_constant_work_per_start(monkeypatch):
    """Devin #38: making room used to copy and scan the whole table (up to 10,000 keys) under
    the global lock on every new address once full. Popping from the front inspects O(1)
    entries per start, amortized, whatever the table size."""
    from app import sso

    for size in (500, 5_000):
        monkeypatch.setattr(sso, "LOGIN_RATE_MAX_TRACKED_IPS", size)
        table = _CountingOrderedDict()
        monkeypatch.setattr(sso, "_login_starts", table)
        for i in range(size):
            assert sso._login_start_allowed(f"10.{i >> 16 & 255}.{i >> 8 & 255}.{i & 255}")
        assert len(table) == size and _CountingOrderedDict.inspected == 0  # under the cap: no scan
        starts = 400
        for i in range(starts):
            assert sso._login_start_allowed(f"172.16.{i >> 8}.{i & 255}")
        assert _CountingOrderedDict.inspected <= 2 * starts  # was `size` per start
        oldest_left = next(__import__("collections").OrderedDict.__iter__(table))  # uncounted
        assert len(table) == size and oldest_left == f"10.0.{starts >> 8}.{starts & 255}"  # LRU went
        _CountingOrderedDict.inspected = 0


def test_a_wide_flood_no_longer_locks_out_new_addresses(sso_client, idp, monkeypatch):
    """Before: once the table held LOGIN_RATE_MAX_TRACKED_IPS live addresses, every new address
    got 429 for up to 10 minutes. Now a real admin from a new address can still start a login."""
    from fastapi.testclient import TestClient

    from app import sso

    monkeypatch.setattr(sso, "LOGIN_RATE_MAX_TRACKED_IPS", 20)
    for i in range(20):
        assert sso._login_start_allowed(f"198.51.100.{i}")
    admin = TestClient(sso_client.app, base_url="https://testserver", client=("203.0.113.50", 4000))
    assert admin.get("/auth/login/entra", follow_redirects=False).status_code == 303
    assert len(sso._login_starts) == 20 and "203.0.113.50" in sso._login_starts


# ---- client IPs with brackets or a port (Devin #35 follow-up) -----------------------------------


def test_client_ip_uses_the_forwarded_address_only_from_a_trusted_proxy(monkeypatch):
    from types import SimpleNamespace

    from app import sso
    from app.config import get_settings

    request = SimpleNamespace(
        client=SimpleNamespace(host="testclient"),
        headers={"x-forwarded-for": "203.0.113.9"},
    )
    assert sso._client_ip(request) == "testclient"
    monkeypatch.setenv("SIGNOPS_TRUSTED_PROXIES", "testclient")
    get_settings.cache_clear()
    assert sso._client_ip(request) == "203.0.113.9"


@pytest.mark.parametrize("host,bucket", [
    ("198.51.100.7:4000", "198.51.100.7"),
    ("198.51.100.7:65535", "198.51.100.7"),
    ("[2001:db8:1:2::a]:443", "2001:db8:1:2::/64"),
    ("[2001:db8:1:2::a]", "2001:db8:1:2::/64"),
    ("[::1]:8080", "::/64"),
    ("[::ffff:198.51.100.7]:443", "198.51.100.7"),
    ("[fe80::1%eth0]:80", "fe80::/64"),
    (" 198.51.100.7 ", "198.51.100.7"),
    ("[2001:db8::1", "[2001:db8::1"),  # malformed: used as-is, never crashes
    ("testclient:80", "testclient:80"),
])
def test_client_ip_strips_brackets_and_port(host, bucket):
    from types import SimpleNamespace

    from app import sso

    assert sso._client_ip(SimpleNamespace(client=SimpleNamespace(host=host))) == bucket


def test_ports_do_not_split_one_client_into_many_buckets(monkeypatch):
    from types import SimpleNamespace

    from app import sso

    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IP", 3)
    sso._login_starts.clear()
    hosts = [f"198.51.100.20:{p}" for p in range(1000, 1004)] + [f"[2001:db8:5:6::1]:{p}" for p in range(1000, 1004)]
    results = [sso._login_start_allowed(sso._client_ip(SimpleNamespace(client=SimpleNamespace(host=h))))
               for h in hosts]
    assert results == [True, True, True, False] * 2
    assert {"198.51.100.20", "2001:db8:5:6::/64"} <= set(sso._login_starts)


# ---- IPv6: a second, wider /56 bucket (Devin #35 follow-up) ------------------------------------


def test_rate_buckets_add_the_enclosing_56_and_48_for_ipv6_only():
    from app import sso

    assert sso.IPV6_WIDE_BUCKET_PREFIX == 56 and sso.IPV6_SITE_BUCKET_PREFIX == 48
    assert sso._rate_buckets("2001:db8:1:2::/64") == [
        ("2001:db8:1:2::/64", sso.LOGIN_STARTS_PER_IP),
        ("2001:db8:1::/56", sso.LOGIN_STARTS_PER_IPV6_WIDE),
        ("2001:db8:1::/48", sso.LOGIN_STARTS_PER_IPV6_SITE),
    ]
    assert sso._rate_buckets("2001:db8:1:ff::/64")[1][0] == "2001:db8:1::/56"
    assert sso._rate_buckets("2001:db8:1:100::/64")[1:] == [
        ("2001:db8:1:100::/56", sso.LOGIN_STARTS_PER_IPV6_WIDE),
        ("2001:db8:1::/48", sso.LOGIN_STARTS_PER_IPV6_SITE),
    ]
    assert sso._rate_buckets("2001:db8:2:ff00::/64")[2][0] == "2001:db8:2::/48"
    assert sso._rate_buckets("198.51.100.7") == [("198.51.100.7", sso.LOGIN_STARTS_PER_IP)]
    assert sso._rate_buckets("testclient") == [("testclient", sso.LOGIN_STARTS_PER_IP)]


def test_rotating_64s_within_one_56_shares_the_wide_quota(sso_client, idp, monkeypatch):
    """Rotating through the 256 /64s of one /56 used to get a fresh per-/64 quota each time. Now
    the whole /56 is capped at LOGIN_STARTS_PER_IPV6_WIDE, the victim's pending login survives,
    and a neighbouring /56 is unaffected."""
    from fastapi.testclient import TestClient

    from app import models, sso

    monkeypatch.setattr(sso, "MAX_PENDING_LOGINS", 20)
    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IP", 5)
    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IPV6_WIDE", 8)
    _, q = start(sso_client, idp, "entra")  # a real user's pending login
    victim = sso_client.cookies.get(LOGIN)
    codes = []
    for subnet in range(10):  # ten different /64s, all inside 2001:db8:bad::/56
        attacker = TestClient(sso_client.app, base_url="https://testserver",
                              client=(f"2001:db8:bad:{subnet:x}::1", 4000))
        for _ in range(5):
            codes.append(attacker.get("/auth/login/entra", follow_redirects=False).status_code)
    assert codes.count(303) == 8 and codes.count(429) == 42
    s = db()
    assert s.query(models.SsoLoginState).count() == 9  # the victim's plus the /56's quota
    s.close()
    assert len(sso._login_starts["2001:db8:bad::/56"]) == 8
    # a refused start counts against no bucket: the second /64 only got its 3 allowed starts
    assert len(sso._login_starts["2001:db8:bad:1::/64"]) == 3
    neighbour = TestClient(sso_client.app, base_url="https://testserver", client=("2001:db8:bad:100::1", 4000))
    assert neighbour.get("/auth/login/entra", follow_redirects=False).status_code == 303  # next /56
    sso_client.cookies.clear()
    sso_client.cookies.set(LOGIN, victim)
    cb = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303 and session_token(cb)


def test_wide_buckets_count_toward_the_tracked_address_cap(monkeypatch):
    from app import sso

    monkeypatch.setattr(sso, "LOGIN_RATE_MAX_TRACKED_IPS", 4)
    sso._login_starts.clear()
    assert sso._login_start_allowed("2001:db8:1:1::/64")  # three entries: the /64, its /56, its /48
    assert sso._login_start_allowed("2001:db8:1:2::/64")  # one new entry: /56 and /48 are shared
    assert len(sso._login_starts) == 4
    assert sso._login_start_allowed("2001:db8:2:1::/64")  # three new entries: the three LRU ones go
    assert list(sso._login_starts) == ["2001:db8:1::/48", "2001:db8:2:1::/64", "2001:db8:2::/56", "2001:db8:2::/48"]


def test_the_56_quota_is_60_starts_at_the_shipped_defaults():
    """Three /64s of one /56 at the real limits: 30 each would be 90, the /56 stops it at 60."""
    from app import sso

    sso._login_starts.clear()
    allowed = sum(sso._login_start_allowed(f"2001:db8:7:{n}::/64") for n in range(3) for _ in range(30))
    assert allowed == 60 == sso.LOGIN_STARTS_PER_IPV6_WIDE
    assert len(sso._login_starts["2001:db8:7::/56"]) == 60
    assert sso._login_start_allowed("2001:db8:7:100::/64")  # the next /56 has its own quota


def test_the_48_quota_caps_rotation_across_56s(monkeypatch):
    from app import sso

    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IP", 3)
    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IPV6_WIDE", 5)
    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IPV6_SITE", 12)
    sso._login_starts.clear()
    allowed = sum(sso._login_start_allowed(f"2001:db8:8:{n:x}00::/64") for n in range(10) for _ in range(3))
    assert allowed == 12  # ten /56s x 3 would be 30
    assert len(sso._login_starts["2001:db8:8::/48"]) == 12
    assert sso._login_start_allowed("2001:db8:9::/64")  # the next /48 has its own quota


def test_devins_48_scenario_no_longer_evicts_a_real_users_login(sso_client, idp):
    """Devin #36 repro at the shipped limits: 9 /56s x 2 /64s of one /48, 30 starts each (540).
    Before: all 540 got through, filled the 500 cap and evicted the victim's pending login. Now
    the /48 stops the flood at LOGIN_STARTS_PER_IPV6_SITE and the victim signs in."""
    from fastapi.testclient import TestClient

    from app import models, sso

    assert (sso.MAX_PENDING_LOGINS, sso.LOGIN_STARTS_PER_IP, sso.LOGIN_STARTS_PER_IPV6_WIDE,
            sso.LOGIN_STARTS_PER_IPV6_SITE) == (500, 30, 60, 240)
    _, q = start(sso_client, idp, "entra")
    victim = sso_client.cookies.get(LOGIN)
    codes = []
    for n56 in range(9):
        for n64 in range(2):
            attacker = TestClient(sso_client.app, base_url="https://testserver",
                                  client=(f"2001:db8:bad:{n56:x}{n64:02x}::1", 4000))
            codes += [attacker.get("/auth/login/entra", follow_redirects=False).status_code for _ in range(30)]
    assert codes.count(303) == 240 and codes.count(429) == 300
    s = db()
    assert s.query(models.SsoLoginState).count() == 241
    s.close()
    sso_client.cookies.clear()
    sso_client.cookies.set(LOGIN, victim)
    cb = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303 and session_token(cb)


# ---- pending-login eviction is partitioned by client (Devin #36 follow-up) ----------------------


def test_seventeen_ipv4_addresses_cannot_evict_a_pending_login(sso_client, idp):
    """Devin #36: 17 IPv4 addresses x 30 starts = 510 > 500 used to push out the oldest pending
    login, a real user's. Now the cap evicts from the partition holding the most, i.e. the
    flood's own logins, and the victim still signs in."""
    from fastapi.testclient import TestClient

    from app import models, sso

    _, q = start(sso_client, idp, "entra")
    victim = sso_client.cookies.get(LOGIN)
    codes = []
    for i in range(17):
        attacker = TestClient(sso_client.app, base_url="https://testserver", client=(f"198.51.100.{i + 1}", 4000))
        codes += [attacker.get("/auth/login/entra", follow_redirects=False).status_code for _ in range(30)]
    assert codes.count(303) == 510  # nobody is refused: sign-in stays open
    s = db()
    assert s.query(models.SsoLoginState).count() == sso.MAX_PENDING_LOGINS
    assert s.query(models.SsoLoginState).filter_by(client_bucket=sso._pending_partition("testclient")).count() == 1
    s.close()
    sso_client.cookies.clear()
    sso_client.cookies.set(LOGIN, victim)
    cb = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303 and session_token(cb)


def _partitions(s):
    from app import models

    rows = s.query(models.SsoLoginState).order_by(models.SsoLoginState.created_at).all()
    return [r.client_bucket for r in rows]


def test_the_cap_evicts_from_the_largest_partition_and_ties_go_against_the_requester(sso_client, idp, monkeypatch):
    import itertools

    from app import sso

    monkeypatch.setattr(sso, "MAX_PENDING_LOGINS", 4)
    clock = itertools.count(1_000_000)  # strictly increasing created_at, so "oldest" is exact
    monkeypatch.setattr(sso.time, "time", lambda: float(next(clock)))
    s = db()
    try:
        for p in ("a", "b", "a", "c"):
            sso.start_login(s, "entra", p)
        assert _partitions(s) == ["a", "b", "a", "c"]
        sso.start_login(s, "entra", "c")  # c would tie a at 2: c's own oldest goes
        assert _partitions(s) == ["a", "b", "a", "c"]
        sso.start_login(s, "entra", "d")  # a holds the most: a's oldest goes
        assert _partitions(s) == ["b", "a", "c", "d"]
        sso.start_login(s, "entra", "e")  # everyone holds one: plain oldest-first
        assert _partitions(s) == ["a", "c", "d", "e"]
    finally:
        s.close()


def test_pending_logins_store_a_keyed_hash_of_the_partition_not_the_address():
    import hashlib
    import hmac

    from app import install_key, sso

    key = install_key.derive_key("sso/pending-partition")
    assert sso._pending_partition("198.51.100.7") == hmac.new(key, b"198.51.100.7", hashlib.sha256).hexdigest()
    assert sso._pending_partition("198.51.100.7") == sso._pending_partition("198.51.100.7")  # stable
    assert sso._pending_partition("198.51.100.7") != sso._pending_partition("198.51.100.8")
    assert sso._pending_partition("2001:db8:1:2::/64") == sso._pending_partition("2001:db8:1:ff00::/64")
    assert sso._pending_partition("2001:db8:1:2::/64") == hmac.new(
        key, b"2001:db8:1::/48", hashlib.sha256).hexdigest()
    assert len(sso._pending_partition("testclient")) == 64


def test_the_partition_is_not_the_plain_sha256_of_the_address():
    """Devin #38: an unsalted SHA-256 of an IPv4 address reverses by brute force (2^32 guesses)."""
    from app import sso

    for ip, bucket in (("198.51.100.7", "198.51.100.7"), ("2001:db8:1:2::/64", "2001:db8:1::/48")):
        assert sso._pending_partition(ip) not in (sso._sha256(ip), sso._sha256(bucket))


def test_a_different_install_key_gives_a_different_partition(tmp_path, monkeypatch):
    from app import sso
    from app.config import get_settings

    first = sso._pending_partition("198.51.100.7")
    monkeypatch.setenv("SIGNOPS_INSTALL_KEY_FILE", str(tmp_path / "other.key"))
    get_settings.cache_clear()
    second = sso._pending_partition("198.51.100.7")
    assert second != first
    assert sso._pending_partition("198.51.100.7") == second  # stable under the new key too
    assert (tmp_path / "other.key").stat().st_mode & 0o777 == 0o600


def test_pending_login_cap_holds_under_concurrent_starts(client, monkeypatch):
    """Devin #38: two workers that both count 499 must not both insert (501 rows). start_login
    takes the write lock before counting, so the second waits for the first to commit, then
    counts 500 and evicts. Worker A pauses right after its count while B runs."""
    import threading

    from sqlalchemy import event

    import app.db as dbmod
    from app import models, sso

    monkeypatch.setattr(sso, "MAX_PENDING_LOGINS", 5)
    configure(monkeypatch)
    s = db()
    for p in "abcd":
        sso.start_login(s, "entra", p)
    s.close()
    a_counted, b_counted = threading.Event(), threading.Event()
    a_thread = []

    def pause_after_count(conn, cursor, statement, *args):
        if "count(" not in statement.lower():
            return
        if threading.current_thread() in a_thread:
            a_counted.set()
            b_counted.wait(0.5)  # B must not get to count while A holds the write lock
        else:
            b_counted.set()

    event.listen(dbmod.engine, "after_cursor_execute", pause_after_count)
    errors = []

    def run(partition):
        s = db()
        try:
            sso.start_login(s, "entra", partition)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            s.close()

    try:
        a = threading.Thread(target=run, args=("x",))
        a_thread.append(a)
        a.start()
        assert a_counted.wait(5)
        b = threading.Thread(target=run, args=("y",))
        b.start()
        a.join(10)
        b.join(10)
    finally:
        event.remove(dbmod.engine, "after_cursor_execute", pause_after_count)
    assert not errors
    assert b_counted.is_set()  # B did run, after A committed
    s = db()
    assert s.query(models.SsoLoginState).count() == 5
    s.close()


def test_start_login_takes_the_write_lock_before_reading(client, monkeypatch):
    from sqlalchemy import event

    import app.db as dbmod
    from app import sso

    configure(monkeypatch)
    seen = []
    listener = lambda conn, cursor, statement, *args: seen.append(statement.strip().split()[0].upper())
    event.listen(dbmod.engine, "before_cursor_execute", listener)
    try:
        s = db()
        sso.start_login(s, "entra", "p")
        s.close()
    finally:
        event.remove(dbmod.engine, "before_cursor_execute", listener)
    assert seen[0] == "BEGIN"
    assert seen[1:3] == ["DELETE", "SELECT"]


# ---- admin_guard reflects the auth mode ---------------------------------------------------------


def test_directory_status_reports_the_actual_guard(client, sso_client, idp, monkeypatch):
    configure(monkeypatch, SSO_PROVIDERS=None, SIGNOPS_ADMIN_TOKEN="leftover-admin-token-0123456789abcdef")
    closed = sso_client.get("/api/directory/status")
    assert closed.status_code == 503
    configure(monkeypatch, SIGNOPS_ADMIN_TOKEN="leftover-admin-token-0123456789abcdef")
    assert sign_in(sso_client, idp).status_code == 303
    assert sso_client.get("/api/directory/status").json()["admin_guard"] == "sso"
    configure(monkeypatch, SIGNOPS_ADMIN_TOKEN="leftover-admin-token-0123456789abcdef",
              SSO_ALLOW_ADMIN_TOKEN="true")
    sso_client.cookies.clear()
    refused = sso_client.get("/api/directory/status", headers=LEFTOVER)
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "token_removed"



# ---- IPv6 clients are rate-limited per /64 ---------------------------------------------------------


@pytest.mark.parametrize("host,bucket", [
    ("198.51.100.7", "198.51.100.7"),
    ("2001:db8:1:2::a", "2001:db8:1:2::/64"),
    ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),
    ("2001:DB8:1:2::B", "2001:db8:1:2::/64"),
    ("2001:db8:1:3::a", "2001:db8:1:3::/64"),
    ("fe80::1%eth0", "fe80::/64"),
    ("::ffff:198.51.100.7", "198.51.100.7"),
    ("testclient", "testclient"),
    ("", "unknown"),
])
def test_client_ip_buckets_ipv6_by_64(host, bucket):
    from types import SimpleNamespace

    from app import sso

    assert sso._client_ip(SimpleNamespace(client=SimpleNamespace(host=host))) == bucket
    assert sso._client_ip(SimpleNamespace(client=None)) == "unknown"


def test_one_ipv6_64_cannot_rotate_addresses_to_evict_pending_logins(sso_client, idp, monkeypatch):
    """Devin #33 nit: 20 addresses from one /64 x 30 starts used to overflow the 500 pending logins
    and evict a real user's pending sign-in. Now the whole /64 shares one quota."""
    from fastapi.testclient import TestClient

    from app import models, sso

    monkeypatch.setattr(sso, "MAX_PENDING_LOGINS", 10)
    monkeypatch.setattr(sso, "LOGIN_STARTS_PER_IP", 5)
    _, q = start(sso_client, idp, "entra")  # a real user's pending login
    victim = sso_client.cookies.get(LOGIN)
    codes = []
    for i in range(20):
        attacker = TestClient(sso_client.app, base_url="https://testserver", client=(f"2001:db8:bad:1::{i + 1:x}", 4000))
        for _ in range(5):
            codes.append(attacker.get("/auth/login/entra", follow_redirects=False).status_code)
    assert codes.count(303) == 5 and codes.count(429) == 95
    s = db()
    assert s.query(models.SsoLoginState).count() == 6  # the victim's plus the /64's quota
    s.close()
    assert set(sso._login_starts) >= {"2001:db8:bad:1::/64"}
    other = TestClient(sso_client.app, base_url="https://testserver", client=("2001:db8:bad:2::1", 4000))
    assert other.get("/auth/login/entra", follow_redirects=False).status_code == 303  # next /64 is separate
    sso_client.cookies.clear()
    sso_client.cookies.set(LOGIN, victim)
    cb = sso_client.get("/auth/callback/entra", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert cb.status_code == 303 and session_token(cb)


def test_upgrade_adds_the_partition_column_to_existing_pending_logins(tmp_path, monkeypatch):
    """Existing databases get sso_login_states.client_bucket on startup; logins already pending
    form one legacy partition ("")."""
    import sqlite3

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.db as dbmod

    path = tmp_path / "old.db"
    eng = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(dbmod, "engine", eng)
    monkeypatch.setattr(dbmod, "SessionLocal", sessionmaker(bind=eng, autoflush=False))
    dbmod.init_db()
    con = sqlite3.connect(path)
    con.execute("ALTER TABLE sso_login_states DROP COLUMN client_bucket")
    con.execute("INSERT INTO sso_login_states (state_hash, provider, nonce, code_verifier, browser_hash,"
                " created_at, expires_at) VALUES ('h', 'entra', 'n', 'v', 'b', 1, 2)")
    con.commit()
    con.close()
    dbmod.init_db()
    con = sqlite3.connect(path)
    cols = {r[1]: r for r in con.execute("PRAGMA table_info(sso_login_states)")}
    assert cols["client_bucket"][3] == 1  # NOT NULL, with a server default
    assert con.execute("SELECT client_bucket FROM sso_login_states WHERE state_hash = 'h'").fetchone() == ("",)
    con.close()
    eng.dispose()
