"""Microsoft 365 / Entra ID read-only directory adapter (Microsoft Graph, app-only).

Permissions (application, admin consent): User.Read.All + GroupMember.Read.All. Nothing else.
Credentials come from the customer's own Entra app registration via environment variables.
"""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

import httpx

from app.config import Settings, get_settings
from app.providers.base import DirectoryGroup, DirectoryPerson, DirectorySnapshot
from app.providers.directory_http import (
    DEFAULT_TIMEOUT,
    DirectoryAuthError,
    DirectoryConfigError,
    DirectoryError,
    b64url,
    PagingGuard,
    encode_jwt,
    log,
    require_api_url,
    safe_error_code,
    send_with_retry,
)

GRAPH_HOST = "graph.microsoft.com"
GRAPH_BASE = f"https://{GRAPH_HOST}/v1.0"
LOGIN_BASE = "https://login.microsoftonline.com"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"

REQUIRED_PERMISSIONS = ["User.Read.All", "GroupMember.Read.All"]

# Only the attributes a signature needs, plus the flags used to skip non-mailbox accounts.
USER_SELECT = ",".join(
    [
        "id",
        "displayName",
        "givenName",
        "surname",
        "jobTitle",
        "department",
        "officeLocation",
        "businessPhones",
        "mobilePhone",
        "mail",
        "companyName",
        "accountEnabled",
        "userType",
        "assignedLicenses",
    ]
)
GROUP_SELECT = "id,displayName,mail"


class Microsoft365DirectoryProvider:
    name = "m365"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._owns_client = client is None
        self._sleep = sleep
        self._token: str | None = None
        self._token_expires = 0.0
        self._clock = time.monotonic
        self._deadline = float("inf")
        self._lock = threading.RLock()

    # ---- configuration -------------------------------------------------

    def _auth_method(self) -> str | None:
        s = self._settings
        if s.m365_client_cert_path:
            return "certificate"
        if s.m365_client_secret is not None and s.m365_client_secret.get_secret_value():
            return "client_secret"
        return None

    def missing_settings(self) -> list[str]:
        s = self._settings
        missing = []
        if not s.m365_tenant_id:
            missing.append("M365_TENANT_ID")
        if not s.m365_client_id:
            missing.append("M365_CLIENT_ID")
        if self._auth_method() is None:
            missing.append("M365_CLIENT_CERT_PATH (or M365_CLIENT_SECRET)")
        return missing

    def status(self) -> dict:
        missing = self.missing_settings()
        warnings = []
        method = self._auth_method()
        if method == "client_secret":
            warnings.append("Using a client secret. A certificate credential is recommended.")
        if method == "certificate" and not Path(self._settings.m365_client_cert_path).is_file():
            warnings.append("M365_CLIENT_CERT_PATH does not point to a readable file.")
        return {
            "provider": self.name,
            "label": "Microsoft 365 (Entra ID)",
            "configured": not missing,
            "auth_method": method,
            "missing": missing,
            "permissions": REQUIRED_PERMISSIONS,
            "warnings": warnings,
        }

    # ---- auth ----------------------------------------------------------

    def _http(self) -> httpx.Client:
        with self._lock:
            if self._client is None:
                self._client = httpx.Client(timeout=DEFAULT_TIMEOUT)
                self._owns_client = True
            return self._client

    def close(self) -> None:
        """Close the lazy httpx client when this provider owns it (not an injected test client)."""
        with self._lock:
            if self._owns_client and self._client is not None:
                self._client.close()
                self._client = None

    def _token_url(self) -> str:
        tenant = quote(self._settings.m365_tenant_id or "", safe="")
        return f"{LOGIN_BASE}/{tenant}/oauth2/v2.0/token"

    def _client_assertion(self) -> str:
        """private_key_jwt per Microsoft identity platform: PS256 + x5t#S256 header."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        s = self._settings
        try:
            pem = Path(s.m365_client_cert_path).read_bytes()
        except OSError:
            raise DirectoryConfigError("m365: cannot read the file at M365_CLIENT_CERT_PATH") from None
        password = (
            s.m365_client_cert_password.get_secret_value().encode()
            if s.m365_client_cert_password is not None
            else None
        )
        try:
            key = serialization.load_pem_private_key(pem, password=password)
            cert = x509.load_pem_x509_certificate(pem)
        except (ValueError, TypeError):
            raise DirectoryConfigError(
                "m365: M365_CLIENT_CERT_PATH must be a PEM with the private key and certificate"
            ) from None
        if not isinstance(key, rsa.RSAPrivateKey):
            raise DirectoryConfigError("m365: certificate key must be RSA")
        thumb = b64url(hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).digest())
        now = int(time.time())
        claims = {
            "aud": self._token_url(),
            "iss": s.m365_client_id,
            "sub": s.m365_client_id,
            "jti": str(uuid.uuid4()),
            "nbf": now,
            "iat": now,
            "exp": now + 300,
        }
        header = {"alg": "PS256", "typ": "JWT", "x5t#S256": thumb}

        def sign(data: bytes) -> bytes:
            return key.sign(
                data,
                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=hashes.SHA256().digest_size),
                hashes.SHA256(),
            )

        return encode_jwt(header, claims, sign)

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expires:
            return self._token
        missing = self.missing_settings()
        if missing:
            raise DirectoryConfigError("m365: missing configuration: " + ", ".join(missing))
        form = {
            "client_id": self._settings.m365_client_id,
            "scope": GRAPH_SCOPE,
            "grant_type": "client_credentials",
        }
        if self._auth_method() == "certificate":
            form["client_assertion_type"] = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
            form["client_assertion"] = self._client_assertion()
        else:
            form["client_secret"] = self._settings.m365_client_secret.get_secret_value()
        res = send_with_retry(
            self._http(),
            "POST",
            self._token_url(),
            provider=self.name,
            sleep=self._sleep,
            deadline=self._deadline,
            clock=self._clock,
            data=form,
        )
        if res.status_code != 200:
            raise DirectoryAuthError(
                f"m365: token request rejected ({safe_error_code(res)}). Check the app "
                "registration credential and that admin consent was granted."
            )
        body = res.json()
        token = body.get("access_token")
        if not token:
            raise DirectoryAuthError("m365: token response had no access token")
        self._token = token
        self._token_expires = time.time() + max(int(body.get("expires_in", 3600)) - 120, 60)
        return token

    # ---- graph reads ---------------------------------------------------

    def _get_all(self, url: str, params: dict | None = None) -> list[dict]:
        items: list[dict] = []
        guard = PagingGuard(self.name, self._deadline, self._clock)
        next_url: str | None = url
        while next_url:
            require_api_url(next_url, GRAPH_HOST, "/v1.0/", self.name)
            guard.before_page()
            res = send_with_retry(
                self._http(),
                "GET",
                next_url,
                provider=self.name,
                sleep=self._sleep,
                deadline=self._deadline,
                clock=self._clock,
                params=params,
                headers={"Authorization": f"Bearer {self._access_token()}"},
            )
            if res.status_code in (401, 403):
                raise DirectoryAuthError(
                    f"m365: Graph denied the read ({safe_error_code(res)}). Confirm "
                    "User.Read.All and GroupMember.Read.All (Application) have admin consent."
                )
            if res.status_code != 200:
                raise DirectoryError(f"m365: Graph read failed ({safe_error_code(res)})")
            body = res.json()
            items.extend(body.get("value", []))
            guard.check_deadline()
            next_url = guard.next_cursor(body.get("@odata.nextLink"))
            params = None  # nextLink already carries the query
        return items

    def lookup_user(self, external_id: str) -> dict | None:
        """Return Graph id/mail/UPN for one object, or None when Graph reports 404."""
        ext = (external_id or "").strip()
        if not ext:
            return None
        self._deadline = self._clock() + self._settings.directory_sync_timeout_seconds
        url = f"{GRAPH_BASE}/users/{quote(ext, safe='')}"
        require_api_url(url, GRAPH_HOST, "/v1.0/", self.name)
        res = send_with_retry(
            self._http(),
            "GET",
            url,
            provider=self.name,
            sleep=self._sleep,
            deadline=self._deadline,
            clock=self._clock,
            params={"$select": "id,mail,userPrincipalName"},
            headers={"Authorization": f"Bearer {self._access_token()}"},
        )
        if res.status_code == 404:
            return None
        if res.status_code in (401, 403):
            raise DirectoryAuthError(
                f"m365: Graph denied the read ({safe_error_code(res)}). Confirm "
                "User.Read.All and GroupMember.Read.All (Application) have admin consent."
            )
        if res.status_code != 200:
            raise DirectoryError(f"m365: Graph read failed ({safe_error_code(res)})")
        body = res.json()
        if not isinstance(body, dict) or not body.get("id"):
            raise DirectoryError("m365: Graph user lookup returned no object id")
        return {
            "id": str(body.get("id") or ""),
            "mail": str(body.get("mail") or "").strip().lower(),
            "user_principal_name": str(body.get("userPrincipalName") or "").strip().lower(),
        }

    def fetch(self) -> DirectorySnapshot:
        self._deadline = self._clock() + self._settings.directory_sync_timeout_seconds
        raw_users = self._get_all(f"{GRAPH_BASE}/users", {"$select": USER_SELECT, "$top": "999"})
        people: list[DirectoryPerson] = []
        skipped = 0
        for u in raw_users:
            mail = (u.get("mail") or "").strip()
            if not mail or (u.get("userType") or "Member") == "Guest":
                skipped += 1
                continue
            account_enabled = u.get("accountEnabled")
            has_ae_key = "accountEnabled" in u
            has_license_key = "assignedLicenses" in u
            if account_enabled is False:
                # Disabled Members with mail are included for shared / force paths; unlicensed
                # heuristic requires assignedLicenses present as a real empty list (null ≠ empty).
                licenses = u.get("assignedLicenses") if has_license_key else None
                if not isinstance(licenses, list):
                    phones = u.get("businessPhones") or []
                    people.append(
                        DirectoryPerson(
                            email=mail.lower(),
                            external_id=u.get("id") or "",
                            first_name=u.get("givenName") or "",
                            last_name=u.get("surname") or "",
                            display_name=u.get("displayName") or "",
                            job_title=u.get("jobTitle") or "",
                            department=u.get("department") or "",
                            office=u.get("officeLocation") or "",
                            phone=(phones[0] if phones else "") or "",
                            mobile=u.get("mobilePhone") or "",
                            company=u.get("companyName") or "",
                            is_shared_mailbox=False,
                            account_enabled=False,
                        )
                    )
                    continue
                is_shared = has_ae_key and len(licenses) == 0
                phones = u.get("businessPhones") or []
                people.append(
                    DirectoryPerson(
                        email=mail.lower(),
                        external_id=u.get("id") or "",
                        first_name=u.get("givenName") or "",
                        last_name=u.get("surname") or "",
                        display_name=u.get("displayName") or "",
                        job_title=u.get("jobTitle") or "",
                        department=u.get("department") or "",
                        office=u.get("officeLocation") or "",
                        phone=(phones[0] if phones else "") or "",
                        mobile=u.get("mobilePhone") or "",
                        company=u.get("companyName") or "",
                        is_shared_mailbox=is_shared,
                        account_enabled=False,
                    )
                )
                continue
            # Missing or null accountEnabled: roster continuity only; never treat as enabled
            # for badge clear, and never treat as disabled for skip/deactivate.
            ae_value: bool | None
            if not has_ae_key or account_enabled is None:
                ae_value = None
            elif account_enabled is True:
                ae_value = True
            else:
                ae_value = False
            phones = u.get("businessPhones") or []
            people.append(
                DirectoryPerson(
                    email=mail.lower(),
                    external_id=u.get("id") or "",
                    first_name=u.get("givenName") or "",
                    last_name=u.get("surname") or "",
                    display_name=u.get("displayName") or "",
                    job_title=u.get("jobTitle") or "",
                    department=u.get("department") or "",
                    office=u.get("officeLocation") or "",
                    phone=(phones[0] if phones else "") or "",
                    mobile=u.get("mobilePhone") or "",
                    company=u.get("companyName") or "",
                    is_shared_mailbox=False,
                    account_enabled=ae_value,
                )
            )

        groups: list[DirectoryGroup] = []
        for g in self._get_all(f"{GRAPH_BASE}/groups", {"$select": GROUP_SELECT, "$top": "999"}):
            gid = g.get("id")
            if not gid:
                continue
            # OData cast returns only user members (nested groups are flattened).
            members = self._get_all(
                f"{GRAPH_BASE}/groups/{quote(gid, safe='')}/transitiveMembers/microsoft.graph.user",
                {"$select": "id", "$top": "999"},
            )
            groups.append(
                DirectoryGroup(
                    external_id=gid,
                    name=g.get("displayName") or "",
                    email=(g.get("mail") or "").lower(),
                    kind="group",
                    # The /microsoft.graph.user cast already limits results to users.
                    member_external_ids=[m["id"] for m in members if m.get("id")],
                )
            )
        log.info("m365: fetched %d users (%d skipped), %d groups", len(people), skipped, len(groups))
        return DirectorySnapshot(provider=self.name, people=people, groups=groups, skipped=skipped)
