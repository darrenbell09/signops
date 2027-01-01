"""Slice 2b: Gmail signature push (mocked HTTP; no network)."""

import json
import logging
import threading
from urllib.parse import parse_qs, unquote

import httpx
import pytest

from app.providers.deploy_gmail import GMAIL_SCOPE, GmailDeployProvider
from tests.directory_fixtures import decode_jwt, key_pem, make_key
from tests.session_fixtures import enable_admin_session

ADMIN = "leftover-admin-token-for-gmail-tests-0123456789"
AUTH = {}  # Phase 6: session cookie via enable_admin_session; bearer tokens refused
OLD_SIG = '<div>Old signature +1 555 0100 PRIVATE-OLD-SIG</div>'


class FakeGmail:
    """Token endpoint + Gmail sendAs get/update for impersonated users."""

    def __init__(self, emails):
        self.lock = threading.Lock()
        self.store = {
            e: {
                "sendAsEmail": e,
                "displayName": f"Name {e}",
                "replyToAddress": "",
                "signature": OLD_SIG,
                "isPrimary": True,
                "isDefault": True,
                "verificationStatus": "accepted",
            }
            for e in emails
        }
        self.subjects: list[str] = []
        self.scopes: list[str] = []
        self.assertions: list[str] = []
        self.gets: list[str] = []
        self.patches: list[tuple[str, dict]] = []
        self.token_response: httpx.Response | None = None
        self.put_fail: dict[str, int] = {}
        self.queue: list[httpx.Response] = []
        self.mutate = None  # simulate Gmail's own sanitizer on save
        self.hook = None  # hook(request) -> Response | None, runs first on every request


    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.hook is not None:
            early = self.hook(request)
            if early is not None:
                return early
        if request.url.host == "oauth2.googleapis.com":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
            _, claims, _, _ = decode_jwt(form["assertion"])
            with self.lock:
                self.assertions.append(form["assertion"])
                self.subjects.append(claims["sub"])
                self.scopes.append(claims["scope"])
            if self.token_response is not None:
                return self.token_response
            return httpx.Response(200, json={"access_token": f"ya29.SECRET-{claims['sub']}", "expires_in": 3599})
        assert request.url.host == "gmail.googleapis.com"
        parts = request.url.path.split("/")
        # /gmail/v1/users/{user}/settings/sendAs/{sendAs}
        user, send_as = unquote(parts[4]), unquote(parts[7])
        assert user == send_as
        assert request.headers["Authorization"] == f"Bearer ya29.SECRET-{user}"
        with self.lock:
            if self.queue:
                return self.queue.pop(0)
        if request.method == "GET":
            self.gets.append(user)
            if user not in self.store:
                return httpx.Response(404, json={"error": {"code": 404, "status": "NOT_FOUND"}})
            return httpx.Response(200, json=self.store[user])
        assert request.method == "PATCH", "writes must use sendAs.patch, never PUT/update"
        body = json.loads(request.content)
        with self.lock:
            self.patches.append((user, body))
        if user in self.put_fail:
            code = self.put_fail[user]
            return httpx.Response(code, json={"error": {"code": code, "status": "FAILED_PRECONDITION"}})
        sig = body["signature"]
        if self.mutate:
            sig = self.mutate(sig)
        res = dict(self.store[user])
        res.update({k: v for k, v in body.items() if k != "signature"})
        res["signature"] = sig
        self.store[user] = res
        return httpx.Response(200, json=res)


@pytest.fixture()
def key_file(tmp_path):
    path = tmp_path / "gmail-sa.json"
    path.write_text(
        json.dumps(
            {
                "type": "service_account",
                "client_email": "signops-push@customer.iam.gserviceaccount.com",
                "private_key_id": "kid-push",
                "private_key": key_pem(make_key()).decode(),
                "token_uri": "https://evil.example/token",
            }
        )
    )
    path.chmod(0o600)
    return path


@pytest.fixture()
def env(client, monkeypatch, key_file):
    monkeypatch.setenv("GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE", str(key_file))
    enable_admin_session(client, monkeypatch)
    return client


def seed(n=3, extra=True):
    """n active Google users, plus (optionally) users that must never be pushed."""
    import app.db as dbmod
    from app import models, services

    db = dbmod.SessionLocal()
    org = services.get_or_bootstrap_org(db)
    emails = []
    for i in range(n):
        e = f"user{i}@acme.example"
        emails.append(e)
        db.add(
            models.Employee(
                organization_id=org.id, email=e, first_name=f"User{i}", last_name="Test",
                job_title="Engineer", source="google", external_id=f"g{i}", active=True,
            )
        )
    if extra:
        db.add(models.Employee(organization_id=org.id, email="csv@acme.example", source="csv"))
        db.add(
            models.Employee(
                organization_id=org.id, email="left@acme.example", source="google",
                external_id="gx", active=False,
            )
        )
        db.add(
            models.Employee(
                organization_id=org.id, email="m365@acme.example", source="m365", external_id="m1"
            )
        )
    db.commit()
    ids = {e.email: e.id for e in db.query(models.Employee).all()}
    db.close()
    return emails, ids


def add_group(member_emails, source="google", kind="group"):
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    org_id = db.query(models.Organization).first().id
    g = models.DirectoryGroup(organization_id=org_id, source=source, external_id=f"grp-{source}-{kind}", kind=kind, name="Sales")
    db.add(g)
    db.flush()
    for e in member_emails:
        emp = db.query(models.Employee).filter_by(email=e).first()
        db.add(models.DirectoryGroupMember(group_id=g.id, employee_id=emp.id))
    db.commit()
    gid = g.id
    db.close()
    return gid


@pytest.fixture()
def gmail(monkeypatch):
    holder = {"sleeps": []}

    def install(fake):
        def factory():
            return GmailDeployProvider(
                client=httpx.Client(transport=httpx.MockTransport(fake)),
                sleep=holder["sleeps"].append,
            )

        monkeypatch.setattr("app.gmail_push.get_gmail_provider", factory)
        holder["fake"] = fake
        return fake

    holder["install"] = install
    return holder


def preview(client, **body):
    body.setdefault("target", "all")
    return client.post("/api/gmail/preview", json=body, headers=AUTH)


def push(client, run_id, confirm):
    return client.post(f"/api/gmail/runs/{run_id}/push", json={"confirm": confirm}, headers=AUTH)


# ---- access control --------------------------------------------------------


def test_gmail_endpoints_need_signed_in_admin(client, monkeypatch, key_file):
    monkeypatch.setenv("GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE", str(key_file))
    from app.config import get_settings
    get_settings.cache_clear()
    assert client.get("/api/gmail/status").status_code in {401, 503}
    for method, path in [
        ("get", "/api/gmail/status"),
        ("post", "/api/gmail/preview"),
        ("post", "/api/gmail/runs/1/push"),
        ("get", "/api/gmail/runs"),
        ("get", "/api/gmail/runs/1"),
    ]:
        assert getattr(client, method)(path, headers={"Authorization": f"Bearer {ADMIN}"}).status_code == 401
    enable_admin_session(client, monkeypatch)
    assert client.get("/api/gmail/status").status_code == 200
    # Bearer leftovers are still refused even with a valid session.
    assert client.get("/api/gmail/status", headers={"Authorization": f"Bearer {ADMIN}"}).status_code == 401


def test_gmail_key_alone_does_not_open_console(client, monkeypatch, key_file):
    monkeypatch.setenv("GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE", str(key_file))
    from app.config import get_settings

    get_settings.cache_clear()
    assert client.get("/api/employees").status_code in {401, 503}


def test_status_lists_scope_and_env_names_only(env, key_file):
    seed()
    body = env.get("/api/gmail/status", headers=AUTH).json()
    assert body["configured"] is True
    assert body["permissions"] == [GMAIL_SCOPE]
    assert body["key_env"] == "GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE"
    assert body["eligible_users"] == 3
    assert str(key_file) not in json.dumps(body)


def test_not_configured_is_clear(client, monkeypatch):
    enable_admin_session(client, monkeypatch)
    res = preview(client)
    assert res.status_code == 400 and "GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE" in res.json()["detail"]


# ---- preview ---------------------------------------------------------------


def test_preview_shows_diff_and_writes_nothing(env, gmail):
    emails, _ = seed()
    fake = gmail["install"](FakeGmail(emails))
    res = preview(env)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["run"]["status"] == "previewed"
    assert body["confirm_required"] == 3
    assert sorted(i["email"] for i in body["items"]) == emails  # csv, inactive, m365 excluded
    item = body["items"][0]
    assert item["action"] == "update"
    assert any(line.startswith("-") and "Old signature" in line for line in item["diff"])
    assert item["email"] == emails[0]
    assert any(line.startswith("+") and "User0 Test" in line for line in item["diff"])
    assert fake.patches == []
    # One impersonated token per user, gmail.settings.basic only.
    assert sorted(fake.subjects) == emails
    assert set(fake.scopes) == {GMAIL_SCOPE}
    assert "SECRET" not in res.text


def test_targets_group_and_single_user(env, gmail):
    emails, ids = seed()
    gmail["install"](FakeGmail(emails))
    gid = add_group([emails[0], emails[2], "csv@acme.example", "left@acme.example"])
    res = preview(env, target="group", group_id=gid)
    assert sorted(i["email"] for i in res.json()["items"]) == [emails[0], emails[2]]
    res = preview(env, target="user", employee_id=ids[emails[1]])
    assert [i["email"] for i in res.json()["items"]] == [emails[1]]


@pytest.mark.parametrize("who", ["csv@acme.example", "left@acme.example", "m365@acme.example"])
def test_single_user_must_be_active_google_user(env, gmail, who):
    emails, ids = seed()
    fake = gmail["install"](FakeGmail(emails))
    res = preview(env, target="user", employee_id=ids[who])
    assert res.status_code == 400
    assert fake.gets == []


def test_non_google_group_and_bad_target_rejected(env, gmail):
    emails, _ = seed()
    gmail["install"](FakeGmail(emails))
    gid = add_group(["m365@acme.example"], source="m365")
    assert preview(env, target="group", group_id=gid).status_code == 400
    assert preview(env, target="group").status_code == 400
    assert preview(env, target="group", group_id=999).status_code == 404
    assert preview(env, target="everyone").status_code == 422


# ---- push ------------------------------------------------------------------


def test_push_requires_exact_confirmation_then_updates(env, gmail):
    emails, _ = seed()
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    assert push(env, run["id"], 2).status_code == 400
    assert fake.patches == []
    res = push(env, run["id"], 3)
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["run"]["status"] == "completed"
    assert out["run"]["updated"] == 3 and out["run"]["failed"] == 0
    assert {r["outcome"] for r in out["results"]} == {"updated"}
    for user, body in fake.patches:
        # sendAs.patch with exactly one key: nothing but the signature is ever written.
        assert list(body) == ["signature"]
        assert fake.store[user]["displayName"] == f"Name {user}"
        assert "<script" not in body["signature"]
        assert fake.store[user]["signature"] == body["signature"]
    # A preview is single use.
    assert push(env, run["id"], 3).status_code == 409


def test_unchanged_mailboxes_are_skipped_even_after_gmail_rewrites_html(env, gmail):
    emails, _ = seed()
    fake = gmail["install"](FakeGmail(emails))
    fake.mutate = lambda sig: f'<div dir="ltr">{sig}</div>'  # Gmail-style rewrite on save
    run = preview(env).json()["run"]
    push(env, run["id"], 3)
    patches_before = len(fake.patches)
    again = preview(env).json()
    assert {i["action"] for i in again["items"]} == {"unchanged"}
    assert again["confirm_required"] == 0
    assert push(env, again["run"]["id"], 0).status_code == 400  # nothing to push
    assert len(fake.patches) == patches_before


def test_mailbox_already_current_at_push_time_is_not_rewritten(env, gmail):
    emails, _ = seed(1, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    # Someone else already applied the same signature between preview and push.
    from app.gmail_push import desired_signature
    import app.db as dbmod
    from app import models, services

    db = dbmod.SessionLocal()
    emp = db.query(models.Employee).filter_by(email=emails[0]).first()
    fake.store[emails[0]]["signature"] = desired_signature(db, services.get_or_bootstrap_org(db), emp).html
    db.close()
    out = push(env, run["id"], 1).json()
    assert out["results"][0]["outcome"] == "unchanged"
    assert fake.patches == []


def test_user_changed_since_preview_is_skipped(env, gmail):
    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    db.query(models.Employee).filter_by(email=emails[0]).first().job_title = "Director"
    db.commit()
    db.close()
    out = push(env, run["id"], 2).json()
    by = {r["email"]: r for r in out["results"]}
    assert by[emails[0]]["outcome"] == "skipped" and by[emails[0]]["error_code"] == "changed_since_preview"
    assert by[emails[1]]["outcome"] == "updated"
    assert [u for u, _ in fake.patches] == [emails[1]]


def test_partial_failures_are_recorded_and_audited(env, gmail):
    emails, _ = seed(5, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    fake.put_fail[emails[1]] = 400
    run = preview(env).json()["run"]
    out = push(env, run["id"], 5).json()
    assert out["run"]["status"] == "completed"
    assert out["run"]["updated"] == 4 and out["run"]["failed"] == 1
    failed = [r for r in out["results"] if r["outcome"] == "failed"]
    assert failed[0]["email"] == emails[1] and failed[0]["error_code"] == "gmail_bad_request"
    audit = env.get("/api/audit", headers=AUTH).json()
    details = [a["detail"] for a in audit if a["action"] == "gmail_signature_push"]
    assert any(f"email={emails[1]} result=failed code=gmail_bad_request" in d for d in details)
    assert sum("result=updated" in d for d in details) == 4
    assert any(a["action"] == "gmail_push" and "status=completed" in a["detail"] for a in audit)


def test_run_stops_at_failure_threshold(env, gmail, monkeypatch):
    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "1")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(8, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    for e in emails:
        fake.put_fail[e] = 400
    run = preview(env).json()["run"]
    out = push(env, run["id"], 8).json()
    assert out["run"]["status"] == "stopped"
    assert out["run"]["error_code"] == "failure_threshold"
    assert out["run"]["failed"] == 3  # max(3, 10% of 8)
    assert out["run"]["not_attempted"] == 5
    assert len(fake.patches) == 3


def test_failure_threshold_is_configurable(monkeypatch):
    from app.config import get_settings
    from app.gmail_push import failure_threshold

    monkeypatch.setenv("GMAIL_PUSH_MAX_FAILURE_PCT", "25")
    get_settings.cache_clear()
    assert failure_threshold(100) == 25
    assert failure_threshold(4) == 3
    get_settings.cache_clear()


def test_dwd_not_authorized_preview_returns_403_with_code(env, gmail):
    emails, _ = seed()
    fake = gmail["install"](FakeGmail(emails))
    fake.token_response = httpx.Response(
        401, json={"error": "unauthorized_client", "error_description": "Client is unauthorized"}
    )
    res = preview(env)
    assert res.status_code == 403
    detail = res.json()["detail"]
    assert detail["code"] == "dwd_not_authorized"
    assert "gmail.settings.basic" in detail["message"] and "API controls" in detail["message"]
    assert fake.patches == []
    assert env.get("/api/gmail/runs", headers=AUTH).json() == []


def test_dwd_revoked_between_preview_and_push_stops_run(env, gmail, monkeypatch):
    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "1")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(4, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    fake.token_response = httpx.Response(401, json={"error": "unauthorized_client"})
    res = push(env, run["id"], 4)
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "dwd_not_authorized"
    assert res.json()["detail"]["run_id"] == run["id"]  # UI loads partial results from this
    detail = env.get(f"/api/gmail/runs/{run['id']}", headers=AUTH).json()
    assert detail["run"]["status"] == "stopped" and detail["run"]["error_code"] == "dwd_not_authorized"
    assert detail["run"]["failed"] == 1 and detail["run"]["not_attempted"] == 3
    assert fake.patches == []


def test_throttling_is_retried_with_backoff(env, gmail):
    emails, _ = seed(1, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    fake.queue = [
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.Response(503),
        httpx.Response(403, json={"error": {"code": 403, "errors": [{"reason": "userRateLimitExceeded"}]}}),
    ]
    out = push(env, run["id"], 1).json()
    assert out["run"]["updated"] == 1
    assert gmail["sleeps"][0] == 2.0 and len(gmail["sleeps"]) == 3


def test_persistent_rate_limit_is_a_per_user_failure(env, gmail):
    emails, _ = seed(1, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    fake.queue = [httpx.Response(429, headers={"Retry-After": "0"}) for _ in range(6)]
    out = push(env, run["id"], 1).json()
    assert out["results"][0]["outcome"] == "failed"
    assert out["results"][0]["error_code"] == "rate_limited"


def test_read_errors_are_reported_and_excluded_from_push(env, gmail):
    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    del fake.store[emails[0]]  # 404
    fake.store[emails[1]]["isPrimary"] = False
    items = {i["email"]: i for i in preview(env).json()["items"]}
    assert items[emails[0]]["action"] == "error" and items[emails[0]]["error_code"] == "send_as_not_found"
    assert items[emails[1]]["error_code"] == "not_primary_send_as"


def test_expired_preview_cannot_be_pushed(env, gmail):
    emails, _ = seed(1, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    import datetime

    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    db.get(models.SignaturePushRun, run["id"]).expires_at = datetime.datetime.now(
        datetime.timezone.utc
    ) - datetime.timedelta(minutes=1)
    db.commit()
    db.close()
    assert push(env, run["id"], 1).status_code == 409
    assert fake.patches == []


# ---- validation ------------------------------------------------------------


def _set_logo(url, provider="url"):
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    org = db.query(models.Organization).first()
    asset = models.Asset(organization_id=org.id, provider=provider, filename="logo.png", public_url=url)
    db.add(asset)
    db.flush()
    org.logo_asset_id = asset.id
    db.commit()
    db.close()


def test_http_image_blocks_push(env, gmail):
    # A local asset's URL comes from PUBLIC_BASE_URL, which can be http:// on a dev install; the
    # Gmail check still blocks it. (An http:// registered-URL logo never renders: see below.)
    emails, _ = seed(1, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    _set_logo("http://cdn.acme.example/logo.png", provider="local")
    body = preview(env).json()
    assert body["items"][0]["action"] == "blocked"
    assert "image_not_https" in body["items"][0]["error_code"]
    assert body["confirm_required"] == 0
    assert fake.gets == []


def test_http_url_logo_is_left_out_not_pushed(env, gmail):
    emails, _ = seed(1, extra=False)
    gmail["install"](FakeGmail(emails))
    _set_logo("http://cdn.acme.example/logo.png")
    item = preview(env).json()["items"][0]
    assert item["action"] != "blocked", item
    assert "cdn.acme.example" not in json.dumps(item)


def test_oversized_signature_blocks_push(env, gmail):
    emails, _ = seed(1, extra=False)
    gmail["install"](FakeGmail(emails))
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    db.query(models.LegalNotice).first().body_html = "Confidential. " * 900
    db.commit()
    db.close()
    item = preview(env).json()["items"][0]
    assert item["action"] == "blocked" and "signature_too_large" in item["error_code"]


def test_legal_html_is_sanitized_before_push(env, gmail):
    emails, _ = seed(1, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    db.query(models.LegalNotice).first().body_html = (
        'Notice <script>steal()</script><a href="javascript:x()">x</a>'
        '<img src="https://cdn.acme.example/seal.png" onerror="bad()">'
    )
    db.commit()
    db.close()
    body = preview(env).json()
    assert body["items"][0]["action"] == "update"
    assert "removed_script" in body["items"][0]["warnings"]
    push(env, body["run"]["id"], 1)
    sig = fake.patches[0][1]["signature"]
    assert "<script" not in sig and "javascript:" not in sig and "onerror" not in sig
    assert 'src="https://cdn.acme.example/seal.png"' in sig


def test_render_never_pushes_even_if_deploy_provider_is_gmail(env, gmail, monkeypatch):
    emails, ids = seed(1, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    monkeypatch.setenv("DEPLOY_PROVIDER", "gmail")
    from app.config import get_settings

    get_settings.cache_clear()
    res = env.get(f"/api/employees/{ids[emails[0]]}/signature", headers=AUTH)
    assert res.status_code == 400
    assert fake.gets == [] and fake.patches == []


# ---- secrets and personal data ---------------------------------------------


def test_no_secrets_or_signature_bodies_in_responses_logs_or_audit(env, gmail, caplog, key_file):
    caplog.set_level(logging.DEBUG)
    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    fake.put_fail[emails[1]] = 500
    run_res = preview(env)
    push_res = push(env, run_res.json()["run"]["id"], 2)
    runs = env.get("/api/gmail/runs", headers=AUTH)
    detail = env.get(f"/api/gmail/runs/{run_res.json()['run']['id']}", headers=AUTH)
    audit = env.get("/api/audit", headers=AUTH)
    key_text = json.loads(key_file.read_text())["private_key"]
    secrets = ["ya29.SECRET", "BEGIN PRIVATE KEY", key_text[40:80], ADMIN] + fake.assertions
    for text in [push_res.text, runs.text, detail.text, audit.text, caplog.text]:
        for s in secrets:
            assert s not in text
    # Signature HTML (old or new) never lands in logs, audit, or stored run results.
    for text in [caplog.text, audit.text, detail.text, runs.text]:
        assert "PRIVATE-OLD-SIG" not in text
        assert "<table" not in text and "555 0100" not in text


# ---- adapter port ----------------------------------------------------------


def test_deploy_port_single_mailbox(tmp_path, key_file):
    from app.config import Settings

    fake = FakeGmail(["solo@acme.example"])
    provider = GmailDeployProvider(
        Settings(gmail_push_service_account_key_file=str(key_file)),
        client=httpx.Client(transport=httpx.MockTransport(fake)),
        sleep=lambda s: None,
    )
    first = provider.deploy_html(email="solo@acme.example", html="<b>Solo</b>")
    assert first.mode == "pushed" and fake.store["solo@acme.example"]["signature"] == "<b>Solo</b>"
    assert provider.deploy_html(email="solo@acme.example", html="<b>Solo</b>").mode == "unchanged"
    assert provider.deploy_html(email="solo@acme.example", html='<img src="http://x/y.png">').mode == "blocked"
    assert len(fake.patches) == 1


# ---- review fixes ------------------------------------------------------------


def _audit_details(client, action="gmail_signature_push"):
    return [a["detail"] for a in client.get("/api/audit", headers=AUTH).json() if a["action"] == action]


def _one_at_a_time(monkeypatch):
    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "1")
    from app.config import get_settings

    get_settings.cache_clear()


def test_patch_never_overwrites_settings_changed_after_the_read(env, gmail):
    emails, _ = seed(1, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    # The user renames themselves and sets a reply-to after SignOps read the mailbox.
    fake.store[emails[0]]["displayName"] = "Renamed By User"
    fake.store[emails[0]]["replyToAddress"] = "assistant@acme.example"
    push(env, run["id"], 1)
    assert [list(body) for _, body in fake.patches] == [["signature"]]
    assert fake.store[emails[0]]["displayName"] == "Renamed By User"
    assert fake.store[emails[0]]["replyToAddress"] == "assistant@acme.example"


def test_non_json_gmail_response_is_a_recorded_failure_not_a_crash(env, gmail, monkeypatch):
    """Devin's repro: user0 written, then user1's sendAs.get is 200 with a non-JSON body."""
    _one_at_a_time(monkeypatch)
    emails, _ = seed(3, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    real = fake.__call__

    def handler(request):
        if request.method == "GET" and emails[1] in str(request.url):
            return httpx.Response(200, content=b"<html>not json</html>")
        return real(request)

    gmail["install"](handler)
    out = push(env, run["id"], 3).json()
    by = {r["email"]: r for r in out["results"]}
    assert by[emails[0]]["outcome"] == "updated"
    assert by[emails[1]]["outcome"] == "failed" and by[emails[1]]["error_code"] == "gmail_bad_response"
    assert by[emails[2]]["outcome"] == "updated"
    assert out["run"]["status"] == "completed"
    details = _audit_details(env)
    assert sum("result=updated" in d for d in details) == 2
    assert any(f"email={emails[1]} result=failed code=gmail_bad_response" in d for d in details)


def test_unexpected_worker_error_stops_run_and_keeps_earlier_writes_audited(env, gmail, monkeypatch):
    _one_at_a_time(monkeypatch)
    emails, _ = seed(3, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    real_get = GmailDeployProvider.get_primary_send_as

    def flaky(self, email):
        if email == emails[1]:
            raise RuntimeError("boom with PRIVATE-DETAIL")
        return real_get(self, email)

    monkeypatch.setattr(GmailDeployProvider, "get_primary_send_as", flaky)
    res = push(env, run["id"], 3)
    out = res.json()
    assert out["run"]["status"] == "stopped" and out["run"]["error_code"] == "unexpected_error"
    by = {r["email"]: r for r in out["results"]}
    assert by[emails[0]]["outcome"] == "updated"
    assert by[emails[1]]["outcome"] == "failed" and by[emails[1]]["error_code"] == "unexpected_error"
    assert by[emails[2]]["outcome"] == "not_attempted"
    assert [u for u, _ in fake.patches] == [emails[0]]
    assert any(f"email={emails[0]} result=updated" in d for d in _audit_details(env))
    assert "PRIVATE-DETAIL" not in res.text


def test_crash_in_result_handling_still_ends_run_and_audits_the_write(env, gmail, monkeypatch, caplog):
    _one_at_a_time(monkeypatch)
    emails, _ = seed(3, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]

    def broken_state(*args, **kwargs):
        raise RuntimeError("db exploded PRIVATE-DETAIL")

    monkeypatch.setattr("app.gmail_push._record_state", broken_state)
    res = push(env, run["id"], 3)
    assert res.status_code == 200
    out = res.json()
    assert out["run"]["status"] == "failed" and out["run"]["error_code"] == "unexpected_error"
    by = {r["email"]: r for r in out["results"]}
    assert by[emails[0]]["outcome"] == "updated"  # the write that happened is recorded
    assert {by[e]["outcome"] for e in emails[1:]} == {"not_attempted"}
    assert [u for u, _ in fake.patches] == [emails[0]]
    assert any(f"email={emails[0]} result=updated" in d for d in _audit_details(env))
    assert any("status=failed" in d for d in _audit_details(env, "gmail_push"))
    assert "PRIVATE-DETAIL" not in res.text and "PRIVATE-DETAIL" not in caplog.text
    # And it is not stuck: the run reads back as failed.
    assert env.get(f"/api/gmail/runs/{run['id']}", headers=AUTH).json()["run"]["status"] == "failed"


def test_plan_cannot_be_replayed_from_a_stale_session(env, gmail):
    """Two sessions load the same previewed run; only the first push may claim it."""
    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    import app.db as dbmod
    from app import gmail_push, models, services

    s1, s2 = dbmod.SessionLocal(), dbmod.SessionLocal()
    try:
        org1, org2 = services.get_or_bootstrap_org(s1), services.get_or_bootstrap_org(s2)
        assert s1.get(models.SignaturePushRun, run_id).status == "previewed"
        assert s2.get(models.SignaturePushRun, run_id).status == "previewed"  # now stale in s2
        first = gmail_push.push(s1, org1, gmail_push.get_gmail_provider(), run_id, confirm=2)
        assert first.status == "completed"
        with pytest.raises(gmail_push.PushRequestError) as exc:
            gmail_push.push(s2, org2, gmail_push.get_gmail_provider(), run_id, confirm=2)
        assert exc.value.status == 409
    finally:
        s1.close()
        s2.close()
    assert len(fake.patches) == 2


def test_concurrent_double_submit_pushes_once(env, gmail):
    emails, _ = seed(3, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    real = fake.__call__

    def slow(request):
        import time

        time.sleep(0.02)
        return real(request)

    gmail["install"](slow)
    import app.db as dbmod
    from app import gmail_push, services

    start = threading.Barrier(2)
    outcomes: list[str] = []

    def submit():
        db = dbmod.SessionLocal()
        try:
            org = services.get_or_bootstrap_org(db)
            start.wait()
            run = gmail_push.push(db, org, gmail_push.get_gmail_provider(), run_id, confirm=3)
            outcomes.append(run.status)
        except (gmail_push.PushRequestError, gmail_push.PushInProgress):
            outcomes.append("rejected")
        finally:
            db.close()

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["completed", "rejected"]
    assert len(fake.patches) == 3
    # A sequential replay through the API is refused too.
    assert push(env, run_id, 3).status_code == 409


def test_claim_is_atomic_at_the_database(env, gmail):
    from app import gmail_push

    emails, _ = seed(1, extra=False)
    gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        gmail_push._claim(db, run_id)
        with pytest.raises(gmail_push.PushRequestError) as exc:
            gmail_push._claim(db, run_id)
        assert exc.value.status == 409 and "already used" in str(exc.value)
    finally:
        db.close()


def test_http_links_block_push_by_default_and_can_be_allowed(env, gmail, monkeypatch):
    emails, _ = seed(1, extra=False)
    gmail["install"](FakeGmail(emails))
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    # Generated person/org/CTA links are https-only (render.py drops the rest); an http link
    # can still come from IT-authored legal notice HTML, which this setting governs.
    db.query(models.LegalNotice).first().body_html = 'See <a href="http://acme.example/terms">terms</a>.'
    db.commit()
    db.close()
    item = preview(env).json()["items"][0]
    assert item["action"] == "blocked" and "http_link_not_allowed" in item["error_code"]
    monkeypatch.setenv("GMAIL_BLOCK_HTTP_LINKS", "false")
    from app.config import get_settings

    get_settings.cache_clear()
    item = preview(env).json()["items"][0]
    assert item["action"] == "update" and "http_link" in item["warnings"]


def test_http_org_website_is_dropped_not_blocking(env, gmail):
    emails, _ = seed(1, extra=False)
    gmail["install"](FakeGmail(emails))
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    db.query(models.Organization).first().website_url = "http://acme.example"
    db.commit()
    db.close()
    item = preview(env).json()["items"][0]
    assert item["action"] != "blocked" and "http_link" not in item.get("warnings", [])


def test_main_loop_crash_keeps_real_outcome_of_drained_in_flight_writes(env, gmail, monkeypatch):
    """Two mailboxes in flight; handling the first result crashes. The second write still
    happens and must be counted as updated (not not_attempted) with its audit event."""
    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "2")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(3, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run = preview(env).json()["run"]
    both_writing = threading.Barrier(2, timeout=5)
    real = fake.__call__

    def handler(request):
        if request.method == "PATCH":
            both_writing.wait()  # both writes are past the stop checks before either returns
        return real(request)

    gmail["install"](handler)

    def broken_state(*args, **kwargs):
        raise RuntimeError("crash while recording state")

    monkeypatch.setattr("app.gmail_push._record_state", broken_state)
    res = push(env, run["id"], 3)
    assert res.status_code == 200
    out = res.json()
    assert out["run"]["status"] == "failed" and out["run"]["error_code"] == "unexpected_error"
    assert len(fake.patches) == 2
    written = {u for u, _ in fake.patches}
    by = {r["email"]: r for r in out["results"]}
    assert {e for e in emails if by[e]["outcome"] == "updated"} == written
    assert [by[e]["outcome"] for e in emails if e not in written] == ["not_attempted"]
    assert out["run"]["updated"] == 2 and out["run"]["not_attempted"] == 1 and out["run"]["failed"] == 0
    details = _audit_details(env)
    for e in written:
        assert sum(f"email={e} result=updated" in d for d in details) == 1
    assert any("status=failed updated=2" in d for d in _audit_details(env, "gmail_push"))


def test_push_refuses_while_another_worker_holds_the_push_lease(env, gmail):
    """Phase 2: one push at a time across workers (the app_leases "gmail_push" lease)."""
    import app.db as dbmod
    from app import gmail_push, leases

    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    other = leases.acquire(dbmod.engine, gmail_push.PUSH_LEASE, ttl=60, owner="worker-2")
    try:
        res = push(env, run_id, 2)
    finally:
        leases.release(dbmod.engine, other)
    assert res.status_code == 409 and fake.patches == []
    ok = push(env, run_id, 2)
    assert ok.status_code == 200, ok.text
    assert len(fake.patches) == 2


def test_push_stops_cleanly_when_it_loses_its_lease(env, gmail, monkeypatch):
    """Devin #32 follow-up 3: between per-mailbox writes the push checks the lease, and stops
    (audited) once it is lost: the mailbox in flight finishes, nothing new starts."""
    from sqlalchemy import text

    import app.db as dbmod
    from app import gmail_push, leases, models

    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "1")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(4, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    seen = {}
    original_acquire = leases.acquire

    def capture(*args, **kwargs):
        seen["lease"] = original_acquire(*args, **kwargs)
        return seen["lease"]

    monkeypatch.setattr(leases, "acquire", capture)

    def lose_after_first_write(sig):
        if not seen["lease"].lost.is_set():  # our lease expires and worker-2 takes it over
            with dbmod.engine.begin() as conn:
                conn.execute(text("UPDATE app_leases SET expires_at = 0 WHERE name = :n"), {"n": gmail_push.PUSH_LEASE})
            seen["other"] = original_acquire(dbmod.engine, gmail_push.PUSH_LEASE, ttl=60, owner="worker-2")
            seen["lease"].lost.set()  # what the heartbeat does when its renewal fails
        return sig

    fake.mutate = lose_after_first_write
    res = push(env, run_id, 4)
    assert res.status_code == 200, res.text
    out = res.json()["run"]
    assert out["status"] == "stopped" and out["error_code"] == "lease_lost"
    assert out["updated"] == 1 and out["not_attempted"] == 3 and out["failed"] == 0
    assert len(fake.patches) == 1
    db = dbmod.SessionLocal()
    try:
        actions = [a for (a,) in db.query(models.AuditEvent.action).order_by(models.AuditEvent.id)]
        lost = db.query(models.AuditEvent).filter_by(action="gmail_push_lease_lost").one()
        assert f"run={run_id}" in lost.detail
        assert actions.count("gmail_signature_push") == 1
        summary = db.query(models.AuditEvent).filter_by(action="gmail_push").order_by(models.AuditEvent.id.desc()).first()
        assert "status=stopped" in summary.detail and "code=lease_lost" in summary.detail
    finally:
        db.close()
    # worker-2's lease was not freed by our release on exit.
    assert leases.is_held(dbmod.engine, seen["other"])
    leases.release(dbmod.engine, seen["other"])


def _capture_push_lease(monkeypatch):
    """Record the lease the push acquires, and give a way for 'worker-2' to take it over."""
    from sqlalchemy import text

    import app.db as dbmod
    from app import gmail_push, leases

    seen = {}
    original_acquire = leases.acquire

    def capture(*args, **kwargs):
        lease = original_acquire(*args, **kwargs)
        seen.setdefault("lease", lease)
        return lease

    monkeypatch.setattr(leases, "acquire", capture)

    def take_over(set_lost_flag: bool):
        with dbmod.engine.begin() as conn:
            conn.execute(text("UPDATE app_leases SET expires_at = 0 WHERE name = :n"), {"n": gmail_push.PUSH_LEASE})
        seen["other"] = original_acquire(dbmod.engine, gmail_push.PUSH_LEASE, ttl=60, owner="worker-2")
        if set_lost_flag:
            seen["lease"].lost.set()  # what the heartbeat does when its renewal fails

    return seen, take_over


def _lease_lost_audits(run_id):
    import app.db as dbmod
    from app import models

    db = dbmod.SessionLocal()
    try:
        lost = [e.detail for e in db.query(models.AuditEvent).filter_by(action="gmail_push_lease_lost")]
        summary = db.query(models.AuditEvent).filter_by(action="gmail_push").order_by(models.AuditEvent.id.desc()).first()
        return lost, summary.detail if summary else ""
    finally:
        db.close()


@pytest.mark.parametrize("heartbeat_noticed", [True, False], ids=["lost-flag-set", "takeover-not-yet-noticed"])
def test_push_stops_as_lease_lost_when_the_last_mailbox_loses_it(env, gmail, monkeypatch, heartbeat_noticed):
    """Devin #32 re-review blocker: the lease is lost during the LAST mailbox's GET. The task
    returns not_attempted, the loop has nothing left to run, and the run must still end
    stopped/lease_lost with its audit entry (not 'completed'). Without the lost flag, only the
    synchronous is_held() check before update_signature can catch the takeover."""
    import app.db as dbmod
    from app import leases

    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "1")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    seen, take_over = _capture_push_lease(monkeypatch)
    gets = []

    def on_get_of_mailbox_2(request):
        if request.method == "GET" and request.url.host == "gmail.googleapis.com":
            gets.append(1)
            if len(gets) == 2:
                take_over(heartbeat_noticed)
        return None

    fake.hook = on_get_of_mailbox_2
    res = push(env, run_id, 2)
    assert res.status_code == 200, res.text
    out = res.json()["run"]
    assert out["status"] == "stopped" and out["error_code"] == "lease_lost", out
    assert out["updated"] == 1 and out["not_attempted"] == 1 and out["failed"] == 0
    assert len(fake.patches) == 1 and len(gets) == 2
    lost, summary = _lease_lost_audits(run_id)
    assert len(lost) == 1 and f"run={run_id}" in lost[0]
    assert "status=stopped" in summary and "code=lease_lost" in summary
    assert leases.is_held(dbmod.engine, seen["other"])  # worker-2 keeps its lease
    leases.release(dbmod.engine, seen["other"])


def test_push_stops_as_lease_lost_with_every_mailbox_in_flight(env, gmail, monkeypatch):
    """Same blocker with concurrency > 1: all three mailboxes are mid-GET when worker-2 takes
    over (the heartbeat has not noticed yet). None of them writes, and the run is lease_lost."""
    import app.db as dbmod
    from app import leases

    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "3")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(3, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    seen, take_over = _capture_push_lease(monkeypatch)
    # All three GETs meet here; one thread takes the lease over before any of them returns.
    barrier = threading.Barrier(3, action=lambda: take_over(False), timeout=30)

    def all_gets_meet(request):
        if request.method == "GET" and request.url.host == "gmail.googleapis.com":
            barrier.wait()
        return None

    fake.hook = all_gets_meet
    res = push(env, run_id, 3)
    assert res.status_code == 200, res.text
    out = res.json()["run"]
    assert out["status"] == "stopped" and out["error_code"] == "lease_lost", out
    assert out["updated"] == 0 and out["not_attempted"] == 3 and out["failed"] == 0
    assert fake.patches == []
    lost, _ = _lease_lost_audits(run_id)
    assert len(lost) == 1
    assert leases.is_held(dbmod.engine, seen["other"])
    leases.release(dbmod.engine, seen["other"])


def test_a_fatal_error_wins_over_a_lost_lease(env, gmail, monkeypatch):
    """Devin #32 nit (a): when a mailbox fails fatally (DWD revoked) and the lease is lost in
    the same run, the run keeps the fatal code so the API still answers 403
    dwd_not_authorized with its setup guidance. The lost lease is still audited."""
    import app.db as dbmod
    from app import leases

    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "1")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    seen, take_over = _capture_push_lease(monkeypatch)
    tokens = []

    def revoke_and_lose_on_first_token(request):
        if request.url.host == "oauth2.googleapis.com":
            tokens.append(1)
            if len(tokens) == 1:
                take_over(True)
                return httpx.Response(401, json={"error": "unauthorized_client"})
        return None

    fake.hook = revoke_and_lose_on_first_token
    res = push(env, run_id, 2)
    assert res.status_code == 403, res.text
    assert res.json()["detail"]["code"] == "dwd_not_authorized"
    detail = env.get(f"/api/gmail/runs/{run_id}", headers=AUTH).json()["run"]
    assert detail["status"] == "stopped" and detail["error_code"] == "dwd_not_authorized"
    assert detail["failed"] == 1 and detail["not_attempted"] == 1
    assert fake.patches == []
    lost, summary = _lease_lost_audits(run_id)
    assert len(lost) == 1 and f"run={run_id}" in lost[0]
    assert "code=dwd_not_authorized" in summary
    assert leases.is_held(dbmod.engine, seen["other"])
    leases.release(dbmod.engine, seen["other"])


def test_push_fails_closed_when_the_lease_check_hits_a_busy_database(env, gmail, monkeypatch):
    """Devin #32 nit: is_held() raising OperationalError (database locked past the busy timeout)
    must not be recorded as failed/unexpected_error. Ownership can't be confirmed, so nothing is
    written: the mailbox is not_attempted and the run stops as lease_lost."""
    from sqlalchemy.exc import OperationalError

    from app import leases

    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "1")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    checks = []

    def busy(engine, lease, **kwargs):
        checks.append(lease.name)
        raise OperationalError("SELECT 1 FROM app_leases", {}, Exception("database is locked"))

    monkeypatch.setattr(leases, "is_held", busy)
    res = push(env, run_id, 2)
    assert res.status_code == 200, res.text
    out = res.json()["run"]
    assert out["status"] == "stopped" and out["error_code"] == "lease_lost", out
    assert out["updated"] == 0 and out["failed"] == 0 and out["not_attempted"] == 2, out
    assert fake.patches == [] and checks
    lost, summary = _lease_lost_audits(run_id)
    assert len(lost) == 1 and "code=lease_lost" in summary


def test_push_reraises_a_non_busy_operational_error_from_the_lease_check(env, gmail, monkeypatch, caplog):
    """Devin #35 follow-up: only SQLite busy/locked is treated as "can't confirm the lease". Any
    other OperationalError (here a missing table) is a real fault: it is re-raised, the run stops
    as unexpected_error (not lease_lost), and Gmail is never written."""
    import sqlite3

    from sqlalchemy.exc import OperationalError

    from app import leases

    monkeypatch.setenv("GMAIL_PUSH_CONCURRENCY", "1")
    from app.config import get_settings

    get_settings.cache_clear()
    emails, _ = seed(2, extra=False)
    fake = gmail["install"](FakeGmail(emails))
    run_id = preview(env).json()["run"]["id"]
    checks = []

    def broken(engine, lease, **kwargs):
        checks.append(lease.name)
        raise OperationalError("SELECT 1 FROM app_leases", {},
                               sqlite3.OperationalError("no such table: app_leases PRIVATE-DETAIL"))

    monkeypatch.setattr(leases, "is_held", broken)
    res = push(env, run_id, 2)
    assert res.status_code == 200, res.text
    out = res.json()["run"]
    assert out["error_code"] == "unexpected_error", out
    assert out["updated"] == 0 and out["failed"] == 1 and out["not_attempted"] == 1, out
    assert fake.patches == [] and checks == ["gmail_push"]
    assert "PRIVATE-DETAIL" not in res.text and "PRIVATE-DETAIL" not in caplog.text
    assert "database busy" not in caplog.text
    lost, _summary = _lease_lost_audits(run_id)
    assert lost == []

