"""Slice 2g review hardening (Devin nice-to-haves 1-8). Each test fails on 5bb90993."""

import json
import os
import threading
import time
from datetime import datetime, timezone

import httpx
import pytest

from app.config import Settings
from app.providers import google_keyless
from app.providers.deploy_gmail import GmailDeployProvider, GmailPushError
from app.providers.directory_http import DirectoryConfigError
from app.providers.google_keyless import RuntimeIdentity, keyless_problems, validate_external_account
from tests.test_google_keyless import AUDIENCE, SA, FakeIAM, FakeRuntimeCredentials, wif

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX files")
OTHER_SA = "signops-runtime@acme-signops.iam.gserviceaccount.com"
IMPERSONATE = "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{}:generateAccessToken"


@pytest.fixture(autouse=True)
def _no_ambient_google_env(monkeypatch):
    for name in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_AUTH_MODE", "GOOGLE_SERVICE_ACCOUNT_EMAIL",
                 "GOOGLE_SERVICE_ACCOUNT_KEY_FILE", "GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE",
                 "GOOGLE_WIF_TOKEN_DIRS"):
        monkeypatch.delenv(name, raising=False)


def settings_for(path=None, **overrides):
    values = {"google_auth_mode": "keyless", "google_service_account_email": SA,
              "google_customer_id": "C01abc23d"}
    if path is not None:
        values["google_application_credentials"] = str(path)
    values.update(overrides)
    return Settings(_env_file=None, **values)


def finishes(fn, seconds=10):
    """Run fn in a thread; return its exception (or None). Fails if it hangs."""
    box = {}

    def run():
        try:
            fn()
            box["exc"] = None
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            box["exc"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    assert "exc" in box, "validation hung"
    return box["exc"]


# ---- 1. one safe open: no stat/read race, no special files, no symlinks -------------------


@posix_only
def test_file_swapped_after_the_check_is_never_used(tmp_path, monkeypatch):
    path = wif(tmp_path)
    evil = dict(json.loads(path.read_text()), audience=AUDIENCE.replace("providers/azure", "providers/evil"))
    real_stat = os.stat

    def stat_then_swap(p, *args, **kwargs):
        result = real_stat(p, *args, **kwargs)
        if os.fspath(p) == str(path):  # attacker swaps in a 0666 file right after a stat
            swapped = tmp_path / "swap.json"
            swapped.write_text(json.dumps(evil))
            swapped.chmod(0o666)
            os.replace(swapped, path)
        return result

    monkeypatch.setattr(os, "stat", stat_then_swap)
    try:
        data = validate_external_account(str(path))
    except DirectoryConfigError:
        return  # refused: fine
    assert data["audience"] == AUDIENCE  # never the swapped-in content


@posix_only
def test_dev_zero_is_refused_without_reading_it():
    exc = finishes(lambda: validate_external_account("/dev/zero"))
    assert isinstance(exc, DirectoryConfigError) and "regular file" in str(exc)


@posix_only
def test_fifo_is_refused_and_cannot_hang_the_check(tmp_path):
    fifo = tmp_path / "wif.fifo"
    os.mkfifo(fifo, 0o644)
    exc = finishes(lambda: validate_external_account(str(fifo)))
    assert isinstance(exc, DirectoryConfigError) and "regular file" in str(exc)


@posix_only
def test_symlinked_config_is_refused(tmp_path):
    target = wif(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(target)
    with pytest.raises(DirectoryConfigError, match="must not be a symlink"):
        validate_external_account(str(link))


def test_config_larger_than_64kb_is_refused(tmp_path):
    path = wif(tmp_path)
    path.write_text(path.read_text() + " " * (64 * 1024))
    path.chmod(0o644)
    with pytest.raises(DirectoryConfigError, match="64 KB"):
        validate_external_account(str(path))


# ---- 2. credential_source.file: allowlisted directories, never SignOps' own secrets -------


def test_token_file_outside_allowed_dirs_is_refused(tmp_path):
    path = wif(tmp_path, credential_source={"file": "/etc/shadow"})
    with pytest.raises(DirectoryConfigError, match="GOOGLE_WIF_TOKEN_DIRS"):
        validate_external_account(str(path))


def test_token_file_may_not_be_the_signops_key_file_even_inside_an_allowed_dir(tmp_path):
    key = tmp_path / "sa-key.json"
    key.write_text("{}")
    path = wif(tmp_path, credential_source={"file": str(key)})
    s = settings_for(path, google_wif_token_dirs=str(tmp_path), google_service_account_key_file=str(key))
    assert any("SignOps secret or configuration file" in p for p in keyless_problems(s))


@pytest.mark.parametrize("name", [".env", "wif.json"])
def test_token_file_may_not_be_dotenv_or_the_wif_config_itself(tmp_path, name):
    target = tmp_path / name
    path = wif(tmp_path, credential_source={"file": str(target)})
    if name == ".env":
        target.write_text("SIGNOPS_ADMIN_TOKEN=x")
    s = settings_for(path, google_wif_token_dirs=str(tmp_path))
    assert any("SignOps secret or configuration file" in p for p in keyless_problems(s))


def test_symlink_in_an_allowed_dir_pointing_outside_is_refused(tmp_path):
    allowed = tmp_path / "tokens"
    allowed.mkdir()
    (allowed / "token").symlink_to("/etc/passwd")
    path = wif(tmp_path, credential_source={"file": str(allowed / "token")})
    s = settings_for(path, google_wif_token_dirs=str(allowed))
    assert any("GOOGLE_WIF_TOKEN_DIRS" in p for p in keyless_problems(s))


def test_token_file_in_an_allowed_dir_is_accepted(tmp_path):
    allowed = tmp_path / "tokens"
    allowed.mkdir()
    path = wif(tmp_path, credential_source={"file": str(allowed / "token")})
    assert keyless_problems(settings_for(path, google_wif_token_dirs=str(allowed))) == []


@posix_only
def test_token_file_is_read_with_the_same_safe_open_at_refresh(tmp_path, monkeypatch):
    import requests

    monkeypatch.setattr(requests.Session, "request", lambda *a, **k: pytest.fail("no STS call expected"))
    allowed = tmp_path / "tokens"
    allowed.mkdir()
    token = allowed / "token"
    token.write_text("federated-subject-token")
    token.chmod(0o666)  # writable by anyone: must not be trusted
    path = wif(tmp_path, credential_source={"file": str(token)})
    rt = RuntimeIdentity(settings_for(path, google_wif_token_dirs=str(allowed)))
    with pytest.raises(DirectoryConfigError, match="writable by other users"):
        rt.token()


# ---- 3. impersonation target: strict address, never signops-sync itself -----------------


def test_impersonation_target_must_be_a_valid_service_account(tmp_path):
    ok = wif(tmp_path, service_account_impersonation_url=IMPERSONATE.format(OTHER_SA))
    assert keyless_problems(settings_for(ok)) == []


@pytest.mark.parametrize("target", [
    "signops-runtime%2F..%2Fx@acme-signops.iam.gserviceaccount.com",
    "signops-runtime\\x@acme-signops.iam.gserviceaccount.com",
    "signops runtime@acme-signops.iam.gserviceaccount.com",
    "signops-runtime@acme-signops.iam.gserviceaccount.com ",
    "not-an-email",
    "Signops-Runtime@acme-signops.iam.gserviceaccount.com",
])
def test_impersonation_target_with_odd_characters_is_refused(tmp_path, target):
    path = wif(tmp_path, service_account_impersonation_url=IMPERSONATE.format(target))
    with pytest.raises(DirectoryConfigError, match="service_account_impersonation_url"):
        validate_external_account(str(path))


def test_runtime_may_not_impersonate_signops_sync_itself(tmp_path):
    path = wif(tmp_path, service_account_impersonation_url=IMPERSONATE.format(SA))
    assert any("different service account" in p for p in keyless_problems(settings_for(path)))


# ---- 4. only known keys ---------------------------------------------------------------


@pytest.mark.parametrize("changes", [
    {"client_secret": "s3cr3t"},
    {"client_id": "x"},
    {"foo": 1},
    {"service_account_impersonation": {"token_lifetime_seconds": 600, "delegates": ["x"]}},
])
def test_unknown_top_level_keys_are_refused(tmp_path, changes):
    with pytest.raises(DirectoryConfigError, match="unsupported") as exc:
        validate_external_account(str(wif(tmp_path, **changes)))
    assert "s3cr3t" not in str(exc.value)


@pytest.mark.parametrize("source", [
    {"file": "/var/run/secrets/tokens/t", "foo": 1},
    {"file": "/var/run/secrets/tokens/t", "format": {"type": "json", "subject_token_field_name": "t", "x": 1}},
    {"url": "http://169.254.169.254/token", "client_secret": "s"},
])
def test_unknown_credential_source_keys_are_refused(tmp_path, source):
    with pytest.raises(DirectoryConfigError, match="unsupported"):
        validate_external_account(str(wif(tmp_path, credential_source=source)))


# ---- 5. anchored audience ---------------------------------------------------------------


@pytest.mark.parametrize("audience", [
    "//iam.googleapis.com/projects/123/../../evil/workloadIdentityPools/p/providers/x",
    "//iam.googleapis.com/projects/123/locations/global/workloadIdentityPools/p/providers/x/../y",
    "//iam.googleapis.com/projects/abc/locations/global/workloadIdentityPools/p/providers/x",
    "//iam.googleapis.com/projects/123/locations/global/workloadIdentityPools/p/providers/x?y",
    "//iam.googleapis.com/projects/123/locations/global/workloadIdentityPools//providers/x",
    "//iam.googleapis.com/projects/123/locations/global/workloadIdentityPools/pool1/providers/prov1#x",
    "//iam.googleapis.com/projects/123/locations/global/workloadIdentityPools/pool1/providers/prov1\n",
])
def test_audience_must_match_the_anchored_pattern(tmp_path, audience):
    with pytest.raises(DirectoryConfigError, match="audience"):
        validate_external_account(str(wif(tmp_path, audience=audience)))


# ---- 6. iat 30 s in the past, exp = iat + 3600 --------------------------------------------


def test_well_formed_audience_is_accepted(tmp_path):
    aud = "//iam.googleapis.com/projects/123456/locations/global/workloadIdentityPools/signops-pool/providers/aks-1"
    assert validate_external_account(str(wif(tmp_path, audience=aud)))["audience"] == aud


def test_jwt_iat_allows_clock_skew_and_exp_is_one_hour_after_iat():
    claims = google_keyless.jwt_claims(SA, ["s"], "a@acme.example", now=1_000_000)
    assert claims["iat"] == 1_000_000 - 30
    assert claims["exp"] == claims["iat"] + 3600


# ---- 7. Gmail subject must be a real address -------------------------------------------


@pytest.mark.parametrize("user", ["", "no-at-sign", "a b@acme.example", "a@", "@acme.example", "a@acme.example\n"])
def test_gmail_refuses_empty_or_malformed_user_before_signing(user):
    from tests.test_gmail_push import FakeGmail

    s = settings_for()
    iam = FakeIAM(FakeGmail(["a@acme.example"]))
    rt = RuntimeIdentity(s, loader=lambda _: FakeRuntimeCredentials())
    p = GmailDeployProvider(s, client=httpx.Client(transport=httpx.MockTransport(iam)), sleep=lambda _: None, runtime=rt)
    with pytest.raises(GmailPushError) as exc:
        p._access_token(user)
    assert exc.value.code == "invalid_user" and not exc.value.fatal
    assert iam.hosts == []  # nothing signed, nothing sent


def test_gmail_key_file_mode_also_refuses_an_empty_user(tmp_path):
    s = Settings(_env_file=None, google_auth_mode="key_file",
                 gmail_push_service_account_key_file=str(tmp_path / "missing.json"))
    p = GmailDeployProvider(s, client=httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("no call"))))
    with pytest.raises(GmailPushError) as exc:
        p._access_token("")
    assert exc.value.code == "invalid_user"


def test_jwt_claims_never_drops_an_empty_subject():
    with pytest.raises(DirectoryConfigError):
        google_keyless.jwt_claims(SA, ["s"], "")
    assert "sub" not in google_keyless.jwt_claims(SA, ["s"], None)


# ---- 8. expireTime without a zone is UTC ---------------------------------------------------


def test_expire_time_without_timezone_is_read_as_utc(monkeypatch):
    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    try:
        naive = datetime.fromtimestamp(time.time() + 600, timezone.utc).replace(tzinfo=None).isoformat()

        def send(method, url, **kwargs):
            return httpx.Response(200, json={"accessToken": "t", "expireTime": naive})

        rt = RuntimeIdentity(settings_for(), loader=lambda _: FakeRuntimeCredentials())
        _, seconds = google_keyless.generate_access_token(send, rt, SA, ["s"], "google")
        assert 590 <= seconds <= 600
    finally:
        monkeypatch.undo()
        time.tzset()
