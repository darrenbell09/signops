"""Google Workspace read-only directory adapter (Admin SDK Directory API).

Scopes requested, and nothing else:
  admin.directory.user.readonly, admin.directory.group.readonly,
  admin.directory.group.member.readonly, admin.directory.orgunit.readonly

Recommended auth: the customer's own service account holds a custom admin role with
Users > Read, Groups > Read and Organizational Units > Read only, and calls the API as
itself (no domain-wide delegation needed for directory reads). Optional fallback:
GOOGLE_ADMIN_SUBJECT impersonates an admin holding that same custom role via DWD.

Credentials (GOOGLE_AUTH_MODE): ``keyless`` (recommended) gets the service account's token
through the IAM Credentials API with the SignOps runtime identity (see google_keyless);
``key_file`` signs the assertion with a downloaded JSON key (fallback).
"""

from __future__ import annotations

import os
import re
import stat
import threading
import time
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
    PagingGuard,
    is_google_rate_limited,
    log,
    safe_error_code,
    send_with_retry,
)
from app.providers import google_keyless
from app.providers.google_service_account import (
    JWT_BEARER_GRANT,
    TOKEN_URL,
    build_assertion,
    load_service_account_key,
)

API_BASE = "https://admin.googleapis.com/admin/directory/v1"

SCOPES = [
    "https://www.googleapis.com/auth/admin.directory.user.readonly",
    "https://www.googleapis.com/auth/admin.directory.group.readonly",
    "https://www.googleapis.com/auth/admin.directory.group.member.readonly",
    "https://www.googleapis.com/auth/admin.directory.orgunit.readonly",
]

USER_FIELDS = (
    "nextPageToken,users(id,primaryEmail,suspended,archived,orgUnitPath,"
    "name(givenName,familyName,fullName),"
    "organizations(title,department,name,location,primary),"
    "phones(value,type,primary))"
)


# Google Workspace customer IDs look like C01abc23d: "C" followed by letters and digits.
CUSTOMER_ID_RE = re.compile(r"C[0-9A-Za-z]{6,31}")
MY_CUSTOMER = "my_customer"
CUSTOMER_ID_HELP = (
    "GOOGLE_CUSTOMER_ID must be your Google Workspace customer ID (C followed by letters and "
    "digits; Admin console > Account > Account settings > Customer ID)."
)
ROOT_OU_PATH = "/"


def customer_id_problem(settings: Settings) -> str | None:
    """Why the configured customer ID can't work, or None if it can. Never calls Google."""
    value = (settings.google_customer_id or "").strip()
    if admin_subject(settings):
        if not value or value == MY_CUSTOMER or CUSTOMER_ID_RE.fullmatch(value):
            return None
        return f"google: GOOGLE_CUSTOMER_ID is not a valid customer ID. {CUSTOMER_ID_HELP}"
    if not value:
        return f"google: missing configuration: GOOGLE_CUSTOMER_ID. {CUSTOMER_ID_HELP}"
    if value == MY_CUSTOMER:
        return (
            "google: GOOGLE_CUSTOMER_ID=my_customer only works with GOOGLE_ADMIN_SUBJECT "
            "(domain-wide delegation). When the service account calls as itself, Google cannot "
            f"resolve my_customer. {CUSTOMER_ID_HELP}"
        )
    if not CUSTOMER_ID_RE.fullmatch(value):
        return f"google: GOOGLE_CUSTOMER_ID is not a valid customer ID. {CUSTOMER_ID_HELP}"
    return None


def admin_subject(settings: Settings) -> str | None:
    """GOOGLE_ADMIN_SUBJECT, trimmed; blank or whitespace-only counts as unset."""
    return (settings.google_admin_subject or "").strip() or None


def effective_customer_id(settings: Settings) -> str:
    value = (settings.google_customer_id or "").strip()
    return value or MY_CUSTOMER  # empty is only valid with a subject (see customer_id_problem)


def _primary(items: list[dict] | None) -> dict:
    items = [i for i in (items or []) if isinstance(i, dict)]
    for item in items:
        if item.get("primary"):
            return item
    return items[0] if items else {}


def _phone(phones: list[dict] | None, kinds: set[str]) -> str:
    candidates = [p for p in (phones or []) if isinstance(p, dict) and p.get("type") in kinds]
    return (_primary(candidates).get("value") or "") if candidates else ""


class GoogleWorkspaceDirectoryProvider:
    name = "google"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        runtime: google_keyless.RuntimeIdentity | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._owns_client = client is None
        self._sleep = sleep
        self._token: str | None = None
        self._token_expires = 0.0
        self._runtime_identity: google_keyless.RuntimeIdentity | None = runtime
        self._key: dict | None = None
        self._clock = time.monotonic
        self._deadline = float("inf")
        self._lock = threading.RLock()

    # ---- configuration -------------------------------------------------

    def auth_mode(self) -> tuple[str | None, str | None]:
        return google_keyless.auth_mode(self._settings, self._settings.google_service_account_key_file)

    def missing_settings(self) -> list[str]:
        missing = []
        mode, problem = self.auth_mode()
        if problem:
            missing.append("GOOGLE_AUTH_MODE")
        elif mode is None:
            missing.append("GOOGLE_AUTH_MODE=keyless and GOOGLE_SERVICE_ACCOUNT_EMAIL (or GOOGLE_SERVICE_ACCOUNT_KEY_FILE)")
        elif mode == google_keyless.KEY_FILE:
            if not self._settings.google_service_account_key_file:
                missing.append("GOOGLE_SERVICE_ACCOUNT_KEY_FILE")
        else:
            if google_keyless.service_account_email_problem(self._settings):
                missing.append("GOOGLE_SERVICE_ACCOUNT_EMAIL")
            if google_keyless.runtime_credentials_file(self._settings) and any(
                "GOOGLE_APPLICATION_CREDENTIALS" in p for p in google_keyless.keyless_problems(self._settings)
            ):
                missing.append("GOOGLE_APPLICATION_CREDENTIALS")
        if customer_id_problem(self._settings):
            missing.append("GOOGLE_CUSTOMER_ID")
        return missing

    def status(self) -> dict:
        missing = self.missing_settings()
        warnings = []
        mode, mode_problem = self.auth_mode()
        if mode_problem:
            warnings.append(mode_problem)
        problem = customer_id_problem(self._settings)
        if problem:
            warnings.append(problem.removeprefix("google: "))
        path = self._settings.google_service_account_key_file
        if mode == google_keyless.KEYLESS:
            warnings.extend(google_keyless.keyless_problems(self._settings))
            if path:
                warnings.append("GOOGLE_AUTH_MODE=keyless: GOOGLE_SERVICE_ACCOUNT_KEY_FILE is ignored; delete the key.")
        elif mode == google_keyless.KEY_FILE:
            warnings.append(
                "Using a service account key file. Keyless mode (GOOGLE_AUTH_MODE=keyless) is "
                "recommended: no private key outside Google. See docs/google-setup.md."
            )
            if path:
                p = Path(path)
                if not p.is_file():
                    warnings.append("GOOGLE_SERVICE_ACCOUNT_KEY_FILE does not point to a readable file.")
                elif os.name == "posix" and p.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                    warnings.append("Service account key file is readable by other users; chmod 600 it.")
        return {
            "provider": self.name,
            "label": "Google Workspace",
            "configured": not missing,
            "auth_method": (
                "delegated_admin" if admin_subject(self._settings) else "service_account_role"
            )
            if not missing
            else None,
            "credential_mode": mode if not mode_problem else None,
            "missing": missing,
            "permissions": SCOPES,
            "warnings": warnings,
        }

    # ---- auth ----------------------------------------------------------

    def _http(self) -> httpx.Client:
        with self._lock:
            if self._client is None:
                self._client = httpx.Client(timeout=DEFAULT_TIMEOUT)
                self._owns_client = True
            return self._client

    def _load_key(self) -> dict:
        with self._lock:
            if self._key is None:
                self._key = load_service_account_key(
                    self._settings.google_service_account_key_file,
                    "google",
                    "GOOGLE_SERVICE_ACCOUNT_KEY_FILE",
                )
            return self._key

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        return send_with_retry(
            self._http(),
            method,
            url,
            provider=self.name,
            sleep=self._sleep,
            deadline=self._deadline,
            clock=self._clock,
            **kwargs,
        )

    def _runtime(self) -> google_keyless.RuntimeIdentity:
        with self._lock:
            if self._runtime_identity is None:
                self._runtime_identity = google_keyless.RuntimeIdentity(self._settings)
            return self._runtime_identity

    def close(self) -> None:
        """Close the lazy httpx client when this provider owns it (not an injected test client)."""
        with self._lock:
            if self._owns_client and self._client is not None:
                self._client.close()
                self._client = None

    def _require_mode(self) -> str:
        mode, problem = self.auth_mode()
        if problem:
            raise DirectoryConfigError(f"google: {problem}")
        if mode is None:
            raise DirectoryConfigError(
                "google: missing configuration: set GOOGLE_AUTH_MODE=keyless with "
                "GOOGLE_SERVICE_ACCOUNT_EMAIL (recommended), or GOOGLE_SERVICE_ACCOUNT_KEY_FILE"
            )
        if mode == google_keyless.KEYLESS:
            problems = google_keyless.keyless_problems(self._settings)
            if problems:
                raise DirectoryConfigError(f"google: {problems[0]}")
        return mode

    def _assertion(self) -> str:
        subject = admin_subject(self._settings)
        if self._require_mode() == google_keyless.KEYLESS:
            sa = google_keyless.service_account_email(self._settings)
            claims = google_keyless.jwt_claims(sa, SCOPES, subject)
            return google_keyless.sign_jwt(self._send, self._runtime(), sa, claims, self.name)
        return build_assertion(self._load_key(), SCOPES, "google", subject=subject)

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expires:
            return self._token
        mode = self._require_mode()
        if mode == google_keyless.KEYLESS and not admin_subject(self._settings):
            # The service account calls as itself: no JWT and no DWD involved.
            token, seconds = google_keyless.generate_access_token(
                self._send, self._runtime(), google_keyless.service_account_email(self._settings),
                SCOPES, self.name,
            )
            self._token = token
            self._token_expires = time.time() + max(seconds - 120, seconds // 2)
            return token
        res = self._send(
            "POST",
            TOKEN_URL,
            data={
                "grant_type": JWT_BEARER_GRANT,
                "assertion": self._assertion(),
            },
        )
        if res.status_code != 200:
            what = (
                "the IAM Credentials setup" if mode == google_keyless.KEYLESS else "the service account key"
            )
            raise DirectoryAuthError(
                f"google: token request rejected ({safe_error_code(res)}). Check {what} and, if "
                "GOOGLE_ADMIN_SUBJECT is set, the domain-wide delegation entry."
            )
        body = res.json()
        token = body.get("access_token")
        if not token:
            raise DirectoryAuthError("google: token response had no access token")
        self._token = token
        self._token_expires = time.time() + max(int(body.get("expires_in", 3600)) - 120, 60)
        return token

    # ---- directory reads -----------------------------------------------

    def _get_all(
        self, path: str, params: dict, list_key: str, *, first_read: bool = False
    ) -> list[dict]:
        items: list[dict] = []
        guard = PagingGuard(self.name, self._deadline, self._clock)
        page_token: str | None = None
        while True:
            guard.before_page()
            query = dict(params)
            if page_token:
                query["pageToken"] = page_token
            res = send_with_retry(
                self._http(),
                "GET",
                f"{API_BASE}{path}",
                provider=self.name,
                sleep=self._sleep,
                deadline=self._deadline,
                clock=self._clock,
                extra_retryable=is_google_rate_limited,
                params=query,
                headers={"Authorization": f"Bearer {self._access_token()}"},
            )
            if res.status_code in (401, 403):
                raise DirectoryAuthError(
                    f"google: Directory API denied the read ({safe_error_code(res)}). Confirm the "
                    "custom admin role (Users/Groups/Organizational Units: Read) is assigned."
                )
            if res.status_code in (400, 404) and first_read and not page_token:
                # A wrong or unresolvable customer is the usual cause on the very first read.
                raise DirectoryConfigError(
                    f"google: Directory API read failed ({safe_error_code(res)}). Check that "
                    f"GOOGLE_CUSTOMER_ID is correct: {CUSTOMER_ID_HELP}"
                )
            if res.status_code != 200:
                raise DirectoryError(f"google: Directory API read failed ({safe_error_code(res)})")
            body = res.json()
            items.extend(body.get(list_key, []) or [])
            guard.check_deadline()
            page_token = guard.next_cursor(body.get("nextPageToken"))
            if not page_token:
                return items

    def fetch(self) -> DirectorySnapshot:
        problem = customer_id_problem(self._settings)
        if problem:  # fail before the token request or any API call
            raise DirectoryConfigError(problem)
        self._deadline = self._clock() + self._settings.directory_sync_timeout_seconds
        customer = effective_customer_id(self._settings)
        raw_users = self._get_all(
            "/users",
            {
                "customer": customer,
                "maxResults": "500",
                "projection": "basic",
                "viewType": "admin_view",
                "fields": USER_FIELDS,
            },
            "users",
            first_read=True,
        )
        people: list[DirectoryPerson] = []
        skipped = 0
        ou_members: dict[str, list[str]] = {}
        for u in raw_users:
            email = (u.get("primaryEmail") or "").strip().lower()
            if not email or u.get("suspended") or u.get("archived"):
                skipped += 1
                continue
            name = u.get("name") or {}
            org = _primary(u.get("organizations"))
            phones = u.get("phones")
            people.append(
                DirectoryPerson(
                    email=email,
                    external_id=u.get("id") or "",
                    first_name=name.get("givenName") or "",
                    last_name=name.get("familyName") or "",
                    display_name=name.get("fullName") or "",
                    job_title=org.get("title") or "",
                    department=org.get("department") or "",
                    office=org.get("location") or "",
                    company=org.get("name") or "",
                    phone=_phone(phones, {"work", "main", "company_main"}),
                    mobile=_phone(phones, {"mobile", "work_mobile"}),
                )
            )
            if u.get("orgUnitPath") and u.get("id"):
                ou_members.setdefault(u["orgUnitPath"], []).append(u["id"])

        groups: list[DirectoryGroup] = []
        raw_groups = self._get_all(
            "/groups",
            {"customer": customer, "maxResults": "200", "fields": "nextPageToken,groups(id,email,name)"},
            "groups",
        )
        for g in raw_groups:
            key = g.get("id")
            if not key:
                continue
            members = self._get_all(
                f"/groups/{quote(key, safe='')}/members",
                {
                    "includeDerivedMembership": "true",
                    "maxResults": "200",
                    "fields": "nextPageToken,members(id,type,status)",
                },
                "members",
            )
            groups.append(
                DirectoryGroup(
                    external_id=key,
                    name=g.get("name") or g.get("email") or "",
                    email=(g.get("email") or "").lower(),
                    kind="group",
                    member_external_ids=[
                        m["id"] for m in members if m.get("id") and m.get("type", "USER") == "USER"
                    ],
                )
            )

        raw_ous = self._get_all(
            f"/customer/{quote(customer, safe='')}/orgunits",
            {"type": "all", "fields": "organizationUnits(orgUnitId,orgUnitPath,name)"},
            "organizationUnits",
        )
        seen_paths: set[str] = set()
        for ou in raw_ous:
            path = ou.get("orgUnitPath")
            if not path or path in seen_paths:
                continue
            seen_paths.add(path)
            groups.append(
                DirectoryGroup(
                    # The root is always keyed "/" (stable for group/OU rules), even if Google
                    # ever returns it with an orgUnitId.
                    external_id=ROOT_OU_PATH if path == ROOT_OU_PATH else (ou.get("orgUnitId") or path),
                    name=path,
                    kind="orgunit",
                    member_external_ids=ou_members.get(path, []),
                )
            )
        if ROOT_OU_PATH not in seen_paths:
            # orgunits.list never returns the root OU, yet users can live there (e.g. the first
            # admin). Mirror it under a fixed key so its group id stays stable as OUs come and go.
            # Membership is direct only, like every other OU here.
            groups.append(
                DirectoryGroup(
                    external_id=ROOT_OU_PATH,
                    name=ROOT_OU_PATH,
                    kind="orgunit",
                    member_external_ids=ou_members.get(ROOT_OU_PATH, []),
                )
            )
        log.info("google: fetched %d users (%d skipped), %d groups/OUs", len(people), skipped, len(groups))
        return DirectorySnapshot(provider=self.name, people=people, groups=groups, skipped=skipped)
