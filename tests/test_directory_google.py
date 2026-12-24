import json
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

from app.config import Settings
from app.providers.directory_google import SCOPES, GoogleWorkspaceDirectoryProvider
from app.providers.directory_http import DirectoryAuthError, DirectoryConfigError, DirectoryError
from tests.directory_fixtures import decode_jwt, key_pem, make_key

ACCESS = "google-access-token-DO-NOT-LEAK-77aa"
CUSTOMER = "C01abc23d"


@pytest.fixture()
def key_file(tmp_path):
    key = make_key()
    path = tmp_path / "sa.json"
    path.write_text(
        json.dumps(
            {
                "type": "service_account",
                "client_email": "signops@customer-project.iam.gserviceaccount.com",
                "private_key_id": "kid123",
                "private_key": key_pem(key).decode(),
                # A tampered token_uri must be ignored.
                "token_uri": "https://evil.example/token",
            }
        )
    )
    path.chmod(0o600)
    return path, key


class Admin:
    def __init__(self, customer: str = CUSTOMER):
        self.customer = customer
        self.calls: list[httpx.Request] = []
        self.assertions: list[str] = []
        self.queue: dict[str, list[httpx.Response]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        if self.queue.get(path):
            return self.queue[path].pop(0)
        if request.url.host == "oauth2.googleapis.com":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
            self.assertions.append(form["assertion"])
            return httpx.Response(200, json={"access_token": ACCESS, "expires_in": 3599})
        assert request.url.host == "admin.googleapis.com"
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {ACCESS}"
        params = request.url.params
        if path.endswith("/users"):
            assert params["customer"] == self.customer
            if params.get("pageToken") == "P2":
                return httpx.Response(
                    200,
                    json={
                        "users": [
                            {"id": "2", "primaryEmail": "jordan@acme.example", "orgUnitPath": "/Sales"},
                            {"id": "3", "primaryEmail": "gone@acme.example", "suspended": True},
                            {"id": "4", "primaryEmail": "arch@acme.example", "archived": True},
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "users": [
                        {
                            "id": "1",
                            "primaryEmail": "Alex@Acme.example",
                            "orgUnitPath": "/IT",
                            "name": {"givenName": "Alex", "familyName": "Rivera", "fullName": "Alex Rivera"},
                            "organizations": [
                                {"title": "Old", "department": "Old"},
                                {"title": "Head of IT", "department": "IT", "name": "Acme", "location": "Chicago", "primary": True},
                            ],
                            "phones": [
                                {"value": "+1 555 0101", "type": "mobile"},
                                {"value": "+1 555 0100", "type": "work"},
                            ],
                        }
                    ],
                    "nextPageToken": "P2",
                },
            )
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": [{"id": "g1", "email": "Sales@acme.example", "name": "Sales"}]})
        if path.endswith("/groups/g1/members"):
            assert params["includeDerivedMembership"] == "true"
            if params.get("pageToken") == "M2":
                return httpx.Response(200, json={"members": [{"id": "2", "type": "USER"}]})
            return httpx.Response(
                200,
                json={"members": [{"id": "1", "type": "USER"}, {"id": "gx", "type": "GROUP"}], "nextPageToken": "M2"},
            )
        if path.endswith(f"/customer/{self.customer}/orgunits"):
            return httpx.Response(
                200,
                json={"organizationUnits": [{"orgUnitId": "ou1", "orgUnitPath": "/IT", "name": "IT"}, {"orgUnitId": "ou2", "orgUnitPath": "/Sales", "name": "Sales"}]},
            )
        return httpx.Response(404, json={"error": {"code": 404}})


def provider(admin, key_path, sleeps=None, **overrides):
    overrides.setdefault("google_customer_id", CUSTOMER)
    s = Settings(_env_file=None, google_service_account_key_file=str(key_path), **overrides)
    return GoogleWorkspaceDirectoryProvider(
        s,
        client=httpx.Client(transport=httpx.MockTransport(admin)),
        sleep=(sleeps if sleeps is not None else []).append,
    )


def test_fetch_users_groups_and_ous_with_paging(key_file):
    path, _ = key_file
    admin = Admin()
    snap = provider(admin, path).fetch()

    assert [p.email for p in snap.people] == ["alex@acme.example", "jordan@acme.example"]
    alex, jordan = snap.people
    assert (alex.job_title, alex.department, alex.company, alex.office) == ("Head of IT", "IT", "Acme", "Chicago")
    assert (alex.phone, alex.mobile, alex.display_name) == ("+1 555 0100", "+1 555 0101", "Alex Rivera")
    assert (jordan.first_name, jordan.job_title, jordan.phone) == ("", "", "")
    assert snap.skipped == 2

    groups = {g.external_id: g for g in snap.groups}
    assert groups["g1"].member_external_ids == ["1", "2"]
    assert groups["ou1"].kind == "orgunit" and groups["ou1"].member_external_ids == ["1"]
    assert groups["ou2"].member_external_ids == ["2"]
    assert len(admin.assertions) == 1
    assert not any(c.url.host == "evil.example" for c in admin.calls)


def test_assertion_requests_only_readonly_scopes_and_no_subject(key_file):
    path, key = key_file
    admin = Admin()
    provider(admin, path).fetch()
    header, claims, signed, sig = decode_jwt(admin.assertions[0])
    assert header == {"alg": "RS256", "typ": "JWT", "kid": "kid123"}
    assert claims["scope"].split() == SCOPES
    assert all(s.endswith(".readonly") for s in SCOPES)
    assert claims["aud"] == "https://oauth2.googleapis.com/token"
    assert "sub" not in claims
    key.public_key().verify(sig, signed, padding.PKCS1v15(), hashes.SHA256())


def test_optional_admin_subject_for_dwd(key_file):
    path, _ = key_file
    admin = Admin(customer="my_customer")  # the alias resolves for an impersonated admin
    provider(admin, path, google_admin_subject="signops-reader@acme.example", google_customer_id="").fetch()
    _, claims, _, _ = decode_jwt(admin.assertions[0])
    assert claims["sub"] == "signops-reader@acme.example"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(429),
        httpx.Response(503, headers={"Retry-After": "2"}),
        httpx.Response(403, json={"error": {"code": 403, "errors": [{"reason": "userRateLimitExceeded"}]}}),
    ],
)
def test_backoff_on_rate_limits(key_file, response):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/users"] = [response]
    sleeps: list[float] = []
    snap = provider(admin, path, sleeps).fetch()
    assert len(sleeps) == 1 and sleeps[0] >= 0
    assert len(snap.people) == 2


def test_permission_denied_403_is_auth_error_not_retried(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/users"] = [
        httpx.Response(403, json={"error": {"code": 403, "errors": [{"reason": "forbidden"}]}})
    ]
    sleeps: list[float] = []
    with pytest.raises(DirectoryAuthError):
        provider(admin, path, sleeps).fetch()
    assert sleeps == []


def test_token_failure_is_auth_error(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue["/token"] = [httpx.Response(400, json={"error": "invalid_grant", "error_description": "x"})]
    with pytest.raises(DirectoryAuthError, match="invalid_grant"):
        provider(admin, path).fetch()


def test_bad_key_file_is_config_error_without_contents(tmp_path):
    bad = tmp_path / "sa.json"
    bad.write_text('{"type": "authorized_user", "refresh_token": "rt-secret"}')
    with pytest.raises(DirectoryConfigError) as info:
        provider(Admin(), bad).fetch()
    assert "rt-secret" not in str(info.value)


def test_status_warns_on_world_readable_key(key_file):
    path, _ = key_file
    path.chmod(0o644)
    status = GoogleWorkspaceDirectoryProvider(
        Settings(_env_file=None, google_service_account_key_file=str(path), google_customer_id=CUSTOMER)
    ).status()
    assert status["configured"] is True
    assert status["auth_method"] == "service_account_role"
    assert any("chmod 600" in w for w in status["warnings"])
    assert str(path) not in json.dumps(status)


def test_repeated_page_token_stops_paging(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/users"] = [
        httpx.Response(200, json={"users": [], "nextPageToken": "SAME"}),
        httpx.Response(200, json={"users": [], "nextPageToken": "SAME"}),
    ]
    with pytest.raises(DirectoryError, match="repeated a paging cursor"):
        provider(admin, path).fetch()


def test_overall_deadline(key_file):
    path, _ = key_file
    p = provider(Admin(), path)
    ticks = iter([0.0] + [10_000.0] * 10)
    p._clock = lambda: next(ticks)
    with pytest.raises(DirectoryError, match="time limit"):
        p.fetch()


def test_redirect_is_not_followed(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/users"] = [
        httpx.Response(307, headers={"Location": "https://evil.example/collect"})
    ]
    with pytest.raises(DirectoryError, match="HTTP 307"):
        provider(admin, path).fetch()
    assert not any(c.url.host == "evil.example" for c in admin.calls)


def test_retry_wait_cannot_exceed_overall_deadline(key_file):
    path, _ = key_file
    admin = Admin()
    admin.queue["/admin/directory/v1/users"] = [httpx.Response(503, headers={"Retry-After": "45"})]
    sleeps: list[float] = []
    p = provider(admin, path, sleeps, directory_sync_timeout_seconds=20)
    p._clock = lambda: 0.0
    with pytest.raises(DirectoryError, match="time limit"):
        p.fetch()
    assert sleeps == []
