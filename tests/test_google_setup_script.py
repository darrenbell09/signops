"""scripts/google-setup.sh with stubbed gcloud and curl on PATH (no network, no Google).

The stubs log every call. The key checks: a failed Admin SDK list call stops the script before
any POST, the IAM API is enabled for every runtime principal type, read-only gcloud calls run
with prompts disabled, --dry-run changes nothing, and the access token never reaches stdout,
stderr or a command line.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "google-setup.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

PROJECT = "signops-test-proj"
SA = f"signops-sync@{PROJECT}.iam.gserviceaccount.com"
RUNTIME = f"serviceAccount:signops-runtime@{PROJECT}.iam.gserviceaccount.com"
TOKEN = "ya29.STUB-ADMIN-TOKEN-must-never-be-printed"
ADMIN = "https://admin.googleapis.com/admin/directory/v1/customer/my_customer"
ROLE = {
    "roleId": "777",
    "roleName": "SignOps Directory Read",
    "rolePrivileges": [
        {"privilegeName": n, "serviceId": "svc"}
        for n in ("USERS_RETRIEVE", "GROUPS_RETRIEVE", "ORGANIZATION_UNITS_RETRIEVE")
    ],
}

GCLOUD_STUB = r'''#!/usr/bin/env python3
import json, os, sys
cfg = json.load(open(os.environ["STUB_CFG"]))
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps({"tool": "gcloud", "args": args,
                          "prompts_disabled": os.environ.get("CLOUDSDK_CORE_DISABLE_PROMPTS")}) + "\n")
joined = " ".join(args)
for idx, rule in enumerate(cfg.get("gcloud", [])):
    if all(part in args or part in joined for part in rule["match"]):
        if "times" in rule:  # rule applies only to its first N matches
            counter = os.environ["STUB_LOG"] + f".count{idx}"
            used = int(open(counter).read()) if os.path.exists(counter) else 0
            if used >= rule["times"]:
                continue
            open(counter, "w").write(str(used + 1))
        sys.stdout.write(rule.get("stdout", ""))
        sys.stderr.write(rule.get("stderr", ""))
        sys.exit(rule.get("rc", 0))
sys.exit(0)
'''

CURL_STUB = r'''#!/usr/bin/env python3
import json, os, sys
cfg = json.load(open(os.environ["STUB_CFG"]))
args = sys.argv[1:]
out = method = header_file = body_file = None
i = 0
while i < len(args):
    a = args[i]
    if a == "-o": out = args[i + 1]; i += 2; continue
    if a == "-X": method = args[i + 1]; i += 2; continue
    if a == "-H" and args[i + 1].startswith("@"): header_file = args[i + 1][1:]; i += 2; continue
    if a == "--data-binary": body_file = args[i + 1]; i += 2; continue
    i += 1
url = args[-1]
auth = open(header_file).read() if header_file else ""
body = open(body_file[1:]).read() if body_file and body_file.startswith("@") else None
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps({"tool": "curl", "method": method, "url": url, "argv": args,
                          "authorized": os.environ["STUB_TOKEN"] in auth, "body": body}) + "\n")
for rule in cfg.get("curl", []):
    if rule["method"] == method and rule["url"] in url:
        open(out, "w").write(json.dumps(rule.get("body", {})))
        sys.stdout.write(str(rule.get("status", 200)))
        sys.exit(0)
open(out, "w").write(json.dumps({"error": {"message": "no stub for " + method + " " + url}}))
sys.stdout.write("599")
'''


def base_gcloud(sa_exists=True):
    rules = [
        {"match": ["auth", "list"], "stdout": "admin@example.test\n"},
        {"match": ["auth", "application-default", "print-access-token"], "stdout": TOKEN + "\n"},
        {"match": ["projects", "describe"], "stdout": "123456\n"},
        {"match": ["projects", "get-ancestors"], "stdout": f"project,{PROJECT}\norganization,4242\n"},
        {"match": ["organizations", "describe", "4242"], "stdout": "C0stub123\n"},
        {"match": ["iam", "service-accounts", "get-iam-policy"],
         "stdout": f"roles/iam.serviceAccountTokenCreator,{RUNTIME}\n"},
        {"match": ["projects", "get-iam-policy"], "stdout": ""},
    ]
    if sa_exists:
        rules += [
            {"match": ["service-accounts", "describe", "value(uniqueId)"], "stdout": "1122334455\n"},
            {"match": ["service-accounts", "describe", "value(oauth2ClientId)"], "stdout": "1122334455\n"},
            {"match": ["service-accounts", "describe"], "stdout": SA + "\n"},
        ]
    return rules


@pytest.fixture()
def harness(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, src in (("gcloud", GCLOUD_STUB), ("curl", CURL_STUB)):
        p = bindir / name
        p.write_text(src.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    sleep = bindir / "sleep"  # records each wait instead of sleeping
    sleep.write_text('#!/bin/sh\nprintf \'%s\\n\' "$1" >> "$SLEEP_LOG"\n')
    sleep.chmod(sleep.stat().st_mode | stat.S_IXUSR)
    client = tmp_path / "client.json"
    client.write_text("{}")
    log = tmp_path / "calls.jsonl"

    def run(*extra, gcloud=None, curl=None, admin=True, runtime=RUNTIME, env_extra=None):
        cfg = tmp_path / "cfg.json"
        cfg.write_text(json.dumps({"gcloud": gcloud if gcloud is not None else base_gcloud(),
                                   "curl": curl or []}))
        if log.exists():
            log.unlink()
        for counter in tmp_path.glob("calls.jsonl.count*"):
            counter.unlink()
        sleeps = tmp_path / "sleeps.txt"
        if sleeps.exists():
            sleeps.unlink()
        env = {
            "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
            "HOME": str(tmp_path),
            "STUB_CFG": str(cfg),
            "STUB_LOG": str(log),
            "STUB_TOKEN": TOKEN,
            "SLEEP_LOG": str(tmp_path / "sleeps.txt"),
            **(env_extra or {}),
        }
        args = [BASH, str(SCRIPT), "--project", PROJECT]
        if runtime is not None:
            args += ["--runtime-principal", runtime]
        if admin:
            args += ["--admin-oauth-client", str(client)]
        args += list(extra)
        proc = subprocess.run(args, env=env, capture_output=True, text=True, timeout=60)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        assert TOKEN not in proc.stdout and TOKEN not in proc.stderr
        for c in calls:
            assert TOKEN not in json.dumps(c.get("args", c.get("argv", [])))
        return proc, calls

    return run


def curl_calls(calls, method=None):
    return [c for c in calls if c["tool"] == "curl" and (method is None or c["method"] == method)]


def gcloud_calls(calls, *parts):
    return [c for c in calls if c["tool"] == "gcloud" and all(p in c["args"] for p in parts)]


# Every other call succeeds, so only the failed list call can stop the script before a POST.
OK_REST = [
    {"method": "GET", "url": f"{ADMIN}/roles/ALL/privileges", "body": {"items": [
        {"privilegeName": "USERS_RETRIEVE", "serviceId": "s1"},
        {"privilegeName": "GROUPS_RETRIEVE", "serviceId": "s2"},
        {"privilegeName": "ORGANIZATION_UNITS_RETRIEVE", "serviceId": "s3"}]}},
    {"method": "POST", "url": f"{ADMIN}/roles", "body": {"roleId": "888"}},
    {"method": "GET", "url": f"{ADMIN}/roleassignments", "body": {}},
    {"method": "POST", "url": f"{ADMIN}/roleassignments", "body": {"roleAssignmentId": "1"}},
]


def test_503_on_roles_list_stops_before_any_post(harness):
    proc, calls = harness(curl=[{"method": "GET", "url": f"{ADMIN}/roles?", "status": 503,
                                 "body": {"error": {"message": "backend unavailable"}}}] + OK_REST)
    assert proc.returncode != 0
    assert "HTTP 503" in proc.stderr
    assert curl_calls(calls, "GET")  # the list was attempted
    assert curl_calls(calls, "POST") == []
    assert "Assigned role" not in proc.stdout and "Created role" not in proc.stdout


def test_503_on_second_roles_page_stops_before_any_post(harness):
    proc, calls = harness(curl=[
        {"method": "GET", "url": "pageToken=p2", "status": 503, "body": {}},
        {"method": "GET", "url": f"{ADMIN}/roles?", "body": {"items": [], "nextPageToken": "p2"}},
    ] + OK_REST)
    assert proc.returncode != 0
    assert curl_calls(calls, "POST") == []


def test_403_on_assignments_list_stops_before_assignment_post(harness):
    proc, calls = harness(curl=[
        {"method": "GET", "url": f"{ADMIN}/roles?", "body": {"items": [ROLE]}},
        {"method": "GET", "url": f"{ADMIN}/roleassignments?roleId=777", "status": 403,
         "body": {"error": {"message": "Not Authorized to access this resource/api"}}},
    ] + OK_REST)
    assert proc.returncode != 0
    assert "HTTP 403" in proc.stderr
    assert [c["url"] for c in curl_calls(calls, "GET")][-1].startswith(f"{ADMIN}/roleassignments")
    assert curl_calls(calls, "POST") == []


def test_unexpected_list_response_stops_before_any_post(harness):
    # a JSON string instead of an object: the page parser fails
    proc, calls = harness(curl=[{"method": "GET", "url": f"{ADMIN}/roles?", "status": 200,
                                 "body": "not an object"}] + OK_REST)
    assert proc.returncode != 0
    assert curl_calls(calls, "POST") == []


def test_happy_path_creates_role_assigns_once_and_prints_customer_id(harness):
    proc, calls = harness(curl=[
        {"method": "GET", "url": f"{ADMIN}/roles/ALL/privileges", "body": {"items": [
            {"privilegeName": "USERS_RETRIEVE", "serviceId": "s1"},
            {"privilegeName": "GROUPS_ALL", "serviceId": "s2",
             "childPrivileges": [{"privilegeName": "GROUPS_RETRIEVE", "serviceId": "s2"}]},
            {"privilegeName": "ORGANIZATION_UNITS_RETRIEVE", "serviceId": "s3"}]}},
        {"method": "GET", "url": f"{ADMIN}/roles?", "body": {"items": []}},
        {"method": "POST", "url": f"{ADMIN}/roles", "body": {"roleId": "888"}},
        {"method": "GET", "url": f"{ADMIN}/roleassignments?roleId=888", "body": {}},
        {"method": "POST", "url": f"{ADMIN}/roleassignments", "body": {"roleAssignmentId": "1"}},
    ])
    assert proc.returncode == 0, proc.stderr
    posts = curl_calls(calls, "POST")
    assert [p["url"] for p in posts] == [f"{ADMIN}/roles", f"{ADMIN}/roleassignments"]
    assert all(p["authorized"] for p in curl_calls(calls))
    role_body = json.loads(posts[0]["body"])
    assert {p["privilegeName"] for p in role_body["rolePrivileges"]} == {
        "USERS_RETRIEVE", "GROUPS_RETRIEVE", "ORGANIZATION_UNITS_RETRIEVE"}
    assert json.loads(posts[1]["body"]) == {"roleId": "888", "assignedTo": "1122334455", "scopeType": "CUSTOMER"}
    # request bodies are passed as files, never inline on the command line
    for p in posts:
        assert any(a.startswith("@") for a in p["argv"]) and p["body"] not in p["argv"]
    assert "GOOGLE_CUSTOMER_ID=C0stub123" in proc.stdout
    assert "1122334455" in proc.stdout  # DWD client ID
    # the one-time sign-in is the only gcloud call allowed to prompt, and it is revoked at the end
    login = gcloud_calls(calls, "application-default", "login")
    assert len(login) == 1 and login[0]["prompts_disabled"] is None
    assert gcloud_calls(calls, "application-default", "revoke")
    others = [c for c in calls if c["tool"] == "gcloud" and c not in login]
    assert others and all(c["prompts_disabled"] == "1" for c in others)


def test_existing_assignment_is_not_posted_again(harness):
    proc, calls = harness(curl=[
        {"method": "GET", "url": f"{ADMIN}/roles?", "body": {"items": [ROLE]}},
        {"method": "GET", "url": f"{ADMIN}/roleassignments?roleId=777",
         "body": {"items": [{"assignedTo": "1122334455", "scopeType": "CUSTOMER"}]}},
    ])
    assert proc.returncode == 0, proc.stderr
    assert curl_calls(calls, "POST") == []


@pytest.mark.parametrize("runtime", [
    RUNTIME,
    "principal://iam.googleapis.com/projects/999/locations/global/workloadIdentityPools/pool/subject/abc",
    "principal://iam.googleapis.com/projects/123456/locations/global/workloadIdentityPools/pool/subject/abc",
])
def test_iam_api_enabled_for_every_principal_type(harness, runtime):
    proc, calls = harness(admin=False, runtime=runtime)
    assert proc.returncode == 0, proc.stderr
    enable = gcloud_calls(calls, "services", "enable")
    assert len(enable) == 1
    for api in ("admin.googleapis.com", "gmail.googleapis.com", "iam.googleapis.com",
                "iamcredentials.googleapis.com"):
        assert api in enable[0]["args"]
    assert ("sts.googleapis.com" in enable[0]["args"]) == ("/projects/123456/" in runtime)


def test_dry_run_with_iam_api_disabled_changes_nothing_and_does_not_prompt(harness):
    gcloud = [r for r in base_gcloud(sa_exists=False)] + [
        {"match": ["service-accounts", "describe"], "rc": 1,
         "stderr": "ERROR: (gcloud.iam.service-accounts.describe) API [iam.googleapis.com] not enabled on project [123456].\n"},
    ]
    proc, calls = harness("--dry-run", gcloud=gcloud)
    assert proc.returncode == 0, proc.stderr
    assert "[dry-run] would run: gcloud services enable" in proc.stdout
    mutating = [c for c in calls if c["tool"] == "gcloud" and (
        {"enable", "create", "add-iam-policy-binding", "login"} & set(c["args"]))]
    assert mutating == []
    assert curl_calls(calls) == []
    assert all(c["prompts_disabled"] == "1" for c in calls if c["tool"] == "gcloud")


def test_unexpected_describe_error_is_not_treated_as_missing(harness):
    gcloud = base_gcloud(sa_exists=False) + [
        {"match": ["service-accounts", "describe"], "rc": 1,
         "stderr": "ERROR: (gcloud.iam.service-accounts.describe) PERMISSION_DENIED: denied\n"},
    ]
    proc, calls = harness(gcloud=gcloud, admin=False)
    assert proc.returncode != 0
    assert "PERMISSION_DENIED" in proc.stderr
    assert gcloud_calls(calls, "service-accounts", "create") == []


def test_customer_id_fallback_points_to_admin_console(harness):
    gcloud = [r for r in base_gcloud() if "organizations" not in r["match"]] + [
        {"match": ["organizations", "describe"], "rc": 1, "stderr": "PERMISSION_DENIED\n"}]
    proc, _ = harness(gcloud=gcloud, admin=False)
    assert proc.returncode == 0, proc.stderr
    assert "GOOGLE_CUSTOMER_ID=" not in proc.stdout
    assert "Account > Account settings" in proc.stdout


@pytest.mark.parametrize("args, message", [
    (["--runtime-principal"], "--runtime-principal needs a value"),
    (["--runtime-principal", "--dry-run"], "--runtime-principal needs a value"),
    (["--runtime-principal",
      "principal://iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/subject/a\nb"],
     "runtime principal must be"),
    (["--runtime-principal",
      "principalSet://iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/attribute.x/a,b"],
     "runtime principal must be"),
    (["--runtime-principal", "user:someone@example.test"], "runtime principal must be"),
])
def test_bad_runtime_principal_is_refused_before_any_call(harness, args, message):
    proc, calls = harness(*args, admin=False, runtime=None)
    assert proc.returncode != 0
    assert message in proc.stderr
    assert calls == []


def test_compute_default_service_account_warns(harness):
    proc, _ = harness(admin=False, runtime="serviceAccount:123456-compute@developer.gserviceaccount.com")
    assert proc.returncode == 0, proc.stderr
    assert "is a default service account" in proc.stderr


# ---- follow-ups: customer ID source and format, retry after enabling APIs -----------------


def test_customer_id_says_where_it_came_from_and_asks_to_confirm(harness):
    proc, _ = harness(admin=False)
    assert proc.returncode == 0, proc.stderr
    assert "GOOGLE_CUSTOMER_ID=C0stub123 (from Cloud organization 4242)" in proc.stdout
    assert "Confirm it matches Admin console > Account > Account settings > Customer ID" in proc.stdout


@pytest.mark.parametrize("value, accepted", [
    ("C0stub123", True),
    ("C0abcd1", True),       # 6 after C: shortest the app accepts
    ("C0abc1", False),       # 5 after C: the app would reject it, so the script must too
    ("C0", False),
    ("C0ab-cd12", False),
    ("C" + "a" * 32, False),  # longer than the app accepts
])
def test_customer_id_format_matches_the_app(harness, value, accepted):
    gcloud = [r for r in base_gcloud() if "organizations" not in r["match"]] + [
        {"match": ["organizations", "describe", "4242"], "stdout": value + "\n"}]
    proc, _ = harness(gcloud=gcloud, admin=False)
    assert proc.returncode == 0, proc.stderr
    assert (f"GOOGLE_CUSTOMER_ID={value} " in proc.stdout) is accepted
    if not accepted:
        assert "GOOGLE_CUSTOMER_ID=" not in proc.stdout
        assert "Account > Account settings" in proc.stdout


def test_app_and_script_customer_id_patterns_agree():
    import re

    from app.providers.directory_google import CUSTOMER_ID_RE

    script = SCRIPT.read_text()
    assert "^C[0-9A-Za-z]{6,31}$" in script
    assert CUSTOMER_ID_RE.pattern == "C[0-9A-Za-z]{6,31}"
    for value in ("C0abcd1", "C0abc1", "C" + "a" * 31, "C" + "a" * 32):
        assert bool(re.fullmatch(r"C[0-9A-Za-z]{6,31}", value)) == bool(CUSTOMER_ID_RE.fullmatch(value))


DISABLED = ("ERROR: (gcloud.iam.service-accounts.describe) PERMISSION_DENIED: Identity and Access "
            "Management (IAM) API has not been used in project 123456 before or it is disabled. "
            "SERVICE_DISABLED\n")


def test_sa_describe_retries_while_the_iam_api_turns_on(harness):
    gcloud = [{"match": ["service-accounts", "describe", "value(email)"], "rc": 1, "stderr": DISABLED,
               "times": 2}] + base_gcloud()
    proc, calls = harness(gcloud=gcloud, admin=False, env_extra={"SIGNOPS_SETUP_RETRY_DELAY": "0"})
    assert proc.returncode == 0, proc.stderr
    describes = gcloud_calls(calls, "service-accounts", "describe", "--format=value(email)")
    assert len(describes) == 3
    assert proc.stdout.count("The IAM API is still turning on") == 2
    assert gcloud_calls(calls, "service-accounts", "create") == []  # it existed all along
    assert "Service account exists." in proc.stdout


def test_sa_describe_retry_is_bounded(harness):
    gcloud = [{"match": ["service-accounts", "describe", "value(email)"], "rc": 1, "stderr": DISABLED}] \
        + base_gcloud()
    proc, calls = harness(gcloud=gcloud, admin=False, env_extra={"SIGNOPS_SETUP_RETRY_DELAY": "0"})
    assert proc.returncode != 0
    assert len(gcloud_calls(calls, "service-accounts", "describe", "--format=value(email)")) == 5
    assert "could not check service account" in proc.stderr
    assert gcloud_calls(calls, "service-accounts", "create") == []


def waits(tmp_path):
    f = tmp_path / "sleeps.txt"
    return [int(x) for x in f.read_text().split()] if f.exists() else []


ALWAYS_DISABLED = [{"match": ["service-accounts", "describe", "value(email)"], "rc": 1,
                    "stderr": DISABLED}]


@pytest.mark.parametrize("stderr", [
    "ERROR: (gcloud.iam.service-accounts.describe) PERMISSION_DENIED: Cloud Resource Manager API "
    "has not been used in project 123456 before or it is disabled. Enable it by visiting "
    "https://console.developers.google.com/apis/api/cloudresourcemanager.googleapis.com/overview"
    "?project=123456 then retry. SERVICE_DISABLED\n",
    "ERROR: (gcloud.iam.service-accounts.describe) FAILED_PRECONDITION: Service Usage API is "
    "disabled for project 123456.\n",
], ids=["cloudresourcemanager-service-disabled", "service-usage-disabled"])
def test_other_disabled_apis_are_not_retried(harness, tmp_path, stderr):
    gcloud = [{"match": ["service-accounts", "describe", "value(email)"], "rc": 1, "stderr": stderr}] \
        + base_gcloud()
    proc, calls = harness(gcloud=gcloud, admin=False, env_extra={"SIGNOPS_SETUP_RETRY_DELAY": "0"})
    assert proc.returncode != 0
    assert len(gcloud_calls(calls, "service-accounts", "describe", "--format=value(email)")) == 1
    assert "still turning on" not in proc.stdout
    assert waits(tmp_path) == []
    assert "could not check service account" in proc.stderr
    assert gcloud_calls(calls, "service-accounts", "create") == []


@pytest.mark.parametrize("value, expected", [
    ("07", [7, 14, 28, 56]),
    ("08", [8, 16, 32, 64]),
    ("09", [9, 18, 36, 57]),  # 120 s cap trims the last wait
    ("1", [1, 2, 4, 8]),
])
def test_retry_delay_is_read_as_decimal(harness, tmp_path, value, expected):
    proc, calls = harness(gcloud=ALWAYS_DISABLED + base_gcloud(), admin=False,
                          env_extra={"SIGNOPS_SETUP_RETRY_DELAY": value})
    assert proc.returncode != 0
    assert "could not check service account" in proc.stderr
    assert "octal" not in proc.stderr and "value too great" not in proc.stderr
    assert "WARNING" not in proc.stderr
    assert waits(tmp_path) == expected
    assert len(gcloud_calls(calls, "service-accounts", "describe", "--format=value(email)")) == 5


@pytest.mark.parametrize("value", ["abc", "100", "-1", "1.5", " 3"])
def test_invalid_retry_delay_warns_and_uses_default(harness, tmp_path, value):
    proc, _ = harness(gcloud=ALWAYS_DISABLED + base_gcloud(), admin=False,
                      env_extra={"SIGNOPS_SETUP_RETRY_DELAY": value})
    assert proc.returncode != 0
    assert "WARNING: SIGNOPS_SETUP_RETRY_DELAY must be whole seconds from 0 to 99; using 2." in proc.stderr
    assert waits(tmp_path) == [2, 4, 8, 16]


def test_default_retry_delay_is_2_without_warning(harness, tmp_path):
    proc, _ = harness(gcloud=ALWAYS_DISABLED + base_gcloud(), admin=False)
    assert proc.returncode != 0
    assert "WARNING" not in proc.stderr
    assert waits(tmp_path) == [2, 4, 8, 16]


def test_total_retry_wait_is_capped_at_120s(harness, tmp_path):
    proc, calls = harness(gcloud=ALWAYS_DISABLED + base_gcloud(), admin=False,
                          env_extra={"SIGNOPS_SETUP_RETRY_DELAY": "99"})
    assert proc.returncode != 0
    assert waits(tmp_path) == [99, 21]
    assert sum(waits(tmp_path)) == 120
    # once the budget is spent it stops instead of using the remaining attempts
    assert len(gcloud_calls(calls, "service-accounts", "describe", "--format=value(email)")) == 3
    assert "could not check service account" in proc.stderr
