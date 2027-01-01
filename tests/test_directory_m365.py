import hashlib
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.config import Settings
from app.providers.directory_http import DirectoryAuthError, DirectoryError, b64url
from app.providers.directory_m365 import USER_SELECT, Microsoft365DirectoryProvider
from tests.directory_fixtures import decode_jwt, key_pem, make_key, self_signed_cert

SECRET = "m365-client-secret-DO-NOT-LEAK-9f8e7d"
ACCESS = "graph-access-token-DO-NOT-LEAK-1a2b3c"
TENANT = "11111111-2222-3333-4444-555555555555"
CLIENT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def settings(**overrides) -> Settings:
    base = dict(m365_tenant_id=TENANT, m365_client_id=CLIENT, m365_client_secret=SECRET)
    base.update(overrides)
    return Settings(_env_file=None, **base)


class Graph:
    """Fake Microsoft identity platform + Graph."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.token_forms: list[dict] = []
        self.users_pages = [
            {
                "value": [
                    {
                        "id": "u1",
                        "displayName": "Alex Rivera",
                        "givenName": "Alex",
                        "surname": "Rivera",
                        "jobTitle": "Head of IT",
                        "department": "IT",
                        "officeLocation": "Chicago",
                        "businessPhones": ["+1 555 0100"],
                        "mobilePhone": "+1 555 0101",
                        "mail": "Alex@Acme.example",
                        "companyName": "Acme",
                        "accountEnabled": True,
                        "userType": "Member",
                    },
                    {"id": "guest", "mail": "g@other.example", "userType": "Guest", "accountEnabled": True},
                ],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/users?$skiptoken=PAGE2",
            },
            {
                "value": [
                    # Missing optional attributes entirely, null phones.
                    {"id": "u2", "mail": "jordan@acme.example", "businessPhones": [], "mobilePhone": None},
                    {"id": "disabled", "mail": "old@acme.example", "accountEnabled": False},
                    {
                        "id": "sharedmb",
                        "mail": "board@acme.example",
                        "accountEnabled": False,
                        "assignedLicenses": [],
                        "displayName": "Board",
                    },
                    {"id": "nomail", "displayName": "Room 1", "mail": None},
                ]
            },
        ]
        self.queue: dict[str, list[httpx.Response]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        queued = self.queue.get(path)
        if queued:
            return queued.pop(0)
        if request.url.host == "login.microsoftonline.com":
            assert path == f"/{TENANT}/oauth2/v2.0/token"
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_forms.append(form)
            return httpx.Response(200, json={"access_token": ACCESS, "expires_in": 3599})
        assert request.headers["Authorization"] == f"Bearer {ACCESS}"
        assert request.method == "GET"
        if path == "/v1.0/users":
            if "skiptoken" in str(request.url):
                return httpx.Response(200, json=self.users_pages[1])
            return httpx.Response(200, json=self.users_pages[0])
        if path == "/v1.0/users/u1":
            return httpx.Response(200, json={"id": "u1"})
        if path == "/v1.0/groups":
            return httpx.Response(200, json={"value": [{"id": "g1", "displayName": "Sales", "mail": "Sales@acme.example"}]})
        if path == "/v1.0/groups/g1/transitiveMembers/microsoft.graph.user":
            return httpx.Response(
                200,
                json={
                    # The /microsoft.graph.user cast returns users only (nested groups flattened).
                    "value": [{"@odata.type": "#microsoft.graph.user", "id": "u1"}, {"id": ""}]
                },
            )
        return httpx.Response(404, json={"error": {"code": "NotFound"}})


def provider(graph: Graph, sleeps: list | None = None, **overrides):
    sleeps = sleeps if sleeps is not None else []
    return Microsoft365DirectoryProvider(
        settings(**overrides),
        client=httpx.Client(transport=httpx.MockTransport(graph)),
        sleep=sleeps.append,
    )


def test_fetch_pages_users_and_groups_with_minimal_select():
    graph = Graph()
    snap = provider(graph).fetch()

    assert [p.email for p in snap.people] == [
        "alex@acme.example",
        "jordan@acme.example",
        "old@acme.example",
        "board@acme.example",
    ]
    alex, jordan, old, board = snap.people
    assert (alex.first_name, alex.last_name, alex.display_name) == ("Alex", "Rivera", "Alex Rivera")
    assert (alex.job_title, alex.department, alex.office) == ("Head of IT", "IT", "Chicago")
    assert (alex.phone, alex.mobile, alex.company) == ("+1 555 0100", "+1 555 0101", "Acme")
    # Missing attributes come back as empty strings, not None.
    assert (jordan.first_name, jordan.phone, jordan.mobile, jordan.office) == ("", "", "", "")
    assert jordan.account_enabled is None
    assert snap.skipped == 2  # guest, no mailbox
    old = snap.people[2]
    assert (old.is_shared_mailbox, old.account_enabled) == (False, False)
    assert (board.is_shared_mailbox, board.account_enabled) == (True, False)

    assert len(snap.groups) == 1
    assert snap.groups[0].email == "sales@acme.example"
    assert snap.groups[0].member_external_ids == ["u1"]

    first_users_call = next(c for c in graph.calls if c.url.path == "/v1.0/users")
    assert first_users_call.url.params["$select"] == USER_SELECT
    assert "assignedLicenses" in first_users_call.url.params["$select"]
    # One token for the whole run, and only GETs against Graph.
    assert len(graph.token_forms) == 1
    assert all(c.method == "GET" for c in graph.calls if c.url.host == "graph.microsoft.com")


def test_client_secret_token_request_uses_default_scope_only():
    graph = Graph()
    provider(graph).fetch()
    form = graph.token_forms[0]
    assert form["grant_type"] == "client_credentials"
    assert form["scope"] == "https://graph.microsoft.com/.default"
    assert form["client_id"] == CLIENT


@pytest.mark.parametrize("status", [429, 503])
def test_throttling_honors_retry_after(status):
    graph = Graph()
    graph.queue["/v1.0/users"] = [httpx.Response(status, headers={"Retry-After": "7"})]
    sleeps: list[float] = []
    snap = provider(graph, sleeps).fetch()
    assert sleeps == [7.0]
    assert len(snap.people) == 4


def test_throttling_gives_up_after_max_retries():
    graph = Graph()
    graph.queue["/v1.0/users"] = [httpx.Response(429, headers={"Retry-After": "1"}) for _ in range(10)]
    with pytest.raises(DirectoryError, match="HTTP 429"):
        provider(graph).fetch()


def test_token_failure_is_auth_error_without_secret():
    graph = Graph()
    graph.queue[f"/{TENANT}/oauth2/v2.0/token"] = [
        httpx.Response(401, json={"error": "invalid_client", "error_description": f"bad {SECRET}"})
    ]
    with pytest.raises(DirectoryAuthError) as info:
        provider(graph).fetch()
    assert "invalid_client" in str(info.value)
    assert SECRET not in str(info.value)


def test_graph_forbidden_is_auth_error():
    graph = Graph()
    graph.queue["/v1.0/users"] = [
        httpx.Response(403, json={"error": {"code": "Authorization_RequestDenied", "message": "nope"}})
    ]
    with pytest.raises(DirectoryAuthError, match="Authorization_RequestDenied"):
        provider(graph).fetch()


def test_next_link_to_foreign_host_is_refused():
    graph = Graph()
    graph.users_pages[0]["@odata.nextLink"] = "https://evil.example/steal"
    with pytest.raises(DirectoryError, match="unexpected host"):
        provider(graph).fetch()
    assert not any(c.url.host == "evil.example" for c in graph.calls)


def test_certificate_assertion_is_ps256_with_sha256_thumbprint(tmp_path):
    key = make_key()
    cert = self_signed_cert(key)
    pem = tmp_path / "m365.pem"
    pem.write_bytes(key_pem(key) + cert.public_bytes(serialization.Encoding.PEM))
    graph = Graph()
    provider(graph, m365_client_secret=None, m365_client_cert_path=str(pem)).fetch()

    form = graph.token_forms[0]
    assert "client_secret" not in form
    assert form["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    header, claims, signed, sig = decode_jwt(form["client_assertion"])
    assert header["alg"] == "PS256"
    assert header["x5t#S256"] == b64url(
        hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).digest()
    )
    assert claims["iss"] == claims["sub"] == CLIENT
    assert claims["aud"] == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    assert claims["exp"] - claims["nbf"] <= 600
    key.public_key().verify(
        sig,
        signed,
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
        hashes.SHA256(),
    )


def test_status_reports_names_not_values():
    status = Microsoft365DirectoryProvider(settings()).status()
    assert status["configured"] is True
    assert status["auth_method"] == "client_secret"
    assert status["permissions"] == ["User.Read.All", "GroupMember.Read.All"]
    assert SECRET not in str(status) and TENANT not in str(status)

    empty = Microsoft365DirectoryProvider(Settings(_env_file=None)).status()
    assert empty["configured"] is False
    assert "M365_TENANT_ID" in empty["missing"]


@pytest.mark.parametrize(
    "link",
    [
        "http://graph.microsoft.com/v1.0/users?$skiptoken=X",  # not https
        "https://graph.microsoft.com:8443/v1.0/users?$skiptoken=X",  # odd port
        "https://graph.microsoft.com/beta/users?$skiptoken=X",  # unexpected API path
        "https://user@graph.microsoft.com/v1.0/users",  # userinfo trick
        "https://graph.microsoft.com.evil.example/v1.0/users",  # look-alike host
    ],
)
def test_next_link_must_be_https_graph_v1(link):
    graph = Graph()
    graph.users_pages[0]["@odata.nextLink"] = link
    with pytest.raises(DirectoryError, match="refusing to follow"):
        provider(graph).fetch()
    assert sum(1 for c in graph.calls if c.url.path.endswith("/users")) == 1


def test_redirect_is_not_followed():
    graph = Graph()
    graph.queue["/v1.0/users"] = [
        httpx.Response(302, headers={"Location": "https://evil.example/collect"})
    ]
    with pytest.raises(DirectoryError, match="HTTP 302"):
        provider(graph).fetch()
    assert not any(c.url.host == "evil.example" for c in graph.calls)


def test_repeated_next_link_stops_paging():
    graph = Graph()
    loop = "https://graph.microsoft.com/v1.0/users?$skiptoken=LOOP"
    graph.users_pages[0]["@odata.nextLink"] = loop
    graph.users_pages[1]["@odata.nextLink"] = loop
    with pytest.raises(DirectoryError, match="repeated a paging cursor"):
        provider(graph).fetch()


def test_page_cap(monkeypatch):
    monkeypatch.setattr("app.providers.directory_http.MAX_PAGES", 1)
    with pytest.raises(DirectoryError, match="too many result pages"):
        provider(Graph()).fetch()


def test_overall_deadline():
    graph = Graph()
    p = provider(graph, m365_client_secret=SECRET)
    ticks = iter([0.0, 0.0, 0.0, 10_000.0, 10_000.0, 10_000.0])
    p._clock = lambda: next(ticks)
    with pytest.raises(DirectoryError, match="time limit"):
        p.fetch()


def test_group_members_use_user_cast_and_select_id():
    graph = Graph()
    provider(graph).fetch()
    call = next(c for c in graph.calls if "transitiveMembers" in c.url.path)
    assert call.url.path == "/v1.0/groups/g1/transitiveMembers/microsoft.graph.user"
    assert call.url.params["$select"] == "id"


def test_retry_wait_cannot_exceed_overall_deadline():
    graph = Graph()
    graph.queue["/v1.0/users"] = [httpx.Response(429, headers={"Retry-After": "30"})]
    sleeps: list[float] = []
    p = provider(graph, sleeps, directory_sync_timeout_seconds=10)
    p._clock = lambda: 0.0  # frozen clock: only the 30s wait would cross the 10s deadline
    with pytest.raises(DirectoryError, match="time limit"):
        p.fetch()
    assert sleeps == []  # gave up instead of sleeping past the deadline


def test_null_account_enabled_and_null_licenses_are_unknown():
    graph = Graph()
    graph.users_pages = [
        {
            "value": [
                {
                    "id": "u-null-ae",
                    "mail": "unknown@acme.example",
                    "accountEnabled": None,
                    "assignedLicenses": [{"skuId": "x"}],
                    "userType": "Member",
                },
                {
                    "id": "u-null-lic",
                    "mail": "nolic@acme.example",
                    "accountEnabled": False,
                    "assignedLicenses": None,
                    "userType": "Member",
                },
            ]
        }
    ]
    people = {p.email: p for p in provider(graph).fetch().people}
    unknown = people["unknown@acme.example"]
    assert unknown.account_enabled is None
    assert unknown.is_shared_mailbox is False
    nolic = people["nolic@acme.example"]
    assert nolic.account_enabled is False
    assert nolic.is_shared_mailbox is False


def test_lookup_user_returns_mail_or_none_on_404():
    graph = Graph()
    found = provider(graph).lookup_user("u1")
    assert found == {
        "id": "u1",
        "mail": "",
        "user_principal_name": "",
    }
    missing = provider(graph).lookup_user("missing-id")
    assert missing is None


def test_retry_wait_within_deadline_still_retries():
    graph = Graph()
    graph.queue["/v1.0/users"] = [httpx.Response(429, headers={"Retry-After": "3"})]
    sleeps: list[float] = []
    p = provider(graph, sleeps, directory_sync_timeout_seconds=10)
    p._clock = lambda: 0.0
    assert len(p.fetch().people) == 4
    assert sleeps == [3.0]
