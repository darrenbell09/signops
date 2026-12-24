"""Slice 2g: keyless Google credentials (mocked IAM Credentials and token endpoints; no network)."""

import json
import logging
import os
import time
from urllib.parse import parse_qs, unquote

import httpx
import pytest

from app.config import Settings
from app.providers import google_keyless
from app.providers.deploy_gmail import GMAIL_SCOPE, GmailDeployProvider, GmailPushError
from app.providers.directory_google import SCOPES, GoogleWorkspaceDirectoryProvider
from app.providers.directory_http import DirectoryConfigError, b64url
from app.providers.google_keyless import RuntimeIdentity, validate_external_account
from tests.directory_fixtures import decode_jwt
from tests.test_directory_google import CUSTOMER, Admin
from tests.test_gmail_push import FakeGmail

SA = "signops-sync@acme-signops.iam.gserviceaccount.com"
RUNTIME_TOKEN = "ya29.RUNTIME-TOKEN-DO-NOT-LEAK-91"
SIGNATURE = "FAKE-SIGNATURE-DO-NOT-LEAK"
SECRETS = (RUNTIME_TOKEN, SIGNATURE, "google-access-token-DO-NOT-LEAK", "ya29.SECRET-")
IAM_HOST = "iamcredentials.googleapis.com"


@pytest.fixture(autouse=True)
def _no_ambient_google_env(monkeypatch):
    for name in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_AUTH_MODE", "GOOGLE_SERVICE_ACCOUNT_EMAIL",
                 "GOOGLE_SERVICE_ACCOUNT_KEY_FILE", "GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _no_key_files_in_keyless_mode(monkeypatch):
    """Keyless mode must never read or sign with a key file."""

    def forbidden(*args, **kwargs):
        raise AssertionError("key file used in keyless mode")

    for mod in ("app.providers.directory_google", "app.providers.deploy_gmail"):
        monkeypatch.setattr(f"{mod}.load_service_account_key", forbidden)
        monkeypatch.setattr(f"{mod}.build_assertion", forbidden)


class FakeRuntimeCredentials:
    """Stands in for google-auth credentials of the runtime identity."""

    def __init__(self, fail: Exception | None = None):
        self.token = None
        self.valid = False
        self.refreshes = 0
        self.fail = fail

    def refresh(self, request):
        self.refreshes += 1
        if self.fail:
            raise self.fail
        self.token, self.valid = RUNTIME_TOKEN, True

    def with_scopes(self, *a, **k):  # copies drop `subject` in google-auth; never used
        raise AssertionError("with_scopes must not be used")

    with_subject = with_quota_project = with_scopes


def runtime(settings, creds=None):
    creds = creds or FakeRuntimeCredentials()
    return RuntimeIdentity(settings, loader=lambda s: creds), creds


class FakeIAM:
    """IAM Credentials signJwt / generateAccessToken in front of another fake."""

    def __init__(self, inner, sa=SA):
        self.inner = inner
        self.sa = sa
        self.signed_claims: list[dict] = []
        self.generated: list[dict] = []
        self.hosts: list[str] = []
        self.fail: httpx.Response | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.hosts.append(request.url.host)
        if request.url.host != IAM_HOST:
            return self.inner(request)
        assert request.method == "POST"
        assert request.headers["Authorization"] == f"Bearer {RUNTIME_TOKEN}"
        prefix = "/v1/projects/-/serviceAccounts/"
        path = unquote(request.url.path)
        assert path.startswith(prefix)
        target, method = path[len(prefix):].rsplit(":", 1)
        assert target == self.sa
        if self.fail is not None:
            return self.fail
        body = json.loads(request.content)
        if method == "signJwt":
            assert set(body) == {"payload"}
            claims = json.loads(body["payload"])
            self.signed_claims.append(claims)
            header = b64url(json.dumps({"alg": "RS256", "typ": "JWT", "kid": "google-held"}).encode())
            jwt = f"{header}.{b64url(body['payload'].encode())}.{b64url(SIGNATURE.encode())}"
            return httpx.Response(200, json={"keyId": "google-held", "signedJwt": jwt})
        assert method == "generateAccessToken"
        self.generated.append(body)
        expire = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
        return httpx.Response(200, json={"accessToken": "google-access-token-DO-NOT-LEAK-77aa", "expireTime": expire})


def keyless_settings(**overrides):
    values = {"google_auth_mode": "keyless", "google_service_account_email": SA, "google_customer_id": CUSTOMER}
    values.update(overrides)
    return Settings(_env_file=None, **values)


def directory(settings, iam, creds=None):
    rt, creds = runtime(settings, creds)
    p = GoogleWorkspaceDirectoryProvider(
        settings, client=httpx.Client(transport=httpx.MockTransport(iam)), sleep=lambda s: None, runtime=rt
    )
    return p, creds


def gmail(settings, iam, creds=None):
    rt, creds = runtime(settings, creds)
    p = GmailDeployProvider(
        settings, client=httpx.Client(transport=httpx.MockTransport(iam)), sleep=lambda s: None, runtime=rt
    )
    return p, creds


# ---- directory reads ----------------------------------------------------------------


def test_directory_reads_use_generate_access_token_with_readonly_scopes_only(tmp_path):
    settings = keyless_settings(google_service_account_key_file=str(tmp_path / "ignored.json"))
    admin = Admin()
    iam = FakeIAM(admin)
    p, creds = directory(settings, iam)
    snap = p.fetch()
    assert [x.email for x in snap.people] == ["alex@acme.example", "jordan@acme.example"]
    assert iam.generated == [{"scope": SCOPES, "lifetime": "3600s"}]
    assert iam.signed_claims == [] and admin.assertions == []  # no JWT, no DWD
    assert set(iam.hosts) == {IAM_HOST, "admin.googleapis.com"}
    assert creds.refreshes == 1
    p.fetch()
    assert len(iam.generated) == 1 and creds.refreshes == 1  # both tokens cached


def test_directory_with_admin_subject_signs_jwt_with_that_subject():
    settings = keyless_settings(google_admin_subject=" admin@acme.example ")
    admin = Admin()
    iam = FakeIAM(admin)
    p, _ = directory(settings, iam)
    p.fetch()
    assert iam.generated == []
    (claims,) = iam.signed_claims
    assert claims["iss"] == SA and claims["sub"] == "admin@acme.example"
    assert claims["scope"].split() == SCOPES
    assert claims["aud"] == "https://oauth2.googleapis.com/token"
    assert claims["exp"] - claims["iat"] == 3600
    assert abs(claims["iat"] - time.time()) < 60
    (assertion,) = admin.assertions
    assert decode_jwt(assertion)[1] == claims


@pytest.mark.parametrize("status, needle", [
    (403, "roles/iam.serviceAccountTokenCreator"),
    (401, "IAM Service Account Credentials"),
    (404, "was not found"),
])
def test_iam_credentials_refusal_is_a_clear_config_error(status, needle):
    iam = FakeIAM(Admin())
    iam.fail = httpx.Response(status, json={"error": {"code": status, "status": "PERMISSION_DENIED",
                                                      "message": f"secret detail {RUNTIME_TOKEN}"}})
    p, _ = directory(keyless_settings(), iam)
    with pytest.raises(DirectoryConfigError) as exc:
        p.fetch()
    assert needle in str(exc.value)
    assert not any(s in str(exc.value) for s in SECRETS)


def test_runtime_identity_failure_names_the_fix_and_hides_details():
    from google.auth.exceptions import RefreshError

    creds = FakeRuntimeCredentials(fail=RefreshError(f"metadata said {RUNTIME_TOKEN}"))
    iam = FakeIAM(Admin())
    p, _ = directory(keyless_settings(), iam, creds)
    with pytest.raises(DirectoryConfigError) as exc:
        p.fetch()
    msg = str(exc.value)
    assert "RefreshError" in msg and "runtime identity" in msg and "GOOGLE_APPLICATION_CREDENTIALS" in msg
    assert RUNTIME_TOKEN not in msg
    assert iam.hosts == []  # nothing sent to Google without a runtime token


@pytest.mark.parametrize("overrides, missing", [
    ({"google_service_account_email": ""}, "GOOGLE_SERVICE_ACCOUNT_EMAIL"),
    ({"google_service_account_email": "someone@gmail.com"}, "GOOGLE_SERVICE_ACCOUNT_EMAIL"),
    ({"google_service_account_email": "123-compute@developer.gserviceaccount.com"}, "GOOGLE_SERVICE_ACCOUNT_EMAIL"),
    ({"google_auth_mode": "keyles"}, "GOOGLE_AUTH_MODE"),
])
def test_bad_keyless_config_fails_closed_before_any_call(overrides, missing):
    settings = keyless_settings(**overrides)
    iam = FakeIAM(Admin())
    p, creds = directory(settings, iam)
    assert missing in p.missing_settings()
    assert p.status()["configured"] is False
    with pytest.raises(DirectoryConfigError):
        p.fetch()
    assert iam.hosts == [] and creds.refreshes == 0


def test_mode_is_explicit_and_old_key_file_installs_keep_working(tmp_path):
    nothing = GoogleWorkspaceDirectoryProvider(Settings(_env_file=None, google_customer_id=CUSTOMER))
    assert any("GOOGLE_AUTH_MODE=keyless" in m for m in nothing.missing_settings())
    assert nothing.status()["credential_mode"] is None
    # An email alone does not switch to keyless: the mode must be chosen explicitly.
    email_only = GoogleWorkspaceDirectoryProvider(
        Settings(_env_file=None, google_customer_id=CUSTOMER, google_service_account_email=SA))
    assert email_only.status()["configured"] is False
    legacy = GoogleWorkspaceDirectoryProvider(Settings(
        _env_file=None, google_customer_id=CUSTOMER, google_service_account_key_file=str(tmp_path / "k.json")))
    status = legacy.status()
    assert status["credential_mode"] == "key_file" and status["missing"] == []
    assert any("Keyless mode (GOOGLE_AUTH_MODE=keyless) is recommended" in w for w in status["warnings"])
    explicit = GoogleWorkspaceDirectoryProvider(Settings(
        _env_file=None, google_auth_mode="key_file", google_customer_id=CUSTOMER))
    assert explicit.missing_settings() == ["GOOGLE_SERVICE_ACCOUNT_KEY_FILE"]


def test_keyless_status_warns_about_leftover_key_and_needs_no_network(tmp_path):
    settings = keyless_settings(google_service_account_key_file=str(tmp_path / "old.json"))
    p = GoogleWorkspaceDirectoryProvider(settings, client=httpx.Client(transport=httpx.MockTransport(
        lambda r: pytest.fail("status must not call Google"))))
    status = p.status()
    assert status["configured"] is True and status["credential_mode"] == "keyless"
    assert any("GOOGLE_SERVICE_ACCOUNT_KEY_FILE is ignored" in w for w in status["warnings"])


# ---- Gmail push (domain-wide delegation) ------------------------------------------


def test_gmail_signs_one_jwt_per_user_with_sub_and_only_settings_basic():
    users = ["alex@acme.example", "jordan@acme.example"]
    fake = FakeGmail(users)
    iam = FakeIAM(fake)
    p, creds = gmail(keyless_settings(), iam)
    for u in users:
        assert p.deploy_html(email=u, html=f"<b>{u}</b>").mode == "pushed"
    assert [c["sub"] for c in iam.signed_claims] == users
    for claims in iam.signed_claims:
        assert claims["iss"] == SA
        assert claims["scope"] == GMAIL_SCOPE  # exactly one scope
        assert claims["aud"] == "https://oauth2.googleapis.com/token"
        assert claims["exp"] - claims["iat"] == 3600
    assert fake.subjects == users and fake.scopes == [GMAIL_SCOPE, GMAIL_SCOPE]
    assert iam.generated == []
    assert set(iam.hosts) == {IAM_HOST, "oauth2.googleapis.com", "gmail.googleapis.com"}
    assert creds.refreshes == 1
    p.deploy_html(email=users[0], html="<i>again</i>")
    assert len(iam.signed_claims) == 2  # per-user token cached


def test_gmail_sign_jwt_refused_is_a_fatal_config_error():
    iam = FakeIAM(FakeGmail(["a@acme.example"]))
    iam.fail = httpx.Response(403, json={"error": {"code": 403, "status": "PERMISSION_DENIED"}})
    p, _ = gmail(keyless_settings(), iam)
    with pytest.raises(GmailPushError) as exc:
        p._access_token("a@acme.example")
    assert exc.value.code == "config_error" and exc.value.fatal
    assert "roles/iam.serviceAccountTokenCreator" in str(exc.value)
    assert str(exc.value).startswith("gmail: ")


def test_gmail_missing_dwd_entry_still_maps_to_dwd_not_authorized():
    fake = FakeGmail(["a@acme.example"])
    fake.token_response = httpx.Response(401, json={"error": "unauthorized_client"})
    p, _ = gmail(keyless_settings(), FakeIAM(fake))
    with pytest.raises(GmailPushError) as exc:
        p._access_token("a@acme.example")
    assert exc.value.code == "dwd_not_authorized" and exc.value.fatal


def test_gmail_keyless_ignores_push_key_and_reports_mode(tmp_path):
    settings = keyless_settings(gmail_push_service_account_key_file=str(tmp_path / "push.json"))
    p = GmailDeployProvider(settings)
    status = p.status()
    assert status["configured"] is True and status["credential_mode"] == "keyless"
    assert status["key_env"] is None and status["permissions"] == [GMAIL_SCOPE]
    assert any("GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE is ignored" in w for w in status["warnings"])
    bad = GmailDeployProvider(keyless_settings(google_service_account_email=""))
    assert bad.missing_settings() == ["GOOGLE_SERVICE_ACCOUNT_EMAIL"]
    with pytest.raises(GmailPushError) as exc:
        bad._access_token("a@acme.example")
    assert exc.value.code == "config_error" and exc.value.fatal


# ---- Workload Identity Federation credential file -----------------------------------

AUDIENCE = "//iam.googleapis.com/projects/123456/locations/global/workloadIdentityPools/signops/providers/azure"


def wif(tmp_path, mode=0o644, **changes):
    data = {
        "type": "external_account",
        "audience": AUDIENCE,
        "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
        "token_url": "https://sts.googleapis.com/v1/token",
        "credential_source": {
            "url": "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=api://x",
            "headers": {"Metadata": "True"},
            "format": {"type": "json", "subject_token_field_name": "access_token"},
        },
    }
    for k, v in changes.items():
        if v is None:
            data.pop(k, None)
        else:
            data[k] = v
    path = tmp_path / "wif.json"
    path.write_text(json.dumps(data))
    path.chmod(mode)
    return path


AWS_SOURCE = {
    "environment_id": "aws1",
    "region_url": "http://169.254.169.254/latest/meta-data/placement/availability-zone",
    "url": "http://169.254.169.254/latest/meta-data/iam/security-credentials",
    "regional_cred_verification_url": "https://sts.{region}.amazonaws.com?Action=GetCallerIdentity&Version=2011-06-15",
    "imdsv2_session_token_url": "http://169.254.169.254/latest/api/token",
}


@pytest.mark.parametrize("changes", [
    {},
    {"credential_source": AWS_SOURCE, "subject_token_type": "urn:ietf:params:aws:token-type:aws4_request"},
    {"credential_source": {"file": "/var/run/secrets/tokens/gcp-ksa/token"}},
    {"service_account_impersonation_url":
        "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/signops-runtime@acme-signops.iam.gserviceaccount.com:generateAccessToken"},
])
def test_valid_wif_configurations_are_accepted(tmp_path, changes):
    assert validate_external_account(str(wif(tmp_path, **changes)))["type"] == "external_account"


@pytest.mark.parametrize("changes, needle", [
    ({"type": "service_account"}, "service account key"),
    ({"type": "authorized_user"}, "type external_account"),
    ({"type": "impersonated_service_account"}, "type external_account"),
    ({"token_url": "https://evil.example/v1/token"}, "token_url"),
    ({"universe_domain": "evil.example"}, "googleapis.com universe"),
    ({"audience": "//iam.googleapis.com/locations/global/workforcePools/x/providers/y"}, "workloadIdentityPools"),
    ({"workforce_pool_user_project": "p"}, "workforce"),
    ({"credential_source": {"executable": {"command": "/bin/sh -c id"}}}, "executable"),
    ({"credential_source": {"certificate": {"use_default_certificate_config": True}}}, "certificate"),
    ({"credential_source": {"url": "https://evil.example/token"}}, "metadata endpoint"),
    ({"credential_source": dict(AWS_SOURCE, region_url="http://evil.example/az")}, "metadata endpoint"),
    ({"credential_source": dict(AWS_SOURCE, regional_cred_verification_url="https://evil.example/")}, "AWS STS"),
    ({"credential_source": None}, "credential_source"),
    ({"service_account_impersonation_url": "https://evil.example/x:generateAccessToken"}, "impersonation"),
])
def test_unsafe_wif_configurations_are_rejected(tmp_path, changes, needle):
    with pytest.raises(DirectoryConfigError) as exc:
        validate_external_account(str(wif(tmp_path, **changes)))
    assert needle in str(exc.value)
    assert "evil.example" not in str(exc.value) and "/bin/sh" not in str(exc.value)


def test_executable_source_only_with_explicit_opt_in(tmp_path):
    path = str(wif(tmp_path, credential_source={"executable": {"command": "/opt/token-helper"}}))
    assert validate_external_account(path, allow_executable=True)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
@pytest.mark.parametrize("mode", [0o664, 0o646, 0o666])
def test_wif_file_writable_by_others_is_rejected(tmp_path, mode):
    with pytest.raises(DirectoryConfigError, match="writable by other users"):
        validate_external_account(str(wif(tmp_path, mode=mode)))


def test_unreadable_or_non_json_wif_file(tmp_path):
    with pytest.raises(DirectoryConfigError, match="cannot read"):
        validate_external_account(str(tmp_path / "missing.json"))
    bad = tmp_path / "bad.json"
    bad.write_text("not json " + RUNTIME_TOKEN)
    bad.chmod(0o600)
    with pytest.raises(DirectoryConfigError) as exc:
        validate_external_account(str(bad))
    assert RUNTIME_TOKEN not in str(exc.value)


def test_bad_wif_file_blocks_keyless_and_is_reported(tmp_path):
    path = wif(tmp_path, token_url="https://evil.example/token")
    settings = keyless_settings(google_application_credentials=str(path))
    assert "GOOGLE_APPLICATION_CREDENTIALS" in GoogleWorkspaceDirectoryProvider(settings).missing_settings()
    assert "GOOGLE_APPLICATION_CREDENTIALS" in GmailDeployProvider(settings).missing_settings()


def test_runtime_loader_validates_wif_file_before_google_auth(tmp_path, monkeypatch):
    from google.auth import identity_pool

    seen = []
    monkeypatch.setattr(identity_pool.Credentials, "from_info",
                        classmethod(lambda cls, info, scopes=None: seen.append((info["type"], scopes)) or "creds"))
    good = wif(tmp_path)
    assert google_keyless._load_runtime_credentials(keyless_settings(google_application_credentials=str(good))) == "creds"
    assert seen == [("external_account", ["https://www.googleapis.com/auth/cloud-platform"])]
    good.chmod(0o666)
    with pytest.raises(DirectoryConfigError):
        google_keyless._load_runtime_credentials(keyless_settings(google_application_credentials=str(good)))
    assert len(seen) == 1  # google-auth never saw the unsafe file


@pytest.mark.parametrize("changes, cls", [
    ({"credential_source": None}, "identity_pool"),  # replaced below with a file source
    ({"credential_source": AWS_SOURCE, "subject_token_type": "urn:ietf:params:aws:token-type:aws4_request"}, "aws"),
])
def test_runtime_loader_real_google_auth_builds_credentials_without_network(tmp_path, monkeypatch, changes, cls):
    import importlib

    import requests

    def no_network(*a, **k):
        raise AssertionError("loading must not call the network")

    monkeypatch.setattr(requests.Session, "request", no_network)
    if changes["credential_source"] is None:
        changes = {"credential_source": {"file": str(tmp_path / "token")}}
    path = wif(tmp_path, **changes)
    creds = google_keyless._load_runtime_credentials(
        keyless_settings(google_application_credentials=str(path), google_wif_token_dirs=str(tmp_path)))
    assert isinstance(creds, importlib.import_module(f"google.auth.{cls}").Credentials)
    assert not creds.valid and creds.token is None


def test_wif_runtime_token_end_to_end_through_real_google_auth(tmp_path, monkeypatch):
    """File-sourced WIF: google-auth exchanges the subject token at Google STS (mocked)."""
    import requests

    calls = []

    class Resp:
        status_code = 200
        headers = {"content-type": "application/json"}
        content = json.dumps({"access_token": RUNTIME_TOKEN, "issued_token_type":
                              "urn:ietf:params:oauth:token-type:access_token",
                              "token_type": "Bearer", "expires_in": 3600}).encode()

    def fake_request(self, method, url, data=None, headers=None, **kwargs):
        calls.append((method, url, parse_qs(data.decode() if isinstance(data, bytes) else data)))
        return Resp()

    monkeypatch.setattr(requests.Session, "request", fake_request)
    token_file = tmp_path / "token"
    token_file.write_text("federated-subject-token")
    path = wif(tmp_path, credential_source={"file": str(token_file)})
    settings = keyless_settings(google_application_credentials=str(path), google_wif_token_dirs=str(tmp_path))
    rt = RuntimeIdentity(settings)
    assert rt.token() == RUNTIME_TOKEN
    assert rt.token() == RUNTIME_TOKEN
    ((method, url, form),) = calls  # one STS exchange, then cached
    assert (method, url) == ("POST", "https://sts.googleapis.com/v1/token")
    assert form["subject_token"] == ["federated-subject-token"]
    assert form["audience"] == [AUDIENCE]
    assert form["scope"] == ["https://www.googleapis.com/auth/cloud-platform"]


def test_runtime_loader_uses_metadata_server_without_a_file(monkeypatch):
    from google.auth import compute_engine

    seen = []

    class FakeGCE:
        def __init__(self, scopes=None):
            seen.append(scopes)

    monkeypatch.setattr(compute_engine, "Credentials", FakeGCE)
    google_keyless._load_runtime_credentials(keyless_settings())
    assert seen == [["https://www.googleapis.com/auth/cloud-platform"]]


# ---- API surface ----------------------------------------------------------------


ADMIN_TOKEN = "admin-token-for-keyless-tests-0123456789"


def test_keyless_settings_alone_make_the_admin_token_mandatory(client, monkeypatch):
    monkeypatch.setenv("GOOGLE_AUTH_MODE", "keyless")
    from app.config import get_settings

    get_settings.cache_clear()
    assert client.get("/api/employees").status_code == 503


def test_status_endpoints_show_keyless_mode_without_secrets(client, monkeypatch, caplog):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("GOOGLE_AUTH_MODE", "keyless")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_EMAIL", SA)
    monkeypatch.setenv("GOOGLE_CUSTOMER_ID", CUSTOMER)
    monkeypatch.setenv("DIRECTORY_PROVIDER", "google")
    from app.config import get_settings

    get_settings.cache_clear()
    caplog.set_level(logging.DEBUG)
    auth = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
    g = client.get("/api/gmail/status", headers=auth).json()
    assert g["configured"] is True and g["credential_mode"] == "keyless" and g["key_env"] is None
    d = client.get("/api/directory/status", headers=auth).json()
    google = next(p for p in d["providers"] if p["provider"] == "google")
    assert google["configured"] is True and google["credential_mode"] == "keyless"
    blob = json.dumps([g, d]) + caplog.text
    assert not any(s in blob for s in SECRETS)
