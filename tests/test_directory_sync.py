import logging

import httpx
import pytest
from sqlalchemy import create_engine, inspect, text

from app.providers.base import DirectoryGroup, DirectoryPerson, DirectorySnapshot

ADMIN = "admin-token-for-tests-0123456789abcdef"
SECRET = "m365-client-secret-DO-NOT-LEAK-9f8e7d"
ACCESS = "graph-access-token-DO-NOT-LEAK-1a2b3c"
AUTH = {"Authorization": f"Bearer {ADMIN}"}


class FakeProvider:
    name = "m365"

    def __init__(self):
        self.people = [
            DirectoryPerson(email="alex@acme.example", external_id="u1", first_name="Alex", last_name="Rivera",
                            display_name="Alex Rivera", job_title="Head of IT", department="IT", office="Chicago"),
            DirectoryPerson(email="jordan@acme.example", external_id="u2", display_name="Jordan Lee"),
        ]
        self.groups = [DirectoryGroup(external_id="g1", name="Sales", member_external_ids=["u1", "u2"])]

    def status(self):
        return {"provider": self.name, "label": "Fake", "configured": True, "auth_method": "certificate",
                "missing": [], "permissions": ["User.Read.All", "GroupMember.Read.All"], "warnings": []}

    def fetch(self):
        return DirectorySnapshot(provider=self.name, people=list(self.people), groups=list(self.groups), skipped=1)


@pytest.fixture()
def admin_env(monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", ADMIN)
    from app.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def fake(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"m365": provider})
    return provider


def _sync(client, allow=0, allow_shared=0):
    params = []
    if allow:
        params.append(f"allow_deactivations={allow}")
    if allow_shared:
        params.append(f"allow_shared_creates={allow_shared}")
    url = "/api/directory/sync/m365" + (f"?{'&'.join(params)}" if params else "")
    res = client.post(url, headers=AUTH)
    assert res.status_code == 200, res.text
    return res.json()


def _shared_person(i: int):
    return DirectoryPerson(
        email=f"u{i}@acme.example",
        external_id=f"u{i}",
        account_enabled=False,
        is_shared_mailbox=True,
    )


def test_create_shared_mailbox_admin_api(client, admin_env):
    body = {
        "email": "board@acme.example",
        "external_id": "aaaaaaaa-1111-2222-3333-444444444444",
        "display_name": "Board",
    }
    res = client.post("/api/employees/shared-mailbox", headers=AUTH, json=body)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["email"] == "board@acme.example"
    assert data["is_shared_mailbox"] is True
    assert data["source"] == "m365"
    dup = client.post("/api/employees/shared-mailbox", headers=AUTH, json=body)
    assert dup.status_code == 409


def test_directory_sync_exchange_step_mocked(client, admin_env, fake, monkeypatch):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    from app.config import get_settings

    get_settings.cache_clear()

    def fake_exchange(db, org, lease, lease_ttl=120, **kwargs):
        return "connected", 0, None

    monkeypatch.setattr(
        "app.providers.exchange_m365_readonly.run_exchange_delegate_step",
        fake_exchange,
    )
    run = _sync(client)
    assert run["status"] == "success"
    assert run["exchange_status"] == "connected"


def test_directory_endpoints_disabled_without_admin_token(client):
    res = client.get("/api/directory/status")
    assert res.status_code == 503
    assert "SIGNOPS_ADMIN_TOKEN" in res.json()["detail"]
    assert client.post("/api/directory/sync/m365").status_code == 503


def test_directory_endpoints_reject_missing_or_wrong_token(client, admin_env):
    assert client.get("/api/directory/status").status_code == 401
    assert client.get("/api/directory/status", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/directory/runs", headers={"Authorization": ADMIN}).status_code == 401
    assert client.get("/api/directory/status", headers=AUTH).status_code == 200


def test_sync_creates_then_is_idempotent(client, admin_env, fake):
    first = _sync(client)
    assert first["status"] == "success"
    assert (first["created"], first["updated"], first["skipped"], first["groups"]) == (2, 0, 1, 1)

    second = _sync(client)
    assert (second["created"], second["updated"], second["unchanged"], second["deactivated"]) == (0, 0, 2, 0)

    employees = client.get("/api/employees", headers=AUTH).json()
    assert len(employees) == 2
    alex = next(e for e in employees if e["email"] == "alex@acme.example")
    assert (alex["source"], alex["office"], alex["display_name"]) == ("m365", "Chicago", "Alex Rivera")
    assert alex["template_id"] is not None  # default template assigned

    groups = client.get("/api/directory/groups", headers=AUTH).json()
    assert groups == [{"id": groups[0]["id"], "external_id": "g1", "source": "m365", "kind": "group",
                       "name": "Sales", "email": "", "member_count": 2}]


def test_sync_updates_changes_and_deactivates_removed_users(client, admin_env, fake):
    _sync(client)
    fake.people[0].job_title = "CIO"
    fake.people = fake.people[:1]  # Jordan left the company
    fake.groups[0].member_external_ids = ["u1", "u2"]
    run = _sync(client)
    assert (run["updated"], run["deactivated"], run["unchanged"]) == (1, 1, 0)

    by_email = {e["email"]: e for e in client.get("/api/employees", headers=AUTH).json()}
    assert by_email["alex@acme.example"]["job_title"] == "CIO"
    assert by_email["jordan@acme.example"]["active"] is False
    assert client.get("/api/directory/groups", headers=AUTH).json()[0]["member_count"] == 1
    exported = client.get("/api/export/all", headers=AUTH).json()
    assert exported["count"] == 1  # inactive people are not exported

    # Jordan comes back: reactivated, not duplicated.
    fake.people.append(DirectoryPerson(email="jordan@acme.example", external_id="u2"))
    run = _sync(client)
    assert (run["created"], run["updated"]) == (0, 1)
    assert len(client.get("/api/employees", headers=AUTH).json()) == 2


def test_removed_groups_are_dropped(client, admin_env, fake):
    _sync(client)
    fake.groups = []
    assert _sync(client)["groups"] == 0
    assert client.get("/api/directory/groups", headers=AUTH).json() == []


def test_sync_adopts_csv_rows_by_email(client, admin_env, fake):
    csv = b"email,first_name,last_name,department\nalex@acme.example,Al,R,Old\n"
    client.post("/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}, headers=AUTH)
    run = _sync(client)
    assert (run["created"], run["updated"]) == (1, 1)
    alex = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "alex@acme.example")
    assert (alex["source"], alex["department"], alex["first_name"]) == ("m365", "IT", "Alex")


def test_sync_never_steals_rows_owned_by_another_directory(client, admin_env, fake, monkeypatch):
    _sync(client)
    other = FakeProvider()
    other.name = "google"
    other.people = [DirectoryPerson(email="alex@acme.example", external_id="google-1")]
    other.groups = []
    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"google": other})
    run = client.post("/api/directory/sync/google", headers=AUTH).json()
    assert (run["created"], run["conflicts"]) == (0, 1)


def test_empty_directory_result_does_not_wipe_roster(client, admin_env, fake):
    _sync(client)
    fake.people = []
    run = _sync(client)
    assert run["status"] == "failed"
    assert "would deactivate 2 of 2" in run["error"] and "Nothing was changed" in run["error"]
    assert all(e["active"] for e in client.get("/api/employees", headers=AUTH).json())


def test_synced_person_without_first_last_renders_display_name(client, admin_env, fake):
    _sync(client)
    jordan = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "jordan@acme.example")
    sig = client.get(f"/api/employees/{jordan['id']}/signature", headers=AUTH).json()
    assert "Jordan Lee" in sig["html"]


def test_unknown_provider_and_unconfigured_provider(client, admin_env, monkeypatch):
    assert client.post("/api/directory/sync/ldap", headers=AUTH).status_code == 404
    for name in ("M365_TENANT_ID", "M365_CLIENT_ID", "M365_CLIENT_SECRET", "M365_CLIENT_CERT_PATH"):
        monkeypatch.delenv(name, raising=False)
    res = client.post("/api/directory/sync/m365", headers=AUTH)
    assert res.status_code == 400
    assert "M365_TENANT_ID" in res.json()["detail"]


# ---- secrets never leave the server ---------------------------------------------------


def _graph_handler(fail_token: bool):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "login.microsoftonline.com":
            if fail_token:
                return httpx.Response(401, json={"error": "invalid_client", "error_description": f"secret {SECRET}"})
            return httpx.Response(200, json={"access_token": ACCESS, "expires_in": 3600})
        if request.url.path == "/v1.0/users":
            return httpx.Response(200, json={"value": [{"id": "u1", "mail": "alex@acme.example"}]})
        if request.url.path == "/v1.0/groups":
            return httpx.Response(200, json={"value": []})
        return httpx.Response(404)

    return handler


@pytest.mark.parametrize("fail_token", [False, True])
def test_secrets_and_tokens_never_in_responses_or_logs(client, admin_env, monkeypatch, caplog, fail_token):
    monkeypatch.setenv("M365_TENANT_ID", "tenant-guid-value")
    monkeypatch.setenv("M365_CLIENT_ID", "client-guid-value")
    monkeypatch.setenv("M365_CLIENT_SECRET", SECRET)
    from app.config import get_settings
    from app.providers.directory_m365 import Microsoft365DirectoryProvider

    get_settings.cache_clear()
    transport = httpx.MockTransport(_graph_handler(fail_token))
    monkeypatch.setattr(
        "app.directory_sync.get_sync_providers",
        lambda: {"m365": Microsoft365DirectoryProvider(client=httpx.Client(transport=transport), sleep=lambda s: None)},
    )
    caplog.set_level(logging.DEBUG)

    bodies = [
        client.post("/api/directory/sync/m365", headers=AUTH).text,
        client.get("/api/directory/status", headers=AUTH).text,
        client.get("/api/directory/runs", headers=AUTH).text,
        client.get("/api/audit", headers=AUTH).text,
        client.get("/api/providers", headers=AUTH).text,
    ]
    run = client.get("/api/directory/runs", headers=AUTH).json()[0]
    assert run["status"] == ("failed" if fail_token else "success")
    haystack = "\n".join(bodies) + "\n" + caplog.text
    for needle in (SECRET, ACCESS, ADMIN):
        assert needle not in haystack
    # Tenant/client IDs are identifiers, not secrets, but the API still never echoes them.
    assert "tenant-guid-value" not in "\n".join(bodies)
    assert "client-guid-value" not in "\n".join(bodies)


def test_settings_repr_masks_secrets(monkeypatch):
    monkeypatch.setenv("M365_CLIENT_SECRET", SECRET)
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", ADMIN)
    from app.config import Settings

    s = Settings(_env_file=None)
    assert SECRET not in repr(s) and ADMIN not in repr(s) and SECRET not in str(s.model_dump())


def test_init_db_adds_new_columns_to_existing_database(tmp_path, monkeypatch):
    import app.db as dbmod

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE organizations (id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL)"))
        conn.execute(text(
            "CREATE TABLE employees (id INTEGER PRIMARY KEY, organization_id INTEGER NOT NULL, "
            "email VARCHAR(320) NOT NULL, first_name VARCHAR(120) NOT NULL)"
        ))
        conn.execute(text("INSERT INTO organizations (id, name) VALUES (1, 'Acme')"))
        conn.execute(text("INSERT INTO employees VALUES (1, 1, 'a@x.com', 'A')"))
    monkeypatch.setattr(dbmod, "engine", engine)
    dbmod.init_db()
    cols = {c["name"] for c in inspect(engine).get_columns("employees")}
    assert {"display_name", "office", "company", "source", "external_id"} <= cols
    with engine.connect() as conn:
        assert conn.execute(text("SELECT source, external_id FROM employees")).one() == ("csv", "")


# ---- review fixes: mass-deactivation guard ----------------------------------------------


def _people(n, prefix="u"):
    return [DirectoryPerson(email=f"{prefix}{i}@acme.example", external_id=f"{prefix}{i}") for i in range(n)]


def _active(client):
    return sum(1 for e in client.get("/api/employees", headers=AUTH).json() if e["active"])


def test_partial_result_over_limit_changes_nothing(client, admin_env, fake):
    fake.people, fake.groups = _people(40), []
    assert _sync(client)["created"] == 40
    fake.people = fake.people[:20]  # e.g. role narrowed to one OU: half the tenant "vanishes"
    fake.people[0].job_title = "Changed"
    run = _sync(client)
    assert run["status"] == "failed"
    assert "would deactivate 20 of 40" in run["error"] and "allow_deactivations=20" in run["error"]
    assert _active(client) == 40
    titles = {e["email"]: e["job_title"] for e in client.get("/api/employees", headers=AUTH).json()}
    assert titles["u0@acme.example"] == ""  # no partial writes either


def test_deactivations_within_limit_proceed(client, admin_env, fake):
    fake.people, fake.groups = _people(100), []
    _sync(client)
    fake.people = fake.people[:90]  # 10 leavers == 10% of 100
    run = _sync(client)
    assert (run["status"], run["deactivated"]) == ("success", 10)


def test_limit_is_configurable(client, admin_env, fake, monkeypatch):
    monkeypatch.setenv("DIRECTORY_SYNC_MAX_DEACTIVATE_PCT", "50")
    from app.config import get_settings

    get_settings.cache_clear()
    fake.people, fake.groups = _people(40), []
    _sync(client)
    fake.people = fake.people[:20]
    assert _sync(client)["deactivated"] == 20


def test_explicit_override_allows_expected_removals(client, admin_env, fake):
    fake.people, fake.groups = _people(40), []
    _sync(client)
    fake.people = fake.people[:20]
    assert _sync(client, allow=19)["status"] == "failed"  # override must cover all of them
    run = _sync(client, allow=20)
    assert (run["status"], run["deactivated"]) == ("success", 20)
    assert _active(client) == 20


def test_all_conflict_or_missing_id_result_does_not_deactivate(client, admin_env, fake):
    fake.people, fake.groups = _people(3), []
    _sync(client)
    # Directory returns people, but none with a usable external_id.
    fake.people = [DirectoryPerson(email=f"u{i}@acme.example", external_id="") for i in range(3)]
    run = _sync(client)
    assert run["status"] == "failed" and "would deactivate 3 of 3" in run["error"]
    assert _active(client) == 3


def test_small_roster_can_lose_up_to_five(client, admin_env, fake):
    fake.people, fake.groups = _people(8), []
    _sync(client)
    fake.people = fake.people[:3]
    assert _sync(client)["deactivated"] == 5


# ---- review fixes: no writes on a failed fetch, single run, CSV vs synced rows ----------


def _graph_two_pages(fail_page_two: bool):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": ACCESS, "expires_in": 3600})
        if request.url.path == "/v1.0/users":
            if "skiptoken" in str(request.url):
                if fail_page_two:
                    return httpx.Response(400, json={"error": {"code": "BadRequest"}})
                return httpx.Response(200, json={"value": [{"id": "u2", "mail": "b@acme.example"}]})
            return httpx.Response(
                200,
                json={
                    "value": [{"id": "u1", "mail": "a@acme.example"}],
                    "@odata.nextLink": "https://graph.microsoft.com/v1.0/users?$skiptoken=2",
                },
            )
        if request.url.path == "/v1.0/groups":
            return httpx.Response(200, json={"value": []})
        return httpx.Response(404)

    return handler


def test_page_two_failure_writes_nothing(client, admin_env, monkeypatch):
    monkeypatch.setenv("M365_TENANT_ID", "t")
    monkeypatch.setenv("M365_CLIENT_ID", "c")
    monkeypatch.setenv("M365_CLIENT_SECRET", SECRET)
    from app.config import get_settings
    from app.providers.directory_m365 import Microsoft365DirectoryProvider

    get_settings.cache_clear()
    transport = httpx.MockTransport(_graph_two_pages(fail_page_two=True))
    monkeypatch.setattr(
        "app.directory_sync.get_sync_providers",
        lambda: {"m365": Microsoft365DirectoryProvider(client=httpx.Client(transport=transport), sleep=lambda s: None)},
    )
    run = client.post("/api/directory/sync/m365", headers=AUTH).json()
    assert run["status"] == "failed" and "BadRequest" in run["error"]
    assert client.get("/api/employees", headers=AUTH).json() == []
    assert client.get("/api/directory/groups", headers=AUTH).json() == []


def test_concurrent_sync_returns_409(client, admin_env, fake):
    from app import directory_sync

    assert directory_sync._sync_lock.acquire(blocking=False)
    try:
        res = client.post("/api/directory/sync/m365", headers=AUTH)
        assert res.status_code == 409
    finally:
        directory_sync._sync_lock.release()
    assert _sync(client)["status"] == "success"


# ---- Graph shared-mailbox heuristic (part A) ------------------------------------------


def test_new_shared_candidate_created_active(client, admin_env, fake):
    fake.people = [
        DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True),
        DirectoryPerson(
            email="board@acme.example",
            external_id="b1",
            account_enabled=False,
            is_shared_mailbox=True,
            display_name="Board",
        ),
    ]
    fake.groups = []
    run = _sync(client)
    assert (run["status"], run["created"], run["shared_created"]) == ("success", 2, 1)
    board = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "board@acme.example")
    assert (board["is_shared_mailbox"], board["active"], board["shared_mailbox_sync"]) == (True, True, "auto")


def test_existing_licensed_not_promoted_to_shared(client, admin_env, fake):
    fake.people = [
        DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True),
        DirectoryPerson(email="other@acme.example", external_id="u2", account_enabled=True),
    ]
    fake.groups = []
    _sync(client)
    fake.people = [
        DirectoryPerson(email="other@acme.example", external_id="u2", account_enabled=True),
        DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=False, is_shared_mailbox=True),
    ]
    run = _sync(client)
    assert (run["status"], run["deactivated"]) == ("success", 1)
    alex = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "alex@acme.example")
    assert (alex["is_shared_mailbox"], alex["active"]) == (False, False)


def test_small_org_all_disabled_fails_guard_not_wipe(client, admin_env, fake):
    """H1: with ≤5 people, limit is 5; raw returned_ids must not bypass empty effective_seen."""
    fake.people = [
        DirectoryPerson(email=f"u{i}@acme.example", external_id=f"u{i}", account_enabled=True)
        for i in range(4)
    ]
    fake.groups = []
    _sync(client)
    assert len(client.get("/api/employees", headers=AUTH).json()) == 4
    fake.people = [
        DirectoryPerson(
            email=f"u{i}@acme.example",
            external_id=f"u{i}",
            account_enabled=False,
            is_shared_mailbox=True,
        )
        for i in range(4)
    ]
    run = _sync(client)
    assert run["status"] == "failed"
    assert "would deactivate 4 of 4" in run["error"]
    active = [e for e in client.get("/api/employees", headers=AUTH).json() if e["active"]]
    assert len(active) == 4


def test_small_org_wipe_guard_still_fires_when_shared_mailbox_remains(client, admin_env, fake):
    """N2: one remaining shared mailbox must not let the guard deactivate every person."""
    fake.people = [
        DirectoryPerson(email=f"u{i}@acme.example", external_id=f"u{i}", account_enabled=True)
        for i in range(4)
    ] + [
        DirectoryPerson(
            email="board@acme.example",
            external_id="board",
            account_enabled=False,
            is_shared_mailbox=True,
        )
    ]
    fake.groups = []
    _sync(client, allow_shared=1)
    people = client.get("/api/employees", headers=AUTH).json()
    assert len(people) == 5
    fake.people = [
        DirectoryPerson(
            email=f"u{i}@acme.example",
            external_id=f"u{i}",
            account_enabled=False,
            is_shared_mailbox=True,
        )
        for i in range(4)
    ] + [
        DirectoryPerson(
            email="board@acme.example",
            external_id="board",
            account_enabled=False,
            is_shared_mailbox=True,
        )
    ]
    run = _sync(client)
    assert run["status"] == "failed"
    assert "would deactivate 4 of 5" in run["error"]
    active = [e for e in client.get("/api/employees", headers=AUTH).json() if e["active"]]
    assert len(active) == 5


def test_unknown_account_enabled_keeps_existing_row(client, admin_env, fake):
    """N3: missing/null accountEnabled must not deactivate an existing synced person."""
    fake.people = [
        DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True),
        DirectoryPerson(email="jordan@acme.example", external_id="u2", account_enabled=True),
    ]
    fake.groups = []
    _sync(client)
    fake.people = [
        DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=None),
        DirectoryPerson(email="jordan@acme.example", external_id="u2", account_enabled=True),
    ]
    run = _sync(client)
    assert run["status"] == "success"
    assert run["deactivated"] == 0
    people = {e["email"]: e for e in client.get("/api/employees", headers=AUTH).json()}
    assert people["alex@acme.example"]["active"] is True


def test_license_strip_guard_counts_effective_seen(client, admin_env, fake):
    fake.people = [
        DirectoryPerson(email=f"u{i}@acme.example", external_id=f"u{i}", account_enabled=True) for i in range(40)
    ]
    fake.groups = []
    _sync(client)
    # Half stay licensed; half become disabled unlicensed candidates (not effectively seen).
    fake.people = [
        DirectoryPerson(
            email=f"u{i}@acme.example",
            external_id=f"u{i}",
            account_enabled=i < 20,
            is_shared_mailbox=i >= 20,
        )
        for i in range(40)
    ]
    run = _sync(client)
    assert run["status"] == "failed"
    assert "would deactivate 20 of 40" in run["error"] and "allow_deactivations=20" in run["error"]
    assert _active(client) == 40


def test_exclude_never_keeps_disabled_candidate_active(client, admin_env, fake):
    fake.people = [
        DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True),
        DirectoryPerson(email="board@acme.example", external_id="b1", account_enabled=False, is_shared_mailbox=True),
    ]
    fake.groups = []
    _sync(client)
    board = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "board@acme.example")
    client.patch(
        f"/api/employees/{board['id']}",
        headers=AUTH,
        json={"shared_mailbox_sync": "exclude"},
    )
    run = _sync(client)
    assert run["deactivated"] == 1
    board = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "board@acme.example")
    assert board["active"] is False and board["is_shared_mailbox"] is True


def test_force_keeps_shared_without_heuristic(client, admin_env, fake):
    fake.people = [DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True)]
    fake.groups = []
    _sync(client)
    emp = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "alex@acme.example")
    client.patch(f"/api/employees/{emp['id']}", headers=AUTH, json={"shared_mailbox_sync": "force"})
    # Disabled but still licensed in Graph (heuristic misses); force keeps the row active.
    fake.people = [
        DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=False, is_shared_mailbox=False)
    ]
    run = _sync(client)
    assert run["deactivated"] == 0
    alex = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "alex@acme.example")
    assert (alex["is_shared_mailbox"], alex["active"]) == (True, True)


def test_reenable_clears_auto_shared_badge(client, admin_env, fake):
    fake.people = [
        DirectoryPerson(email="board@acme.example", external_id="b1", account_enabled=False, is_shared_mailbox=True)
    ]
    fake.groups = []
    _sync(client)
    fake.people = [DirectoryPerson(email="board@acme.example", external_id="b1", account_enabled=True)]
    _sync(client)
    board = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "board@acme.example")
    assert (board["is_shared_mailbox"], board["active"]) == (False, True)


def test_csv_conflict_with_new_shared_candidate(client, admin_env, fake):
    csv = b"email,first_name,last_name\nboard@acme.example,Board,Room\n"
    client.post("/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}, headers=AUTH)
    fake.people = [
        DirectoryPerson(email="board@acme.example", external_id="b1", account_enabled=False, is_shared_mailbox=True)
    ]
    fake.groups = []
    run = _sync(client)
    assert run["conflicts"] == 1 and run["created"] == 0
    rows = client.get("/api/employees", headers=AUTH).json()
    assert len(rows) == 1 and rows[0]["source"] == "csv"


def test_mass_create_shared_guard(client, admin_env, fake):
    fake.people = [DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True)]
    fake.groups = []
    _sync(client)
    fake.people = [DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True)] + [
        DirectoryPerson(
            email=f"s{i}@acme.example",
            external_id=f"s{i}",
            account_enabled=False,
            is_shared_mailbox=True,
        )
        for i in range(40)
    ]
    run = _sync(client)
    assert run["status"] == "failed" and "would create 40 new shared" in run["error"]
    assert len(client.get("/api/employees", headers=AUTH).json()) == 1


def test_allow_shared_creates_override(client, admin_env, fake):
    fake.people = [DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True)]
    fake.groups = []
    _sync(client)
    fake.people = [DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True)] + [
        DirectoryPerson(
            email=f"s{i}@acme.example",
            external_id=f"s{i}",
            account_enabled=False,
            is_shared_mailbox=True,
        )
        for i in range(6)
    ]
    run = _sync(client, allow_shared=6)
    assert (run["status"], run["shared_created"]) == ("success", 6)


def test_disabled_licensed_not_created(client, admin_env, fake):
    fake.people = [
        DirectoryPerson(email="alex@acme.example", external_id="u1", account_enabled=True),
        DirectoryPerson(email="leavers@acme.example", external_id="l1", account_enabled=False, is_shared_mailbox=False),
    ]
    fake.groups = []
    run = _sync(client)
    assert run["created"] == 1
    assert len(client.get("/api/employees", headers=AUTH).json()) == 1


def test_existing_shared_stays_active_while_seen(client, admin_env, fake):
    fake.people = [
        DirectoryPerson(email="board@acme.example", external_id="b1", account_enabled=False, is_shared_mailbox=True)
    ]
    fake.groups = []
    _sync(client)
    run = _sync(client)
    board = next(e for e in client.get("/api/employees", headers=AUTH).json() if e["email"] == "board@acme.example")
    assert (board["active"], board["is_shared_mailbox"], run["deactivated"]) == (True, True, 0)


def test_csv_import_does_not_touch_synced_rows_or_reactivate_leavers(client, admin_env, fake):
    _sync(client)
    fake.people = fake.people[:1]  # Jordan leaves
    _sync(client)
    csv = (
        b"email,first_name,last_name,job_title\n"
        b"alex@acme.example,Hacked,Name,Intern\n"
        b"jordan@acme.example,Jordan,Lee,Back\n"
        b"new@acme.example,New,Person,Temp\n"
    )
    res = client.post("/api/employees/import", files={"file": ("e.csv", csv, "text/csv")}, headers=AUTH)
    body = res.json()
    assert (body["created"], body["updated"], body["conflicts"]) == (1, 0, 2)
    by_email = {e["email"]: e for e in client.get("/api/employees", headers=AUTH).json()}
    assert by_email["alex@acme.example"]["first_name"] == "Alex"
    assert by_email["alex@acme.example"]["job_title"] == "Head of IT"
    assert by_email["jordan@acme.example"]["active"] is False
    assert by_email["new@acme.example"]["source"] == "csv"
