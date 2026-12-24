"""scripts/keyless_live_check.py: the GitHub Actions live keyless directory-sync check.

Offline: GitHub OIDC and Google are mocked. Checks that the WIF configuration it writes is one
SignOps' keyless code accepts, that only counts and PASS/FAIL are printed (never user data or
tokens), and that it refuses anything but keyless, read-only, no-DWD directory reads.
"""

import importlib.util
import io
import json
import os
import stat
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.providers.base import DirectoryGroup, DirectoryPerson, DirectorySnapshot
from app.providers.directory_http import DirectoryAuthError, DirectoryConfigError
from app.providers.google_keyless import _load_runtime_credentials, validate_external_account

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("keyless_live_check", ROOT / "scripts" / "keyless_live_check.py")
live = importlib.util.module_from_spec(_spec)
sys.modules["keyless_live_check"] = live
_spec.loader.exec_module(live)

AUDIENCE = (
    "//iam.googleapis.com/projects/123456/locations/global/"
    "workloadIdentityPools/signops-github/providers/signops-gha"
)
SA = "signops-sync@signops-test.iam.gserviceaccount.com"
CUSTOMER = "C0testcust1"
OIDC = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJyZXBvOmEvYiJ9.SIGNATURE-DO-NOT-LEAK"
BEARER = "GITHUB-REQUEST-TOKEN-DO-NOT-LEAK"
PEOPLE = [
    DirectoryPerson(email="ada.secret@example.test", first_name="Ada", last_name="Lovelace-Secret",
                    job_title="Analyst", department="Research", external_id="g-uid-1"),
    DirectoryPerson(email="grace.secret@example.test", first_name="Grace", last_name="Hopper-Secret",
                    external_id="g-uid-2"),
]
GROUPS = [
    DirectoryGroup(external_id="grp-1", name="Secret Group Name", email="team.secret@example.test",
                   member_external_ids=["g-uid-1"]),
    DirectoryGroup(external_id="/Sales", name="Secret OU", kind="orgunit", member_external_ids=["g-uid-2"]),
]
USER_DATA = ("ada.secret", "grace.secret", "Lovelace-Secret", "Hopper-Secret", "Secret Group",
             "Secret OU", "team.secret", "g-uid-", "example.test")


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeProvider:
    name = "google"

    def __init__(self, snapshot=None, error=None, missing=()):
        self.snapshot, self.error, self.missing = snapshot, error, list(missing)

    def status(self):
        return {"missing": self.missing}

    def fetch(self):
        if self.error:
            raise self.error
        return self.snapshot


@pytest.fixture()
def db(tmp_path, monkeypatch):
    import app.db as dbmod

    url = f"sqlite:///{tmp_path / 'live.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = create_engine(url, connect_args={"check_same_thread": False})
    monkeypatch.setattr(dbmod, "engine", engine)
    monkeypatch.setattr(dbmod, "SessionLocal", sessionmaker(bind=engine, autoflush=False, autocommit=False))
    return dbmod


@pytest.fixture()
def wif(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir(mode=0o700)
    config, token_dir = live.write_wif_config(work, AUDIENCE, OIDC)
    monkeypatch.setenv("GOOGLE_AUTH_MODE", "keyless")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_EMAIL", SA)
    monkeypatch.setenv("GOOGLE_CUSTOMER_ID", CUSTOMER)
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(config))
    monkeypatch.setenv("GOOGLE_WIF_TOKEN_DIRS", str(token_dir))
    get_settings.cache_clear()
    return config, token_dir


def _run(provider):
    lines = []
    code = live.run_check(out=lines.append, provider=provider)
    return code, "\n".join(lines)


# ---- GitHub OIDC token ---------------------------------------------------------------------


def test_fetches_the_oidc_token_for_the_wif_audience_without_printing_it(capsys):
    seen = {}

    def opener(request, timeout):
        seen["url"], seen["auth"], seen["timeout"] = request.full_url, request.get_header("Authorization"), timeout
        return FakeResponse(json.dumps({"count": 1, "value": OIDC}).encode())

    env = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.example/idtoken?api-version=2.0",
           "ACTIONS_ID_TOKEN_REQUEST_TOKEN": BEARER}
    token = live.fetch_github_oidc_token(live.oidc_audience(AUDIENCE), env=env, opener=opener)
    assert token == OIDC
    assert seen["url"].startswith("https://token.actions.example/idtoken?api-version=2.0&audience=")
    assert "audience=https%3A%2F%2Fiam.googleapis.com%2Fprojects%2F123456%2F" in seen["url"]
    assert seen["auth"] == f"bearer {BEARER}"
    out = capsys.readouterr()
    assert OIDC not in out.out + out.err and BEARER not in out.out + out.err


def test_oidc_url_without_query_gets_a_question_mark():
    seen = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        return FakeResponse(json.dumps({"value": OIDC}).encode())

    env = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.example/idtoken",
           "ACTIONS_ID_TOKEN_REQUEST_TOKEN": BEARER}
    live.fetch_github_oidc_token("https:" + AUDIENCE, env=env, opener=opener)
    assert seen["url"].startswith("https://token.actions.example/idtoken?audience=")


@pytest.mark.parametrize("env, message", [
    ({}, "id-token: write"),
    ({"ACTIONS_ID_TOKEN_REQUEST_URL": "http://plain.example/x", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": BEARER}, "not https"),
])
def test_oidc_refuses_missing_or_plain_http(env, message):
    with pytest.raises(live.CheckFailed, match=message):
        live.fetch_github_oidc_token("aud", env=env, opener=lambda *a, **k: pytest.fail("no request"))


@pytest.mark.parametrize("body", [b"{}", b"not json", json.dumps({"value": "no-dots"}).encode(), b"x" * 70000])
def test_oidc_refuses_a_response_without_a_token(body):
    env = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://t.example/x", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": BEARER}
    with pytest.raises(live.CheckFailed, match="no OIDC token"):
        live.fetch_github_oidc_token("aud", env=env, opener=lambda *a, **k: FakeResponse(body))


def test_oidc_error_reports_the_type_only():
    def opener(request, timeout):
        raise OSError(f"boom {BEARER} {request.full_url}")

    env = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://t.example/x", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": BEARER}
    with pytest.raises(live.CheckFailed) as info:
        live.fetch_github_oidc_token("aud", env=env, opener=opener)
    assert str(info.value) == "could not get a GitHub OIDC token (OSError)"


# ---- WIF credential configuration ----------------------------------------------------------


def test_written_config_is_accepted_by_signops_keyless_code(wif):
    config, token_dir = wif
    settings = get_settings()
    info = validate_external_account(str(config), False, settings=settings)
    assert info["type"] == "external_account"
    assert info["token_url"] == "https://sts.googleapis.com/v1/token"
    assert info["audience"] == AUDIENCE
    assert info["subject_token_type"] == "urn:ietf:params:oauth:token-type:jwt"
    assert "service_account_impersonation_url" not in info  # SignOps calls generateAccessToken itself
    token = token_dir / "github-oidc.jwt"
    assert info["credential_source"] == {"file": str(token), "format": {"type": "text"}}
    for path, mode in ((token, 0o600), (config, 0o600), (token_dir, 0o700), (config.parent, 0o700)):
        assert stat.S_IMODE(os.stat(path).st_mode) == mode
    # google-auth builds identity-pool credentials with SignOps' checked file supplier.
    creds = _load_runtime_credentials(settings)
    assert type(creds).__module__ == "google.auth.identity_pool"
    assert creds._subject_token_supplier.get_subject_token(None, None) == OIDC


def test_github_auth_action_style_url_source_is_refused(tmp_path):
    """google-github-actions/auth writes a URL source with the request token: SignOps refuses it."""
    path = tmp_path / "gha.json"
    path.write_text(json.dumps({
        "type": "external_account", "audience": AUDIENCE,
        "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
        "token_url": "https://sts.googleapis.com/v1/token",
        "credential_source": {"url": "https://pipelines.actions.githubusercontent.com/x/idtoken",
                              "headers": {"Authorization": "bearer x"},
                              "format": {"type": "json", "subject_token_field_name": "value"}},
    }))
    path.chmod(0o600)
    with pytest.raises(DirectoryConfigError, match="cloud metadata endpoint"):
        validate_external_account(str(path))


@pytest.mark.parametrize("audience", ["", "https://iam.googleapis.com/projects/1/locations/global/"
                                      "workloadIdentityPools/pool1/providers/prov1",
                                      "//iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/"
                                      "gcp-pool/providers/prov1"])
def test_bad_audience_is_refused_before_writing(tmp_path, audience):
    with pytest.raises(live.CheckFailed, match="WIF_AUDIENCE"):
        live.write_wif_config(tmp_path, audience, OIDC)
    assert list(tmp_path.iterdir()) == []


# ---- the sync: counts only -----------------------------------------------------------------


def test_pass_prints_counts_only(wif, db):
    code, out = _run(FakeProvider(DirectorySnapshot(provider="google", people=PEOPLE, groups=GROUPS, skipped=1)))
    assert code == 0, out
    assert "result: PASS" in out
    assert "counts: created=2 updated=0 unchanged=0 deactivated=0 skipped=1 conflicts=0 groups=2" in out
    assert "stored: people=2 groups=1 orgunits=1" in out
    assert "4 read-only directory scopes, no DWD" in out
    for value in USER_DATA + (OIDC, CUSTOMER, SA):
        assert value not in out


def test_failure_message_is_redacted(wif, db):
    error = DirectoryAuthError(f"google: 403 for ada.secret@example.test customer {CUSTOMER} token ya29.SECRET-abc")
    code, out = _run(FakeProvider(error=error))
    assert code == 1
    assert "result: FAIL" in out and "sync: failed" in out
    assert "<email>" in out
    for value in ("ada.secret", CUSTOMER, "ya29.SECRET"):
        assert value not in out


def test_missing_customer_id_names_the_repository_secret(wif, db):
    code, out = _run(FakeProvider(missing=["GOOGLE_CUSTOMER_ID"]))
    assert code == 1
    assert "SIGNOPS_TEST_GOOGLE_CUSTOMER_ID" in out and "result: FAIL" in out


@pytest.mark.parametrize("name, value, message", [
    ("GOOGLE_AUTH_MODE", "key_file", "must be keyless"),
    ("GOOGLE_ADMIN_SUBJECT", "admin@example.test", "no domain-wide delegation"),
    ("GOOGLE_SERVICE_ACCOUNT_KEY_FILE", "/tmp/key.json", "keyless only"),
    ("GOOGLE_APPLICATION_CREDENTIALS", "", "not set"),
])
def test_preflight_refuses_anything_but_keyless_read_only(wif, db, monkeypatch, name, value, message):
    monkeypatch.setenv(name, value)
    code, out = _run(FakeProvider(error=AssertionError("must not fetch")))
    assert code == 1
    assert message in out and "result: FAIL" in out
    assert "example.test" not in out


def test_preflight_refuses_an_impersonating_config(wif, db, monkeypatch, tmp_path):
    config, _ = wif
    data = json.loads(config.read_text())
    data["service_account_impersonation_url"] = (
        "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
        "runtime-sa@signops-test.iam.gserviceaccount.com:generateAccessToken"
    )
    other = tmp_path / "imp.json"
    other.write_text(json.dumps(data))
    other.chmod(0o600)
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(other))
    code, out = _run(FakeProvider(error=AssertionError("must not fetch")))
    assert code == 1 and "must not impersonate" in out


def test_main_without_github_oidc_cleans_up_and_fails_safely(tmp_path, monkeypatch, capsys):
    runner = tmp_path / "runner"
    runner.mkdir()
    monkeypatch.setenv("RUNNER_TEMP", str(runner))
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_URL", raising=False)
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", raising=False)
    monkeypatch.setenv("WIF_AUDIENCE", AUDIENCE)
    monkeypatch.setattr(live.os, "environ", dict(os.environ))  # main() edits os.environ
    assert live.main(["--github-oidc"]) == 1
    out = capsys.readouterr().out
    assert "oidc: FAIL" in out and "result: FAIL" in out
    assert list(runner.iterdir()) == []  # the private temp directory is removed


def test_main_end_to_end_with_mocked_github_and_provider(tmp_path, monkeypatch, capsys, db):
    runner = tmp_path / "runner"
    runner.mkdir()
    monkeypatch.setenv("RUNNER_TEMP", str(runner))
    monkeypatch.setenv("WIF_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://t.example/x?api-version=2.0")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", BEARER)
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_EMAIL", SA)
    monkeypatch.setenv("GOOGLE_CUSTOMER_ID", CUSTOMER)
    monkeypatch.setattr(live.urllib.request, "urlopen",
                        lambda request, timeout: FakeResponse(json.dumps({"value": OIDC}).encode()))
    original = live.fetch_github_oidc_token
    monkeypatch.setattr(live, "fetch_github_oidc_token", lambda aud: original(aud, opener=live.urllib.request.urlopen))
    real_run_check = live.run_check
    seen = {}

    def run_check():
        seen["config"] = json.loads(Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"]).read_text())
        return real_run_check(provider=FakeProvider(DirectorySnapshot(provider="google", people=PEOPLE, groups=GROUPS)))

    monkeypatch.setattr(live, "run_check", run_check)
    for name in ("DATABASE_URL", "GOOGLE_AUTH_MODE", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_WIF_TOKEN_DIRS"):
        monkeypatch.setenv(name, os.environ.get(name, ""))  # restored after the test
    assert live.main(["--github-oidc"]) == 0
    out = capsys.readouterr()
    assert "oidc: ok" in out.out and "result: PASS" in out.out
    assert seen["config"]["audience"] == AUDIENCE
    for value in USER_DATA + (OIDC, BEARER, CUSTOMER):
        assert value not in out.out + out.err
    assert list(runner.iterdir()) == []


# ---- review fixes: no tracebacks, WIF-specific hints ---------------------------------------

LEAKY = "unexpected for ada.secret@example.test with ya29.SECRET-token-value and " + OIDC


def _env_for_main(monkeypatch, tmp_path):
    runner = tmp_path / "runner"
    runner.mkdir()
    monkeypatch.setenv("RUNNER_TEMP", str(runner))
    for name in ("DATABASE_URL", "GOOGLE_AUTH_MODE", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_WIF_TOKEN_DIRS"):
        monkeypatch.setenv(name, os.environ.get(name, ""))  # main() edits these; restored after
    return runner


@pytest.mark.parametrize("target", [
    "app.providers.directory_google.GoogleWorkspaceDirectoryProvider.status",
    "app.db.init_db",
])
def test_unexpected_exception_outside_run_sync_prints_type_only(wif, db, monkeypatch, tmp_path, capsys, target):
    runner = _env_for_main(monkeypatch, tmp_path)

    def boom(*args, **kwargs):
        raise RuntimeError(LEAKY)

    monkeypatch.setattr(target, boom)
    assert live.main([]) == 1
    out = capsys.readouterr()
    text = out.out + out.err
    assert "error: unexpected RuntimeError" in out.out and "result: FAIL" in out.out
    for value in ("ada.secret", "example.test", "ya29.SECRET", OIDC, "Traceback"):
        assert value not in text
    assert list(runner.iterdir()) == []


def test_unexpected_exception_while_writing_the_wif_config_prints_type_only(monkeypatch, tmp_path, capsys):
    runner = _env_for_main(monkeypatch, tmp_path)
    monkeypatch.setenv("WIF_AUDIENCE", AUDIENCE)
    monkeypatch.setattr(live, "fetch_github_oidc_token", lambda aud: OIDC)

    def boom(*args):
        raise OSError(LEAKY)

    monkeypatch.setattr(live, "write_wif_config", boom)
    assert live.main(["--github-oidc"]) == 1
    out = capsys.readouterr()
    assert out.out.splitlines() == ["error: unexpected OSError", "result: FAIL"]
    assert "ada.secret" not in out.err and OIDC not in out.err
    assert list(runner.iterdir()) == []


class _Runtime:
    def token(self):
        return "ya29.RUNTIME-DO-NOT-LEAK"


def _generate_access_token_error(status):
    import httpx

    from app.providers import google_keyless

    body = {"error": {"code": status, "status": "PERMISSION_DENIED",
                      "message": "Permission 'iam.serviceAccounts.getAccessToken' denied for ada.secret@example.test"}}
    send = lambda method, url, **kwargs: httpx.Response(status, json=body)  # noqa: E731
    with pytest.raises(DirectoryConfigError) as info:
        google_keyless.generate_access_token(send, _Runtime(), SA, ["s"], "google")
    return info.value


PRINCIPAL_SET = (
    "principalSet://iam.googleapis.com/projects/123456/locations/global/"
    "workloadIdentityPools/signops-github/attribute.repository_id/1427733243"
)


@pytest.mark.parametrize("status", [401, 403])
def test_generate_access_token_refusal_names_workload_identity_user(wif, db, monkeypatch, status):
    error = _generate_access_token_error(status)
    assert "serviceAccountTokenCreator" in str(error)  # the app's generic help...
    monkeypatch.setenv("WIF_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("GITHUB_REPOSITORY_ID", "1427733243")
    code, out = _run(FakeProvider(error=error))
    assert code == 1 and "result: FAIL" in out
    assert "serviceAccountTokenCreator" not in out  # ...is replaced for this test
    assert "Google refused generateAccessToken" in out
    hint = [line for line in out.splitlines() if line.startswith("hint: ")]
    assert hint == [f"hint: grant roles/iam.workloadIdentityUser on {SA} to {PRINCIPAL_SET} and enable "
                    "iamcredentials.googleapis.com (docs/keyless-github-actions.md, step 3)"]
    for value in ("ada.secret", "ya29.RUNTIME"):
        assert value not in out


def test_role_hint_when_the_help_text_was_cut_off():
    message, hint = live.explain(
        "google: Google refused generateAccessToken for GOOGLE_SERVICE_ACCOUNT_EMAIL (PERMISSION_DENIED). Gr",
        SA, AUDIENCE, "",
    )
    assert "roles/iam.workloadIdentityUser" in hint and "attribute.repository_id/REPOSITORY_ID" in hint
    assert message.startswith("google: Google refused generateAccessToken")


def test_sts_failure_gets_the_wif_provider_hint_not_the_cloud_runtime_help(wif, db):
    from app.providers.google_keyless import RuntimeIdentity

    def loader(settings):
        raise ValueError(LEAKY)

    with pytest.raises(DirectoryConfigError) as info:
        RuntimeIdentity(get_settings(), loader=loader).token()
    code, out = _run(FakeProvider(error=info.value))
    assert code == 1
    assert "could not get a token for the SignOps runtime identity (ValueError)" in out
    assert "attached service account" not in out
    assert "hint: the GitHub OIDC -> Google STS exchange failed" in out
    assert "check that the provider is enabled" in out and "--no-disabled" in out
    assert "ada.secret" not in out


def test_other_errors_get_no_hint():
    assert live.explain("google: Directory API returned 500 (INTERNAL)", SA, AUDIENCE, "1") == (
        "google: Directory API returned 500 (INTERNAL)", "")


# ---- 2c rules preview + drift check (runner DB only, counts only) ---------------------------

RICH_PEOPLE = [
    DirectoryPerson(email=f"person{i}.secret@example.test", first_name=f"First{i}", last_name=f"Secret{i}",
                    external_id=f"g-uid-{i}")
    for i in range(6)
]
RICH_GROUPS = [
    DirectoryGroup(external_id="grp-a", name="Secret Group A", email="group.a.secret@example.test",
                   member_external_ids=["g-uid-0", "g-uid-1"]),
    DirectoryGroup(external_id="grp-b", name="Secret Group B", email="group.b.secret@example.test",
                   member_external_ids=["g-uid-1", "g-uid-2"]),
    DirectoryGroup(external_id="ou-sales", name="/Secret Sales", kind="orgunit", member_external_ids=["g-uid-3"]),
    DirectoryGroup(external_id="ou-sales-eu", name="/Secret Sales/EU", kind="orgunit",
                   member_external_ids=["g-uid-4"]),
]
RICH_DATA = ("person", "First", "Secret", "group.a", "group.b", "example.test", "g-uid-", "grp-a", "grp-b",
             "ou-sales", "/Secret")


class CountingProvider(FakeProvider):
    def __init__(self, snapshots):
        super().__init__()
        self.snapshots = list(snapshots)
        self.fetches = 0

    def fetch(self):
        self.fetches += 1
        return self.snapshots[min(self.fetches, len(self.snapshots)) - 1]


def _rich(people=RICH_PEOPLE, groups=RICH_GROUPS):
    return DirectorySnapshot(provider="google", people=list(people), groups=list(groups))


def test_rules_preview_apply_resync_and_drift_print_counts_only(wif, db):
    provider = CountingProvider([_rich()])
    code, out = _run(provider)
    assert code == 0, out
    assert provider.fetches == 2  # the sync, then one read-only resync for the drift check
    lines = out.splitlines()
    assert "rules: seeded throwaway set (group_rules=2 ou_rules=2, runner DB only)" in lines
    # Person 1 is in both groups (one conflict); 6 people evaluated; nothing orphaned.
    preview = next(line for line in lines if line.startswith("preview: "))
    assert preview.startswith("preview: evaluated=6 changes=6 reassignments=0 conflicts=1 orphaned=0")
    assert "applied: rules=4 (runner DB only) assigned_by_rule=5 default=1 other=0" in lines
    assert "matched per group rule: 2 1" in lines  # person 1 counts once, for the higher-priority rule
    assert "matched per OU rule: 1 1" in lines
    assert "resync: success created=0 updated=0 unchanged=6 deactivated=0 skipped=0 conflicts=0 groups=4" in lines
    assert "drift: changes=0 reassignments=0 orphaned=0 sync_drift_audit=match" in lines
    assert lines[-1] == "result: PASS"
    for value in RICH_DATA + (OIDC, CUSTOMER):
        assert value not in out


def test_no_groups_or_ous_is_a_vacuous_fail(wif, db):
    provider = CountingProvider([_rich(groups=[])])
    code, out = _run(provider)
    assert code == 1, out
    assert "rules: seeded throwaway set (group_rules=0 ou_rules=0, runner DB only)" in out
    assert "applied: rules=0 (runner DB only) assigned_by_rule=0 default=6 other=0" in out
    assert "rules: FAIL (vacuous: active=6 seeded_rules=0 assigned_by_rule=0; need all three > 0)" in out
    assert out.splitlines()[-1] == "result: FAIL"
    assert provider.fetches == 1  # no resync after a vacuous result


def test_empty_directory_is_a_vacuous_fail(wif, db):
    code, out = _run(CountingProvider([_rich(people=[], groups=[])]))
    assert code == 1, out
    assert "rules: FAIL (vacuous: active=0 seeded_rules=0 assigned_by_rule=0; need all three > 0)" in out
    assert out.splitlines()[-1] == "result: FAIL"


def test_groups_and_ous_without_members_are_a_vacuous_fail(wif, db):
    empty = [DirectoryGroup(external_id=g.external_id, name=g.name, email=g.email, kind=g.kind,
                            member_external_ids=[]) for g in RICH_GROUPS]
    code, out = _run(CountingProvider([_rich(groups=empty)]))
    assert code == 1, out
    assert "matched per group rule: 0 0" in out and "matched per OU rule: 0 0" in out
    assert "rules: FAIL (vacuous: active=6 seeded_rules=4 assigned_by_rule=0; need all three > 0)" in out
    for value in RICH_DATA:
        assert value not in out


def test_directory_change_between_syncs_shows_as_drift_and_fails(wif, db):
    moved = [g if g.external_id != "grp-a" else DirectoryGroup(
        external_id="grp-a", name=g.name, email=g.email, member_external_ids=["g-uid-0"]) for g in RICH_GROUPS]
    code, out = _run(CountingProvider([_rich(), _rich(groups=moved)]))
    assert code == 1
    drift = next(line for line in out.splitlines() if line.startswith("drift: "))
    # Person 1 now resolves to group B's rule: same template, different rule = one reassignment.
    assert drift == "drift: changes=0 reassignments=1 orphaned=0 sync_drift_audit=match"
    assert out.splitlines()[-1] == "result: FAIL"
    for value in RICH_DATA:
        assert value not in out


def test_rule_error_prints_type_and_code_only(wif, db, monkeypatch):
    from app import rules

    def refuse(*args, **kwargs):
        raise rules.RuleError(f"refused for {RICH_PEOPLE[0].email}", 409, "stale")

    monkeypatch.setattr(rules, "apply_plan", refuse)
    code, out = _run(CountingProvider([_rich()]))
    assert code == 1
    assert "rules: FAIL (RuleError: stale)" in out
    assert "person0" not in out and "example.test" not in out


def test_unexpected_rules_exception_prints_type_only(wif, db, monkeypatch):
    from app import rules

    def boom(*args, **kwargs):
        raise ValueError(f"{RICH_PEOPLE[2].email} {OIDC}")

    monkeypatch.setattr(rules, "drift_summary", boom)
    code, out = _run(CountingProvider([_rich()]))
    assert code == 1
    assert "rules: FAIL (ValueError)" in out
    for value in ("person2", "example.test", OIDC):
        assert value not in out


def test_existing_rules_are_never_touched(wif, db):
    from app import models
    from app.providers.base import DirectorySnapshot as Snap

    session = db.SessionLocal()
    db.init_db()
    org = models.Organization(name="o")
    session.add(org)
    session.commit()
    tpl = models.SignatureTemplate(organization_id=org.id, name="t")
    session.add(tpl)
    session.commit()
    session.add(models.TemplateRule(organization_id=org.id, source="google", kind="group",
                                    group_external_id="grp-a", template_id=tpl.id, priority=1))
    session.commit()
    lines = []
    from app import directory_sync

    directory_sync.run_sync(session, org, CountingProvider([Snap(provider="google", people=[], groups=[])]))
    assert live.rules_check(session, org, CountingProvider([_rich()]), lines.append) is False
    assert lines == ["rules: FAIL (the runner DB already has rules; this check expects a fresh DB)"]
    assert session.query(models.TemplateRule).count() == 1
    session.close()


def test_rules_stage_makes_no_google_calls_beyond_the_two_directory_reads(wif, db, monkeypatch):
    """No Gmail, no signJwt, no IAM call: the rules stage only reads the runner DB (plus one resync)."""
    import httpx

    from app.providers import google_keyless

    def forbidden(*args, **kwargs):
        raise AssertionError("no network or signing call is allowed in the rules stage")

    monkeypatch.setattr(google_keyless, "sign_jwt", forbidden)
    monkeypatch.setattr(google_keyless, "generate_access_token", forbidden)
    monkeypatch.setattr(httpx.Client, "send", forbidden)
    provider = CountingProvider([_rich()])
    code, out = _run(provider)
    assert code == 0, out
    assert provider.fetches == 2


# ---- the resync's own drift audit: this run only ---------------------------------------------


def test_resync_drift_failure_fails_the_check(wif, db, monkeypatch):
    """record_drift_after_sync swallows errors (audits rule_drift_failed); the check must not."""
    from app import rules

    real = rules.drift_summary
    calls = {"n": 0}

    def flaky(db_session, org_id):
        calls["n"] += 1
        if calls["n"] == 2:  # 1 = first sync's hook, 2 = the resync's hook, 3 = the check's recount
            raise RuntimeError(f"boom {RICH_PEOPLE[0].email}")
        return real(db_session, org_id)

    monkeypatch.setattr(rules, "drift_summary", flaky)
    code, out = _run(CountingProvider([_rich()]))
    assert code == 1
    assert "drift: changes=0 reassignments=0 orphaned=0 sync_drift_audit=failed" in out
    assert out.splitlines()[-1] == "result: FAIL"
    assert "person0" not in out


def test_an_older_runs_audit_is_never_matched(wif, db, monkeypatch):
    """If the resync records no drift audit, the first sync's (stale) audit must not count."""
    from app import rules

    real = rules.record_drift_after_sync
    calls = {"n": 0}

    def only_first(db_session, org_id, run_id):
        calls["n"] += 1
        if calls["n"] == 1:
            real(db_session, org_id, run_id)

    monkeypatch.setattr(rules, "record_drift_after_sync", only_first)
    code, out = _run(CountingProvider([_rich()]))
    assert code == 1
    assert "sync_drift_audit=missing" in out
    assert out.splitlines()[-1] == "result: FAIL"


def test_audit_with_other_counts_is_a_mismatch(wif, db, monkeypatch):
    from app import models, rules

    real = rules.record_drift_after_sync
    calls = {"n": 0}

    def wrong_counts(db_session, org_id, run_id):
        calls["n"] += 1
        if calls["n"] == 1:
            return real(db_session, org_id, run_id)
        db_session.add(models.AuditEvent(organization_id=org_id, actor="it-admin", action="rule_drift_detected",
                                         detail=f"sync_run={run_id} changes=7 reassignments=0 orphaned=0"))
        db_session.commit()

    monkeypatch.setattr(rules, "record_drift_after_sync", wrong_counts)
    code, out = _run(CountingProvider([_rich()]))
    assert code == 1 and "sync_drift_audit=mismatch" in out


# ---- error text ----------------------------------------------------------------------------


class _CodedError(Exception):
    code = "ada.secret@example.test"


@pytest.mark.parametrize("exc, expected", [
    (_CodedError("x"), "_CodedError"),
    (ValueError("ada.secret@example.test"), "ValueError"),
])
def test_rule_error_prints_code_only_for_rule_errors(exc, expected):
    assert live._rule_error(exc) == expected


def test_rule_error_with_an_unexpected_code_prints_the_type_only():
    from app.rules import RuleError

    assert live._rule_error(RuleError("m", 400, "stale")) == "RuleError: stale"
    assert live._rule_error(RuleError("m", 400, "ada.secret@example.test")) == "RuleError"


def test_non_rule_error_with_an_email_code_in_the_rules_stage_prints_type_only(wif, db, monkeypatch):
    from app import rules

    def boom(*args, **kwargs):
        raise _CodedError("refused for ada.secret@example.test")

    monkeypatch.setattr(rules, "apply_plan", boom)
    code, out = _run(CountingProvider([_rich()]))
    assert code == 1
    assert "rules: FAIL (_CodedError)" in out
    assert "ada.secret" not in out and "example.test" not in out


def test_two_drift_audits_for_the_resync_run_are_a_duplicate_fail(wif, db, monkeypatch):
    from app import rules

    real = rules.record_drift_after_sync
    calls = {"n": 0}

    def twice_on_resync(db_session, org_id, run_id):
        calls["n"] += 1
        real(db_session, org_id, run_id)
        if calls["n"] == 2:  # the resync's hook: record a second event for the same run
            real(db_session, org_id, run_id)

    monkeypatch.setattr(rules, "record_drift_after_sync", twice_on_resync)
    code, out = _run(CountingProvider([_rich()]))
    assert code == 1, out
    assert "drift: changes=0 reassignments=0 orphaned=0 sync_drift_audit=duplicate" in out
    assert out.splitlines()[-1] == "result: FAIL"
    for value in RICH_DATA:
        assert value not in out


def test_preview_apply_disagreement_fails_without_names(wif, db, monkeypatch):
    """An assignment that is neither rule nor default after apply (other=1) must FAIL, printing counts only."""
    from app import models, rules

    real = rules.apply_plan

    def apply_then_tamper(org, plan_id, confirm, session_factory):
        result = real(org, plan_id, confirm, session_factory)
        with session_factory() as s:
            emp = (s.query(models.Employee).filter_by(organization_id=org.id, active=True)
                   .order_by(models.Employee.id).first())
            emp.template_source = "manual"
            s.commit()
        return result

    provider = CountingProvider([_rich()])
    monkeypatch.setattr(rules, "apply_plan", apply_then_tamper)
    code, out = _run(provider)
    assert code == 1, out
    assert "other=1" in out
    assert "rules: FAIL (preview/apply counts disagree: evaluated, orphaned, stored rules or assignments)" in out
    assert out.splitlines()[-1] == "result: FAIL"
    assert provider.fetches == 1  # stops before the resync
    for value in RICH_DATA:
        assert value not in out
