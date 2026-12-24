"""Shared plumbing for read-only directory adapters: retries, JWT signing, safe errors.

Nothing in this module logs or returns request bodies, tokens, assertions or keys.
"""

from __future__ import annotations

import base64
import json
import logging
import random
import re
import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import httpx

log = logging.getLogger("signops.directory")

RETRY_STATUSES = {429, 500, 502, 503, 504}
DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)


class DirectoryError(Exception):
    """Sync failed. Message is safe to show an admin: no secrets, no tokens, no bodies."""


class DirectoryAuthError(DirectoryError):
    """Credential/consent problem (bad secret/cert, missing admin consent, wrong role)."""


class DirectoryConfigError(DirectoryError):
    """Required environment configuration is missing or unreadable."""


class DirectoryTimeoutError(DirectoryError):
    """The overall deadline for this run passed (waits included)."""


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def encode_jwt(header: dict, claims: dict, sign: Callable[[bytes], bytes]) -> str:
    signing_input = (
        b64url(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + b64url(json.dumps(claims, separators=(",", ":")).encode())
    )
    return signing_input + "." + b64url(sign(signing_input.encode("ascii")))


def retry_after_seconds(response: httpx.Response, attempt: int, cap: float = 60.0) -> float:
    """Honor Retry-After (seconds or HTTP date); otherwise exponential backoff with jitter."""
    value = response.headers.get("Retry-After")
    if value:
        try:
            return min(max(float(value), 0.0), cap)
        except ValueError:
            try:
                delta = parsedate_to_datetime(value).timestamp() - time.time()
                return min(max(delta, 0.0), cap)
            except (TypeError, ValueError):
                pass
    return min(cap, (2**attempt) + random.uniform(0, 1))


def is_google_rate_limited(response: httpx.Response) -> bool:
    """Google reports some quota errors as 403 with a rateLimitExceeded reason."""
    if response.status_code != 403:
        return False
    try:
        errors = response.json().get("error", {}).get("errors", [])
    except (ValueError, AttributeError):
        return False
    return any(
        e.get("reason") in {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}
        for e in errors
        if isinstance(e, dict)
    )


def send_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    provider: str,
    max_retries: int = 5,
    sleep: Callable[[float], None] = time.sleep,
    extra_retryable: Callable[[httpx.Response], bool] | None = None,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    **kwargs,
) -> httpx.Response:
    """Send with retries. ``deadline`` (on ``clock``) bounds the whole call, waits included."""

    def wait_or_give_up(wait: float) -> None:
        if deadline is not None and clock() + wait > deadline:
            raise DirectoryTimeoutError(f"{provider}: sync exceeded its time limit; try again later")
        sleep(wait)

    attempt = 0
    while True:
        if deadline is not None and clock() > deadline:
            raise DirectoryTimeoutError(f"{provider}: sync exceeded its time limit; try again later")
        try:
            # Never follow redirects: a bearer token must only go to the host we chose.
            response = client.request(method, url, follow_redirects=False, **kwargs)
        except httpx.TransportError as exc:
            if attempt >= max_retries:
                raise DirectoryError(
                    f"{provider}: network error talking to {_host(url)} ({type(exc).__name__})"
                ) from None
            wait = min(60.0, (2**attempt) + random.uniform(0, 1))
            log.warning("%s: network error to %s, retry %d in %.1fs", provider, _host(url), attempt + 1, wait)
            wait_or_give_up(wait)
            attempt += 1
            continue
        retryable = response.status_code in RETRY_STATUSES or (
            extra_retryable is not None and extra_retryable(response)
        )
        if not retryable or attempt >= max_retries:
            return response
        wait = retry_after_seconds(response, attempt)
        log.warning(
            "%s: HTTP %d from %s, retry %d in %.1fs",
            provider,
            response.status_code,
            _host(url),
            attempt + 1,
            wait,
        )
        wait_or_give_up(wait)
        attempt += 1


def require_api_url(url: str, allowed_host: str, path_prefix: str, provider: str) -> None:
    """Paging links come from the server; only follow them to the expected API endpoint.

    https only, exact host, default port, expected API path. This keeps a bearer token
    from ever being sent anywhere else.
    """
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        raise DirectoryError(f"{provider}: refusing to follow malformed paging link") from None
    if (
        parsed.scheme != "https"
        or parsed.hostname != allowed_host
        or port not in (None, 443)
        or parsed.username is not None
        or not parsed.path.startswith(path_prefix)
    ):
        raise DirectoryError(f"{provider}: refusing to follow paging link to unexpected host or path")


MAX_PAGES = 1000  # 1000 pages x 999 rows is far beyond a ~300-user tenant


class PagingGuard:
    """Stops runaway paging: page cap, repeated cursor detection, overall deadline."""

    def __init__(
        self,
        provider: str,
        deadline: float,
        clock: Callable[[], float] = time.monotonic,
        max_pages: int | None = None,
    ) -> None:
        self.provider = provider
        self.deadline = deadline
        self.clock = clock
        self.max_pages = max_pages or MAX_PAGES
        self.pages = 0
        self.cursors: set[str] = set()

    def check_deadline(self) -> None:
        if self.clock() > self.deadline:
            raise DirectoryTimeoutError(f"{self.provider}: sync exceeded its time limit; try again later")

    def before_page(self) -> None:
        self.check_deadline()
        self.pages += 1
        if self.pages > self.max_pages:
            raise DirectoryError(f"{self.provider}: too many result pages (>{self.max_pages}); stopping")

    def next_cursor(self, cursor: str | None) -> str | None:
        if cursor:
            if cursor in self.cursors:
                raise DirectoryError(f"{self.provider}: directory repeated a paging cursor; stopping")
            self.cursors.add(cursor)
        return cursor


# Only short identifier-like codes are ever echoed (e.g. invalid_grant, INVALID_ARGUMENT,
# notFound, Authorization_RequestDenied). Free text (messages, descriptions) never is, and
# neither is anything dotted (domains, emails, tokens).
_SAFE_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{0,63}")


def _safe_code(value: object) -> str:
    if isinstance(value, str) and _SAFE_CODE.fullmatch(value):
        return value
    return ""


def safe_error_code(response: httpx.Response) -> str:
    """Short, admin-safe error code from an OAuth/API error body; never echoes the body.

    * OAuth (``{"error": "invalid_grant"}``) -> ``HTTP 400 invalid_grant``
    * Google APIs (``{"error": {"code": 400, "status": "INVALID_ARGUMENT",
      "errors": [{"reason": "invalid"}]}}``) -> ``HTTP 400 INVALID_ARGUMENT invalid``
    * Microsoft Graph (``{"error": {"code": "Authorization_RequestDenied"}}``) -> that code

    Only values that look like identifiers are included; messages are always dropped.
    """
    status = f"HTTP {response.status_code}"
    try:
        body = response.json()
    except ValueError:
        return status
    if not isinstance(body, dict):
        return status
    err = body.get("error")
    parts: list[str] = []
    if isinstance(err, str):
        parts.append(_safe_code(err))
    elif isinstance(err, dict):
        parts.append(_safe_code(err.get("code")))  # string codes (Graph); Google's int is skipped
        parts.append(_safe_code(err.get("status")))  # Google canonical status
        errors = err.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            parts.append(_safe_code(errors[0].get("reason")))  # Google legacy reason
    seen: list[str] = []
    for part in parts:
        if part and part not in seen:
            seen.append(part)
    return " ".join([status, *seen])


def _host(url: str) -> str:
    return urlparse(url).hostname or "?"
