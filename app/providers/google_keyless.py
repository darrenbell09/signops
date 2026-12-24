"""Keyless Google credentials (slice 2g): runtime identity + IAM Credentials API.

No service account key exists outside Google. The SignOps server's own identity (the
attached service account on Google Cloud, or Workload Identity Federation elsewhere) holds
roles/iam.serviceAccountTokenCreator on the customer's service account (``signops-sync``):

* Directory reads, service account calling as itself: ``generateAccessToken`` for the
  four admin.directory.*.readonly scopes (no ``sub``).
* Gmail push (domain-wide delegation) and the optional GOOGLE_ADMIN_SUBJECT directory path:
  SignOps builds the JWT claims itself (``iss`` = the service account, ``sub`` = the user,
  the exact scopes, ``aud`` = the fixed token URL, ``exp`` = 1 hour), has Google sign them
  with ``signJwt``, and exchanges the result at the fixed OAuth token URL.

google-auth is only used to obtain the runtime identity's own access token
(cloud-platform scope). We deliberately do not use
``google.auth.impersonated_credentials``: its ``_make_copy()`` (behind ``with_scopes()`` and
``with_quota_project()``) does not copy ``subject``, so a copied credential silently stops
impersonating the user. Building the claims here avoids that class of bug and keeps the
existing retry, deadline, error-code and no-secrets-in-logs behaviour of the httpx code.

The runtime identity comes from exactly two places, never from gcloud's user login file:
GOOGLE_APPLICATION_CREDENTIALS pointing to a Workload Identity Federation credential
configuration (validated below before google-auth sees it), or the Google Cloud metadata
server when that variable is unset.

Tokens, signed JWTs and credential file contents are never logged or put in errors.
"""

from __future__ import annotations

import errno
import json
import os
import re
import stat
import threading
import time
from collections.abc import Callable
from urllib.parse import quote, urlsplit

try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None  # type: ignore[assignment]

import httpx

from app.config import ROOT, Settings
from app.providers.directory_http import (
    DirectoryAuthError,
    DirectoryConfigError,
    DirectoryError,
    safe_error_code,
)
from app.providers.google_service_account import TOKEN_URL

KEY_FILE = "key_file"
KEYLESS = "keyless"
AUTH_MODES = (KEY_FILE, KEYLESS)

IAM_CREDENTIALS_BASE = "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts"
RUNTIME_SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
STS_TOKEN_URL = "https://sts.googleapis.com/v1/token"
JWT_LIFETIME_SECONDS = 3600  # Google's maximum for signJwt assertions used with Google APIs

# Customer service accounts: NAME@PROJECT.iam.gserviceaccount.com. Kept strict because the
# value goes into the IAM Credentials URL and the JWT ``iss``.
SERVICE_ACCOUNT_EMAIL_RE = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]\.iam\.gserviceaccount\.com")
# Cloud metadata endpoints a WIF credential_source may read from (Azure IMDS, AWS IMDS v4/v6).
METADATA_HOSTS = {"169.254.169.254", "[fd00:ec2::254]", "fd00:ec2::254"}
AWS_VERIFY_URL_RE = re.compile(r"https://sts\.\{region\}\.amazonaws\.com(/|\?)")
IMPERSONATION_URL_RE = re.compile(
    r"https://iamcredentials\.googleapis\.com/v1/projects/-/serviceAccounts/(?P<sa>[^/:?#]+):generateAccessToken"
)
AUDIENCE_RE = re.compile(
    # Pool and provider IDs are 4-32 lowercase letters, digits and hyphens (stricter than [^/]+,
    # so "..", "?" and "#" can never appear).
    r"//iam\.googleapis\.com/projects/\d+/locations/global/workloadIdentityPools/(?!gcp-)[a-z0-9-]{4,32}"
    r"/providers/(?!gcp-)[a-z0-9-]{4,32}"
)
# "The prefix gcp- is reserved and can't be used in a pool or provider ID."
# https://docs.cloud.google.com/iam/docs/manage-workload-identity-pools-providers
# Mailbox addresses used as the JWT ``sub``: a plain addr-spec, never empty.
USER_EMAIL_RE = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
JWT_CLOCK_SKEW_SECONDS = 30  # iat slightly in the past tolerates small clock differences
MAX_CONFIG_BYTES = 64 * 1024
# Directories a file-sourced WIF subject token may live in (Kubernetes projected tokens and
# container secrets). GOOGLE_WIF_TOKEN_DIRS replaces this list.
DEFAULT_TOKEN_DIRS = ("/var/run/secrets", "/run/secrets")
# Keys SignOps understands. Anything else (client_secret, token_info_url, workforce settings,
# typos) is refused rather than handed to google-auth.
TOP_LEVEL_KEYS = {
    "type", "audience", "subject_token_type", "token_url", "credential_source",
    "service_account_impersonation_url", "service_account_impersonation", "universe_domain",
    "quota_project_id",
}
CREDENTIAL_SOURCE_KEYS = {
    "file", "url", "headers", "format", "environment_id", "region_url",
    "regional_cred_verification_url", "imdsv2_session_token_url", "executable",
}
FORMAT_KEYS = {"type", "subject_token_field_name"}
EXECUTABLE_KEYS = {"command", "timeout_millis", "output_file"}
IMPERSONATION_OPTION_KEYS = {"token_lifetime_seconds"}

TOKEN_CREATOR_HELP = (
    "Grant the SignOps runtime identity roles/iam.serviceAccountTokenCreator on "
    "GOOGLE_SERVICE_ACCOUNT_EMAIL only, and enable the IAM and IAM Service Account Credentials "
    "APIs in that project (scripts/google-setup.sh does both)."
)
RUNTIME_HELP = (
    "Keyless mode needs a runtime identity: run SignOps on Google Cloud with an attached service "
    "account (not GOOGLE_SERVICE_ACCOUNT_EMAIL itself), or set GOOGLE_APPLICATION_CREDENTIALS to a "
    "Workload Identity Federation credential configuration file."
)


# ---- configuration -------------------------------------------------------------------


def auth_mode(settings: Settings, key_file: str | None) -> tuple[str | None, str | None]:
    """(mode, problem). Keyless is only ever chosen explicitly with GOOGLE_AUTH_MODE=keyless.

    Unset keeps existing installs working: key_file when a key file is configured.
    """
    raw = (settings.google_auth_mode or "").strip().lower()
    if raw in AUTH_MODES:
        return raw, None
    if raw:
        return None, f"GOOGLE_AUTH_MODE must be '{KEYLESS}' or '{KEY_FILE}'."
    if key_file:
        return KEY_FILE, None
    return None, None


def service_account_email(settings: Settings) -> str:
    return (settings.google_service_account_email or "").strip().lower()


def service_account_email_problem(settings: Settings) -> str | None:
    value = service_account_email(settings)
    if not value:
        return "missing configuration: GOOGLE_SERVICE_ACCOUNT_EMAIL (e.g. signops-sync@PROJECT.iam.gserviceaccount.com)"
    if not SERVICE_ACCOUNT_EMAIL_RE.fullmatch(value):
        return "GOOGLE_SERVICE_ACCOUNT_EMAIL must be a service account address ending in .iam.gserviceaccount.com"
    return None


def runtime_credentials_file(settings: Settings) -> str | None:
    return (settings.google_application_credentials or "").strip() or None


def _url_host(url: object) -> str | None:
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return parts.netloc.lower() if parts.scheme in ("http", "https") else None


_MAXPATHLEN = 1024  # macOS F_GETPATH buffer size (MAXPATHLEN)


def opened_path(fd: int, path: str, st: os.stat_result) -> str:
    """The real path of the file behind ``fd`` after the open, or "" if it can't be confirmed.

    1. Linux: the kernel's view, ``/proc/self/fd/N``. A directory swapped for a symlink between
       resolving ``path`` and opening it shows up here.
    2. macOS: ``fcntl(fd, F_GETPATH)``, the kernel's path for the open descriptor.
    3. Otherwise: resolve ``path`` again now and return that only if it names the same inode
       as the open descriptor. A swap that stays in place resolves to the new location, which
       the caller's recheck then refuses; a swap that is undone in between is not caught here
       (weaker; SignOps is deployed on Linux).
    The caller rechecks the returned path against the allowlist and the protected files.
    """
    proc = f"/proc/self/fd/{fd}"
    if os.path.islink(proc):
        return os.path.realpath(proc)
    get_path = getattr(_fcntl, "F_GETPATH", None) if _fcntl is not None else None
    if get_path is not None:
        try:
            raw = _fcntl.fcntl(fd, get_path, bytes(_MAXPATHLEN))
        except OSError:
            raw = b""
        name = os.fsdecode(bytes(raw).split(b"\0", 1)[0])
        if name and os.path.isabs(name):
            return os.path.realpath(name)
    real = os.path.realpath(path)
    try:
        now = os.stat(real)
    except OSError:
        return ""
    return real if (now.st_dev, now.st_ino) == (st.st_dev, st.st_ino) else ""


def read_trusted_file(path: str, what: str, recheck: Callable[[str], None] | None = None) -> str:
    """Read a small config/token file safely: one open, checks on that same handle.

    O_NOFOLLOW refuses a symlink as the last path component, O_NONBLOCK keeps a FIFO from
    hanging the open, and fstat on the open descriptor means the file that was checked is the
    file that is read (no stat-then-open race). Only regular files owned by root or the SignOps
    user and not writable by group/others are accepted; at most 64 KB is read. ``recheck``, if
    given, is called with the opened file's real path (see opened_path) and must raise to refuse.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise DirectoryConfigError(f"google: {what} must not be a symlink; point to the file itself") from None
        raise DirectoryConfigError(f"google: cannot read {what}") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise DirectoryConfigError(f"google: {what} must be a regular file")
        if os.name == "posix":
            if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                raise DirectoryConfigError(
                    f"google: {what} is writable by other users; make it writable only by its "
                    "owner (chmod 644 or stricter)"
                )
            if st.st_uid not in (0, os.getuid()):
                raise DirectoryConfigError(f"google: {what} must be owned by root or by the user running SignOps")
        if recheck is not None:
            recheck(opened_path(fd, path, st))
        chunks, size = [], 0
        while size <= MAX_CONFIG_BYTES:
            chunk = os.read(fd, MAX_CONFIG_BYTES + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size > MAX_CONFIG_BYTES:
            raise DirectoryConfigError(f"google: {what} is larger than 64 KB")
    except OSError:
        raise DirectoryConfigError(f"google: cannot read {what}") from None
    finally:
        os.close(fd)
    try:
        return b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError:
        raise DirectoryConfigError(f"google: {what} is not UTF-8 text") from None


def token_dirs(settings: Settings | None) -> tuple[str, ...]:
    raw = settings.google_wif_token_dirs if settings is not None else None
    if raw is None:
        return DEFAULT_TOKEN_DIRS
    return tuple(d.strip() for d in raw.split(",") if d.strip())


def protected_paths(settings: Settings | None, config_path: str) -> list[str]:
    """Files a WIF token source may never point at: SignOps' own secrets and configs."""
    paths = [config_path, str(ROOT / ".env")]
    if settings is not None:
        paths += [
            settings.google_service_account_key_file or "",
            settings.gmail_push_service_account_key_file or "",
            settings.m365_client_cert_path or "",
        ]
    return [p for p in paths if p]


def check_token_file_path(path: object, dirs: tuple[str, ...], protected: list[str]) -> str:
    """Resolved path of a file-sourced subject token, or DirectoryConfigError.

    The path is resolved first (Kubernetes projected tokens are symlinks into a ``..data``
    directory), then checked against the allowlist; the resolved file is opened with
    O_NOFOLLOW by read_trusted_file, which checks the opened file's real path again.
    """
    where = "credential_source.file"
    if not isinstance(path, str) or not path or not os.path.isabs(path) or "\x00" in path:
        raise DirectoryConfigError(f"google: GOOGLE_APPLICATION_CREDENTIALS: {where} must be an absolute path")
    real = os.path.realpath(path)
    check_token_location(real, dirs, protected, os.path.basename(path))
    return real


def check_token_location(real: str, dirs: tuple[str, ...], protected: list[str], given_name: str = "") -> None:
    """Refuse a resolved token path outside the allowlist or naming a SignOps secret/config."""
    where = "credential_source.file"
    if not real:
        raise DirectoryConfigError(
            f"google: GOOGLE_APPLICATION_CREDENTIALS: could not confirm which file {where} opened"
        )
    names = {given_name, os.path.basename(real)}
    if ".env" in names or any(real == os.path.realpath(p) for p in protected):
        raise DirectoryConfigError(
            f"google: GOOGLE_APPLICATION_CREDENTIALS: {where} points to a SignOps secret or "
            "configuration file"
        )
    for d in dirs:
        if not os.path.isabs(d):
            continue
        root = os.path.realpath(d)
        if real != root and os.path.commonpath([real, root]) == root:
            return
    raise DirectoryConfigError(
        f"google: GOOGLE_APPLICATION_CREDENTIALS: {where} must be inside one of the token "
        f"directories in GOOGLE_WIF_TOKEN_DIRS ({', '.join(dirs) or 'none set'})"
    )


def _refuse_unknown(keys: object, allowed: set[str], where: str) -> None:
    unknown = sorted(set(keys) - allowed) if isinstance(keys, dict) else []
    if unknown:
        # Key names come from the file; show at most a few, truncated, never values.
        shown = ", ".join(k[:40] for k in unknown[:5] if isinstance(k, str))
        raise DirectoryConfigError(f"google: GOOGLE_APPLICATION_CREDENTIALS: unsupported {where} keys: {shown}")


def validate_external_account(
    path: str,
    allow_executable: bool = False,
    *,
    settings: Settings | None = None,
) -> dict:
    """Check a Workload Identity Federation credential configuration before google-auth uses it.

    google-auth does not validate externally sourced configurations, and such a file can make
    it call arbitrary URLs, read arbitrary files or run programs. Accept only what SignOps
    needs. Raises DirectoryConfigError with an admin-safe message (never the file contents).
    """
    env = "GOOGLE_APPLICATION_CREDENTIALS"
    raw = read_trusted_file(path, f"the file at {env}")
    try:
        data = json.loads(raw)
    except ValueError:
        raise DirectoryConfigError(f"google: the file at {env} is not valid JSON") from None
    if not isinstance(data, dict):
        raise DirectoryConfigError(f"google: the file at {env} is not a credential configuration")
    kind = data.get("type")
    if kind == "service_account":
        raise DirectoryConfigError(
            f"google: {env} points to a service account key, which keyless mode never uses. Use "
            "GOOGLE_AUTH_MODE=key_file with GOOGLE_SERVICE_ACCOUNT_KEY_FILE instead, or a Workload "
            "Identity Federation configuration."
        )
    if kind != "external_account":
        raise DirectoryConfigError(
            f"google: {env} must be a Workload Identity Federation credential configuration "
            "(type external_account)"
        )
    for field in ("token_info_url", "workforce_pool_user_project"):
        if field in data:
            raise DirectoryConfigError(f"google: {env}: workforce identity pools are not supported ({field})")
    _refuse_unknown(data, TOP_LEVEL_KEYS, "top-level")
    if data.get("token_url") != STS_TOKEN_URL:
        raise DirectoryConfigError(f"google: {env}: token_url must be {STS_TOKEN_URL}")
    if data.get("universe_domain", "googleapis.com") != "googleapis.com":
        raise DirectoryConfigError(f"google: {env}: only the googleapis.com universe is supported")
    audience = data.get("audience")
    if not isinstance(audience, str) or not AUDIENCE_RE.fullmatch(audience):
        raise DirectoryConfigError(
            f"google: {env}: audience must be //iam.googleapis.com/projects/NUMBER/locations/global/"
            "workloadIdentityPools/POOL/providers/PROVIDER"
        )
    if not isinstance(data.get("subject_token_type"), str):
        raise DirectoryConfigError(f"google: {env}: subject_token_type is missing")
    impersonation = data.get("service_account_impersonation_url")
    if impersonation is not None:
        match = IMPERSONATION_URL_RE.fullmatch(impersonation) if isinstance(impersonation, str) else None
        if not match or not SERVICE_ACCOUNT_EMAIL_RE.fullmatch(match.group("sa")):
            raise DirectoryConfigError(
                f"google: {env}: service_account_impersonation_url must be an IAM Credentials "
                "generateAccessToken URL for a service account address"
            )
        if settings is not None and match.group("sa") == service_account_email(settings):
            raise DirectoryConfigError(
                f"google: {env}: the runtime identity must be a different service account than "
                "GOOGLE_SERVICE_ACCOUNT_EMAIL (no self-impersonation)"
            )
    options = data.get("service_account_impersonation")
    if options is not None:
        if not isinstance(options, dict):
            raise DirectoryConfigError(f"google: {env}: service_account_impersonation must be an object")
        _refuse_unknown(options, IMPERSONATION_OPTION_KEYS, "service_account_impersonation")
    source = data.get("credential_source")
    if not isinstance(source, dict):
        raise DirectoryConfigError(f"google: {env}: credential_source is missing")
    if "certificate" in source:
        raise DirectoryConfigError(f"google: {env}: X.509 certificate credential sources are not supported yet")
    _refuse_unknown(source, CREDENTIAL_SOURCE_KEYS, "credential_source")
    if "executable" in source:
        if not allow_executable:
            raise DirectoryConfigError(
                f"google: {env}: executable credential sources are disabled; set "
                "GOOGLE_WIF_ALLOW_EXECUTABLE=true only if you trust this file and its command"
            )
        if not isinstance(source["executable"], dict):
            raise DirectoryConfigError(f"google: {env}: credential_source.executable must be an object")
        _refuse_unknown(source["executable"], EXECUTABLE_KEYS, "credential_source.executable")
    fmt = source.get("format")
    if fmt is not None:
        if not isinstance(fmt, dict) or fmt.get("type", "text") not in ("text", "json"):
            raise DirectoryConfigError(f"google: {env}: credential_source.format must be text or json")
        _refuse_unknown(fmt, FORMAT_KEYS, "credential_source.format")
    headers = source.get("headers")
    if headers is not None and not (
        isinstance(headers, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items())
    ):
        raise DirectoryConfigError(f"google: {env}: credential_source.headers must map names to strings")
    if "environment_id" in source and source["environment_id"] != "aws1":
        raise DirectoryConfigError(f"google: {env}: credential_source.environment_id must be aws1")
    for field in ("url", "region_url", "imdsv2_session_token_url"):
        if field in source and _url_host(source[field]) not in METADATA_HOSTS:
            raise DirectoryConfigError(
                f"google: {env}: credential_source.{field} must be a cloud metadata endpoint "
                "(169.254.169.254)"
            )
    verify = source.get("regional_cred_verification_url")
    if verify is not None and not (isinstance(verify, str) and AWS_VERIFY_URL_RE.match(verify)):
        raise DirectoryConfigError(
            f"google: {env}: credential_source.regional_cred_verification_url must be the AWS STS URL"
        )
    if "file" in source:
        check_token_file_path(source["file"], token_dirs(settings), protected_paths(settings, path))
    return data


def keyless_problems(settings: Settings) -> list[str]:
    """Local configuration problems for keyless mode. Never calls Google."""
    problems = []
    sa_problem = service_account_email_problem(settings)
    if sa_problem:
        problems.append(sa_problem)
    path = runtime_credentials_file(settings)
    if path:
        try:
            validate_external_account(path, settings.google_wif_allow_executable, settings=settings)
        except DirectoryConfigError as exc:
            problems.append(str(exc).removeprefix("google: "))
    return problems


# ---- runtime identity ------------------------------------------------------------------


def _load_runtime_credentials(settings: Settings):
    """google-auth credentials for the SignOps runtime identity (never gcloud user logins)."""
    path = runtime_credentials_file(settings)
    if path:
        # Build from the dict we validated (no second read of the file). Not
        # google.auth.load_credentials_from_file: for external accounts it also refreshes and
        # calls Cloud Resource Manager to look up a project ID SignOps does not need.
        info = validate_external_account(path, settings.google_wif_allow_executable, settings=settings)
        source = info["credential_source"]
        if source.get("environment_id") == "aws1":
            from google.auth import aws as module
        elif "executable" in source:
            from google.auth import pluggable as module
        elif "file" in source:
            # google-auth's own file supplier would open() the path with no checks on every
            # refresh; ours re-checks the allowlist and uses read_trusted_file each time.
            from google.auth import identity_pool

            rest = {k: v for k, v in info.items() if k != "credential_source"}
            supplier = _SafeFileSupplier(
                source["file"], source.get("format") or {}, token_dirs(settings), protected_paths(settings, path)
            )
            return identity_pool.Credentials.from_info(rest, scopes=RUNTIME_SCOPES, subject_token_supplier=supplier)
        else:
            from google.auth import identity_pool as module
        return module.Credentials.from_info(info, scopes=RUNTIME_SCOPES)
    from google.auth import compute_engine

    return compute_engine.Credentials(scopes=RUNTIME_SCOPES)


class _SafeFileSupplier:
    """Subject token from a file, read with the same checks as the WIF configuration."""

    def __init__(self, path: str, fmt: dict, dirs: tuple[str, ...], protected: list[str]) -> None:
        self._path, self._fmt, self._dirs, self._protected = path, fmt, dirs, protected

    def get_subject_token(self, context, request) -> str:
        real = check_token_file_path(self._path, self._dirs, self._protected)
        # Re-check where the open actually landed: a directory on the resolved path could have
        # been swapped for a symlink after check_token_file_path resolved it.
        content = read_trusted_file(
            real,
            "the WIF token file (credential_source.file)",
            recheck=lambda opened: check_token_location(opened, self._dirs, self._protected),
        )
        if self._fmt.get("type", "text") == "json":
            try:
                token = json.loads(content).get(self._fmt.get("subject_token_field_name"))
            except (ValueError, AttributeError):
                token = None
        else:
            token = content.strip()
        if not token or not isinstance(token, str):
            raise DirectoryConfigError("google: the WIF token file (credential_source.file) holds no token")
        return token


class RuntimeIdentity:
    """Thread-safe access token for the runtime identity (cloud-platform scope only)."""

    def __init__(self, settings: Settings, loader: Callable[[Settings], object] | None = None) -> None:
        self._settings = settings
        self._loader = loader or _load_runtime_credentials
        self._credentials = None
        self._lock = threading.Lock()

    def token(self) -> str:
        with self._lock:
            try:
                if self._credentials is None:
                    self._credentials = self._loader(self._settings)
                creds = self._credentials
                if not getattr(creds, "valid", False):
                    from google.auth.transport.requests import Request

                    creds.refresh(Request())
                token = creds.token
            except DirectoryConfigError:
                raise
            except Exception as exc:  # google-auth errors can quote responses: never echo them
                raise DirectoryConfigError(
                    f"google: could not get a token for the SignOps runtime identity "
                    f"({type(exc).__name__}). {RUNTIME_HELP}"
                ) from None
            if not token or not isinstance(token, str):
                raise DirectoryConfigError(f"google: the runtime identity returned no token. {RUNTIME_HELP}")
            return token


# ---- IAM Credentials calls -------------------------------------------------------------

Send = Callable[..., httpx.Response]


def valid_user_email(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 254 and bool(USER_EMAIL_RE.fullmatch(value))


def jwt_claims(sa_email: str, scopes: list[str], subject: str | None, now: int | None = None) -> dict:
    """Claims for the JWT-bearer grant. ``subject=None`` means no DWD; any other value must be
    a valid address, so an empty or malformed user can never silently drop ``sub``."""
    if subject is not None and not valid_user_email(subject):
        raise DirectoryConfigError("google: the user to impersonate must be a valid email address")
    iat = (int(time.time()) if now is None else now) - JWT_CLOCK_SKEW_SECONDS
    claims = {
        "iss": sa_email,
        "scope": " ".join(scopes),
        "aud": TOKEN_URL,
        "iat": iat,
        "exp": iat + JWT_LIFETIME_SECONDS,
    }
    if subject is not None:
        claims["sub"] = subject
    return claims


def _iam_url(sa_email: str, method: str) -> str:
    return f"{IAM_CREDENTIALS_BASE}/{quote(sa_email, safe='@')}:{method}"


def _iam_failure(res: httpx.Response, provider: str, action: str) -> DirectoryError:
    detail = safe_error_code(res)
    if res.status_code in (401, 403):
        return DirectoryConfigError(
            f"{provider}: Google refused {action} for GOOGLE_SERVICE_ACCOUNT_EMAIL ({detail}). "
            f"{TOKEN_CREATOR_HELP}"
        )
    if res.status_code == 404:
        return DirectoryConfigError(
            f"{provider}: GOOGLE_SERVICE_ACCOUNT_EMAIL was not found ({detail}). Check the address."
        )
    return DirectoryAuthError(f"{provider}: IAM Credentials {action} failed ({detail})")


def sign_jwt(send: Send, runtime: RuntimeIdentity, sa_email: str, claims: dict, provider: str) -> str:
    """Have Google sign ``claims`` as ``sa_email`` (IAM Credentials signJwt)."""
    res = send(
        "POST",
        _iam_url(sa_email, "signJwt"),
        json={"payload": json.dumps(claims, separators=(",", ":"))},
        headers={"Authorization": f"Bearer {runtime.token()}"},
    )
    if res.status_code != 200:
        raise _iam_failure(res, provider, "signJwt")
    try:
        signed = res.json().get("signedJwt")
    except (ValueError, AttributeError):
        signed = None
    if not signed or not isinstance(signed, str):
        raise DirectoryAuthError(f"{provider}: signJwt response had no signed JWT")
    return signed


def generate_access_token(
    send: Send, runtime: RuntimeIdentity, sa_email: str, scopes: list[str], provider: str
) -> tuple[str, int]:
    """(access token, seconds valid) for ``sa_email`` itself (IAM Credentials generateAccessToken)."""
    res = send(
        "POST",
        _iam_url(sa_email, "generateAccessToken"),
        json={"scope": list(scopes), "lifetime": f"{JWT_LIFETIME_SECONDS}s"},
        headers={"Authorization": f"Bearer {runtime.token()}"},
    )
    if res.status_code != 200:
        raise _iam_failure(res, provider, "generateAccessToken")
    try:
        body = res.json()
        token = body.get("accessToken")
        expire = body.get("expireTime")
    except (ValueError, AttributeError):
        token, expire = None, None
    if not token or not isinstance(token, str):
        raise DirectoryAuthError(f"{provider}: generateAccessToken response had no access token")
    seconds = JWT_LIFETIME_SECONDS
    if isinstance(expire, str):
        from datetime import datetime, timezone

        try:
            when = datetime.fromisoformat(expire.replace("Z", "+00:00"))
            if when.tzinfo is None:  # Google sends UTC; never read a bare time as local time
                when = when.replace(tzinfo=timezone.utc)
            seconds = int(when.timestamp() - time.time())
        except ValueError:
            pass
    return token, max(min(seconds, JWT_LIFETIME_SECONDS), 0)
