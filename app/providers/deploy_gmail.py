"""Gmail signature push adapter (Deploy port), slice 2b.

Sets the signature on each user's *primary* send-as address with
``users.settings.sendAs.patch`` (body: exactly ``{"signature": ...}``), using the
customer's own service account with domain-wide delegation (DWD) impersonating that user. It requests exactly one scope:

    https://www.googleapis.com/auth/gmail.settings.basic

No gmail.settings.sharing, no mail read/send scopes. Non-primary aliases are not touched.

Credentials (GOOGLE_AUTH_MODE): ``keyless`` (recommended) has Google sign each user's JWT
with IAM Credentials ``signJwt`` (``sub`` = the user, this one scope) using the SignOps
runtime identity; ``key_file`` signs it with a downloaded JSON key (fallback).

Safety rules: tokens, assertions, keys and signature HTML are never logged or returned
in errors. Errors carry a short machine code plus an admin-safe message.
"""

from __future__ import annotations

import os
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

import httpx

from app.config import Settings, get_settings
from app.providers.base import DeployResult
from app.providers.directory_http import (
    DEFAULT_TIMEOUT,
    DirectoryConfigError,
    DirectoryError,
    DirectoryTimeoutError,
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
from app.signature_html import normalize_for_compare, sanitize_signature

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.settings.basic"
SCOPES = [GMAIL_SCOPE]
API_BASE = "https://gmail.googleapis.com/gmail/v1/users"
# Writes use sendAs.patch with a body of exactly {"signature": html}: no other send-as
# setting (display name, reply-to, default, SMTP relay) is ever sent or overwritten.

DWD_HELP = (
    "In the Google Admin console go to Security > Access and data control > API controls > "
    "Domain-wide delegation and authorize this service account's client ID for exactly "
    f"{GMAIL_SCOPE}. Changes can take up to 24 hours."
)


class GmailPushError(Exception):
    """Push failed for one mailbox (or, if ``fatal``, for the whole run).

    ``code`` is a short stable identifier; ``str(exc)`` is safe to show an admin.
    """

    def __init__(self, code: str, message: str, *, fatal: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.fatal = fatal


class GmailDeployProvider:
    name = "gmail"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        runtime: google_keyless.RuntimeIdentity | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._owns_client = client is None
        self._sleep = sleep
        self._clock = clock
        self._deadline = float("inf")
        self._tokens: dict[str, tuple[str, float]] = {}
        self._lock = threading.RLock()
        self._key: dict | None = None
        self._runtime_identity = runtime

    # ---- configuration -------------------------------------------------

    def key_setting(self) -> tuple[str, str | None]:
        s = self._settings
        if s.gmail_push_service_account_key_file:
            return "GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE", s.gmail_push_service_account_key_file
        return "GOOGLE_SERVICE_ACCOUNT_KEY_FILE", s.google_service_account_key_file

    def auth_mode(self) -> tuple[str | None, str | None]:
        return google_keyless.auth_mode(self._settings, self.key_setting()[1])

    def missing_settings(self) -> list[str]:
        mode, problem = self.auth_mode()
        if problem:
            return ["GOOGLE_AUTH_MODE"]
        if mode is None:
            return ["GOOGLE_AUTH_MODE=keyless and GOOGLE_SERVICE_ACCOUNT_EMAIL (or GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE)"]
        if mode == google_keyless.KEY_FILE:
            _, path = self.key_setting()
            return [] if path else ["GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE (or GOOGLE_SERVICE_ACCOUNT_KEY_FILE)"]
        missing = []
        if google_keyless.service_account_email_problem(self._settings):
            missing.append("GOOGLE_SERVICE_ACCOUNT_EMAIL")
        if google_keyless.runtime_credentials_file(self._settings) and any(
            "GOOGLE_APPLICATION_CREDENTIALS" in p for p in google_keyless.keyless_problems(self._settings)
        ):
            missing.append("GOOGLE_APPLICATION_CREDENTIALS")
        return missing

    def status(self) -> dict:
        env_name, path = self.key_setting()
        mode, mode_problem = self.auth_mode()
        warnings = [mode_problem] if mode_problem else []
        if mode == google_keyless.KEYLESS:
            warnings.extend(google_keyless.keyless_problems(self._settings))
            if path:
                warnings.append(f"GOOGLE_AUTH_MODE=keyless: {env_name} is ignored; delete the key.")
        elif mode == google_keyless.KEY_FILE and path:
            warnings.append(
                "Using a service account key file. Keyless mode (GOOGLE_AUTH_MODE=keyless) is "
                "recommended: no private key outside Google. See docs/google-setup.md."
            )
            p = Path(path)
            if not p.is_file():
                warnings.append(f"{env_name} does not point to a readable file.")
            elif os.name == "posix" and p.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                warnings.append("Service account key file is readable by other users; chmod 600 it.")
            if env_name == "GOOGLE_SERVICE_ACCOUNT_KEY_FILE":
                warnings.append(
                    "Using the directory service account for push. A separate service account "
                    "(GMAIL_PUSH_SERVICE_ACCOUNT_KEY_FILE) keeps directory reads and signature "
                    "writes apart."
                )
        missing = self.missing_settings()
        return {
            "provider": self.name,
            "label": "Gmail signature push",
            "configured": not missing,
            "auth_method": "domain_wide_delegation" if not missing else None,
            "credential_mode": mode if not mode_problem else None,
            "key_env": env_name if path and mode == google_keyless.KEY_FILE else None,
            "missing": missing,
            "permissions": SCOPES,
            "warnings": warnings,
        }

    def begin(self, timeout_seconds: float) -> None:
        """Start the overall deadline for one preview or push run."""
        self._deadline = self._clock() + max(float(timeout_seconds), 1.0)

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
                env_name, path = self.key_setting()
                try:
                    self._key = load_service_account_key(path, "gmail", env_name)
                except DirectoryConfigError as exc:
                    raise GmailPushError("config_error", str(exc), fatal=True) from None
            return self._key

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

    def _assertion(self, user_email: str) -> str:
        """JWT for the DWD grant: ``sub`` = this user, exactly gmail.settings.basic."""
        mode, problem = self.auth_mode()
        try:
            if problem or mode is None:
                raise DirectoryConfigError(
                    f"gmail: {problem or 'missing configuration: set GOOGLE_AUTH_MODE=keyless with GOOGLE_SERVICE_ACCOUNT_EMAIL (recommended), or a key file'}"
                )
            if mode == google_keyless.KEYLESS:
                problems = google_keyless.keyless_problems(self._settings)
                if problems:
                    raise DirectoryConfigError(f"gmail: {problems[0]}")
                sa = google_keyless.service_account_email(self._settings)
                claims = google_keyless.jwt_claims(sa, SCOPES, user_email)
                return google_keyless.sign_jwt(self._send, self._runtime(), sa, claims, self.name)
            return build_assertion(self._load_key(), SCOPES, "gmail", subject=user_email)
        except DirectoryConfigError as exc:
            raise GmailPushError("config_error", str(exc).replace("google: ", "gmail: ", 1), fatal=True) from None
        except DirectoryError as exc:
            raise GmailPushError("token_error", str(exc)) from None

    @staticmethod
    def _check_user(user_email: str) -> None:
        """Every token and URL is for one real mailbox: an empty or malformed address would
        otherwise drop the JWT ``sub`` (a token for the service account itself)."""
        if not google_keyless.valid_user_email(user_email):
            raise GmailPushError("invalid_user", "gmail: the user address is empty or not a valid email address")

    def _access_token(self, user_email: str) -> str:
        self._check_user(user_email)
        with self._lock:
            cached = self._tokens.get(user_email)
            if cached and time.time() < cached[1]:
                return cached[0]
        assertion = self._assertion(user_email)
        res = self._send(
            "POST",
            TOKEN_URL,
            data={"grant_type": JWT_BEARER_GRANT, "assertion": assertion},
        )
        if res.status_code != 200:
            code = _oauth_error(res)
            if code in {"unauthorized_client", "access_denied"} or res.status_code in (401, 403):
                raise GmailPushError(
                    "dwd_not_authorized",
                    f"gmail: Google refused delegated access ({safe_error_code(res)}). {DWD_HELP}",
                    fatal=True,
                )
            if code == "invalid_grant":
                raise GmailPushError(
                    "user_token_rejected",
                    "gmail: Google rejected the token request for this user (invalid_grant: "
                    "user missing or suspended, or server clock skew).",
                )
            raise GmailPushError("token_error", f"gmail: token request failed ({safe_error_code(res)})")
        body = res.json()
        token = body.get("access_token")
        if not token:
            raise GmailPushError("token_error", "gmail: token response had no access token")
        expires = time.time() + max(int(body.get("expires_in", 3600)) - 120, 60)
        with self._lock:
            self._tokens[user_email] = (token, expires)
        return token

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            return send_with_retry(
                self._http(),
                method,
                url,
                provider=self.name,
                sleep=self._sleep,
                deadline=self._deadline,
                clock=self._clock,
                extra_retryable=is_google_rate_limited,
                **kwargs,
            )
        except DirectoryTimeoutError:
            raise GmailPushError(
                "deadline_exceeded", "gmail: run exceeded its time limit; try again later", fatal=True
            ) from None
        except DirectoryError as exc:
            raise GmailPushError("network_error", str(exc)) from None

    # ---- Gmail settings ------------------------------------------------

    def _url(self, user_email: str) -> str:
        self._check_user(user_email)
        enc = quote(user_email, safe="@")
        return f"{API_BASE}/{enc}/settings/sendAs/{enc}"

    def _api_error(self, res: httpx.Response, action: str) -> GmailPushError:
        detail = safe_error_code(res)
        if res.status_code == 429 or is_google_rate_limited(res):
            return GmailPushError("rate_limited", f"gmail: still rate limited after retries ({detail})")
        if res.status_code == 401:
            return GmailPushError("gmail_unauthorized", f"gmail: access token rejected ({detail})")
        if res.status_code == 403:
            return GmailPushError(
                "gmail_access_denied",
                f"gmail: {action} denied for this mailbox ({detail}). Check that Gmail is on for "
                "the user and the delegation entry includes gmail.settings.basic.",
            )
        if res.status_code == 404:
            return GmailPushError("send_as_not_found", f"gmail: primary send-as address not found ({detail})")
        if res.status_code == 400:
            return GmailPushError("gmail_bad_request", f"gmail: Gmail rejected the {action} ({detail})")
        if res.status_code >= 500:
            return GmailPushError("gmail_unavailable", f"gmail: Gmail unavailable after retries ({detail})")
        return GmailPushError("gmail_error", f"gmail: {action} failed ({detail})")

    def get_primary_send_as(self, user_email: str) -> dict:
        """sendAs.get for the user's primary address. Returns the SendAs resource."""
        token = self._access_token(user_email)
        res = self._send("GET", self._url(user_email), headers={"Authorization": f"Bearer {token}"})
        if res.status_code != 200:
            raise self._api_error(res, "read")
        try:
            body = res.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise GmailPushError("gmail_bad_response", "gmail: unreadable sendAs response from Gmail")
        if not body.get("isPrimary"):
            raise GmailPushError(
                "not_primary_send_as",
                "gmail: address is not the user's primary send-as; SignOps only updates primary addresses",
            )
        return body

    def update_signature(self, user_email: str, html: str) -> str:
        """sendAs.patch with exactly {"signature": html}; nothing else is touched.

        Returns the signature as Gmail stored it (Gmail sanitizes HTML on save).
        """
        token = self._access_token(user_email)
        res = self._send(
            "PATCH",
            self._url(user_email),
            headers={"Authorization": f"Bearer {token}"},
            json={"signature": html},
        )
        if res.status_code != 200:
            raise self._api_error(res, "update")
        try:
            stored = res.json().get("signature", html)
        except (ValueError, AttributeError):
            stored = html
        log.info("gmail: signature updated for one mailbox")
        return stored if isinstance(stored, str) else html

    # ---- Deploy port ---------------------------------------------------

    def deploy_html(self, *, email: str, html: str) -> DeployResult:
        """Single-mailbox push (port contract). Bulk pushes go through app.gmail_push."""
        clean = sanitize_signature(
            html,
            self._settings.gmail_signature_max_chars,
            block_http_links=self._settings.gmail_block_http_links,
        )
        if not clean.ok:
            return DeployResult(self.name, "blocked", "Signature failed validation: " + ", ".join(clean.errors))
        if self._deadline == float("inf"):
            self.begin(self._settings.gmail_push_timeout_seconds)
        current = self.get_primary_send_as(email)
        if normalize_for_compare(current.get("signature", "")) == normalize_for_compare(clean.html):
            return DeployResult(self.name, "unchanged", f"Signature already current for {email}.")
        self.update_signature(email, clean.html)
        return DeployResult(self.name, "pushed", f"Signature updated for {email}.")


def _oauth_error(res: httpx.Response) -> str:
    try:
        body = res.json()
    except ValueError:
        return ""
    err = body.get("error") if isinstance(body, dict) else None
    return err if isinstance(err, str) else ""
