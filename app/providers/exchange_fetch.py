"""Certificate handling and the read-only Exchange subprocess."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12

from app.config import ROOT, Settings, get_settings
from app.providers.exchange_meta import ExchangeSyncError

log = logging.getLogger("signops.exchange")

ONMICROSOFT_RE = re.compile(
    r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?\.onmicrosoft\.com$",
    re.IGNORECASE,
)
GUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
SCRIPT_PATH = ROOT / "scripts" / "exchange-readonly-delegates.ps1"
MAX_JSON_BYTES = 32 * 1024 * 1024
EXCHANGE_SUBPROCESS_TIMEOUT = 600
CERT_PASSWORD_ENV = "SIGNOPS_EXCHANGE_CERT_PASSWORD"

_SECRET_SCRUB = re.compile(
    r"(?i)(password|secret|token|bearer|BEGIN\s+(RSA\s+)?PRIVATE\s+KEY|-----BEGIN)",
)
_JWT_SCRUB = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")

@dataclass(frozen=True)
class ExchangeStatus:
    state: str
    enabled: bool
    configured: bool
    missing: tuple[str, ...]
    reason: str
    organization: str


def scrub_exchange_stderr(text: str) -> str:
    if not text:
        return ""
    lines = []
    for line in text.splitlines():
        line = _JWT_SCRUB.sub("[redacted]", line)
        if _SECRET_SCRUB.search(line):
            lines.append("[redacted]")
        else:
            lines.append(line[:500])
    return "\n".join(lines)[:2000]


def _minimal_subprocess_env(password_env: str | None) -> dict[str, str]:
    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
    }
    if password_env and password_env in os.environ:
        env[password_env] = os.environ[password_env]
    for key in ("HOME", "LANG", "LC_ALL", "USER", "TMPDIR", "TEMP", "TMP"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env

def _auth_method(settings: Settings) -> str | None:
    if settings.m365_client_cert_path:
        return "certificate"
    if settings.m365_client_secret is not None and settings.m365_client_secret.get_secret_value():
        return "client_secret"
    return None


def _organization_valid(org: str) -> bool:
    return bool(org and ONMICROSOFT_RE.fullmatch(org.strip()))


def configuration_issues(settings: Settings | None = None) -> list[str]:
    s = settings or get_settings()
    missing: list[str] = []
    if not s.m365_tenant_id:
        missing.append("M365_TENANT_ID")
    if not s.m365_client_id:
        missing.append("M365_CLIENT_ID")
    method = _auth_method(s)
    if method is None:
        missing.append("M365_CLIENT_CERT_PATH")
    elif method == "client_secret":
        missing.append("M365_EXCHANGE_REQUIRES_CERTIFICATE")
    elif not Path(s.m365_client_cert_path or "").is_file():
        missing.append("M365_CLIENT_CERT_PATH")
    org = (s.m365_exchange_organization or "").strip()
    if not org:
        missing.append("M365_EXCHANGE_ORGANIZATION")
    elif not _organization_valid(org):
        missing.append("M365_EXCHANGE_ORGANIZATION_INVALID")
    if s.m365_exchange_delegate_sync and shutil.which("pwsh") is None:
        missing.append("PWSH")
    if s.m365_exchange_delegate_sync and not SCRIPT_PATH.is_file():
        missing.append("EXCHANGE_READONLY_SCRIPT")
    return missing


def status(*, last_exchange_status: str | None = None) -> ExchangeStatus:
    """Readiness for Exchange delegate sync; never includes secrets."""
    s = get_settings()
    org = (s.m365_exchange_organization or "").strip()
    if not s.m365_exchange_delegate_sync:
        return ExchangeStatus(
            state="off",
            enabled=False,
            configured=False,
            missing=(),
            reason="Exchange delegate sync is disabled (M365_EXCHANGE_DELEGATE_SYNC=0).",
            organization="",
        )
    issues = configuration_issues(s)
    if issues:
        reason = "Exchange delegate sync is enabled but not ready: " + ", ".join(issues) + "."
        if "M365_EXCHANGE_REQUIRES_CERTIFICATE" in issues:
            reason = (
                "Exchange app-only sign-in requires a certificate. "
                "Set M365_CLIENT_CERT_PATH; client secret auth cannot run Exchange sync."
            )
        return ExchangeStatus(
            state="unavailable",
            enabled=True,
            configured=False,
            missing=tuple(issues),
            reason=reason,
            organization=org if _organization_valid(org) else "",
        )
    if last_exchange_status == "connected":
        state = "connected"
        reason = "The last directory sync refreshed Send As and Send on Behalf delegates from Exchange."
    elif last_exchange_status == "missing_permission":
        state = "missing_permission"
        reason = (
            "Exchange denied read access. Run scripts/grant-m365-exchange-read.ps1 "
            "and confirm Exchange.ManageAsApp with the custom read-only role group."
        )
    elif last_exchange_status == "preview":
        state = "preview"
        reason = (
            "Exchange delegate sync is waiting for confirmation. Review the preview on Directory sync "
            "and run sync again with confirm_exchange_delegates=1."
        )
    elif last_exchange_status in ("unavailable", "error"):
        state = "unavailable"
        reason = "The last Exchange delegate step did not complete. Check SignOps logs and host tools (pwsh, ExchangeOnlineManagement)."
    else:
        state = "unavailable"
        reason = (
            "Exchange delegate sync is enabled and configured. It runs after each successful "
            "Microsoft 365 directory sync once Exchange permissions are granted."
        )
    return ExchangeStatus(
        state=state,
        enabled=True,
        configured=True,
        missing=(),
        reason=reason,
        organization=org,
    )


def _resolve_cert_path(settings: Settings) -> tuple[str, str, str]:
    """Return (pfx path, password env var name, password). Caller deletes temp PFX."""
    raw = settings.m365_client_cert_path or ""
    pem_path = Path(raw).resolve()
    if not pem_path.is_file():
        raise ExchangeSyncError("unavailable", "certificate path is not a readable file")
    password = (
        settings.m365_client_cert_password.get_secret_value().encode()
        if settings.m365_client_cert_password is not None
        else None
    )
    pem_bytes = pem_path.read_bytes()
    try:
        key = serialization.load_pem_private_key(pem_bytes, password=password)
        cert = x509.load_pem_x509_certificate(pem_bytes)
    except (ValueError, TypeError):
        raise ExchangeSyncError("unavailable", "M365_CLIENT_CERT_PATH must be PEM with key and certificate") from None

    pfx_password = secrets.token_urlsafe(24)
    pfx_bytes = pkcs12.serialize_key_and_certificates(
        name=b"signops-exchange",
        key=key,
        cert=cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(pfx_password.encode("utf-8")),
    )
    fd, tmp_path = tempfile.mkstemp(suffix=".pfx", prefix="signops-exo-")
    os.close(fd)
    path = Path(tmp_path)
    path.write_bytes(pfx_bytes)
    os.chmod(path, 0o600)
    return str(path), CERT_PASSWORD_ENV, pfx_password


def _parse_delegate_json(stdout: str) -> dict:
    if len(stdout.encode("utf-8")) > MAX_JSON_BYTES:
        raise ExchangeSyncError("unavailable", "Exchange script output exceeded size limit")
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        raise ExchangeSyncError("unavailable", "Exchange script returned invalid JSON") from None
    if not isinstance(data, dict):
        raise ExchangeSyncError("unavailable", "Exchange script JSON must be an object")
    return data


def _classify_failure(returncode: int, stderr: str, data: dict | None) -> str:
    blob = (stderr or "").lower()
    if data:
        err_text = " ".join(str(x) for x in (data.get("errors") or [])).lower()
        blob = f"{blob} {err_text}"
    deny_phrases = (
        "access is denied",
        "accessdenied",
        "access denied",
        "not authorized",
        "unauthorized",
        "forbidden",
        "insufficient privileges",
    )
    if any(x in blob for x in deny_phrases):
        return "missing_permission"
    if returncode != 0 or (data and not data.get("ok")):
        return "unavailable"
    return "unavailable"


def _format_exchange_script_error(stderr: str, data: dict | None) -> str:
    """Prefer scrubbed JSON errors over a generic failure when the script printed ok=false."""
    parts: list[str] = []
    if data and isinstance(data.get("errors"), list):
        joined = "; ".join(str(e) for e in data["errors"] if str(e).strip())
        if joined:
            parts.append(scrub_exchange_stderr(joined)[:500])
    if stderr:
        parts.append(stderr[:500])
    message = " | ".join(p for p in parts if p).strip()
    return message[:500] if message else "Exchange script failed"


def fetch_delegates(settings: Settings | None = None) -> dict:
    """Run the read-only Exchange script; return parsed JSON or raise ExchangeSyncError."""
    s = settings or get_settings()
    if not s.m365_exchange_delegate_sync:
        raise ExchangeSyncError("off", "exchange sync disabled")
    issues = configuration_issues(s)
    if issues:
        if "M365_EXCHANGE_REQUIRES_CERTIFICATE" in issues:
            raise ExchangeSyncError("unavailable", "certificate required for Exchange sync")
        raise ExchangeSyncError("unavailable", "exchange sync not configured: " + ", ".join(issues))

    pwsh = shutil.which("pwsh")
    if not pwsh:
        raise ExchangeSyncError("unavailable", "pwsh is not installed on this host")

    client_id = (s.m365_client_id or "").strip()
    org = (s.m365_exchange_organization or "").strip()
    if not GUID_RE.fullmatch(client_id) or not _organization_valid(org):
        raise ExchangeSyncError("unavailable", "invalid app id or organization")

    if not SCRIPT_PATH.is_file():
        raise ExchangeSyncError("unavailable", "exchange script is missing on the server")

    cert_path: str | None = None
    password_env: str | None = None
    pfx_password: str | None = None
    proc: subprocess.Popen[str] | None = None
    try:
        cert_path, password_env, pfx_password = _resolve_cert_path(s)
        argv = [
            pwsh,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(SCRIPT_PATH.resolve()),
            "-AppId",
            client_id,
            "-Organization",
            org,
            "-CertificateFilePath",
            cert_path,
        ]
        env = _minimal_subprocess_env(password_env)
        if password_env and pfx_password:
            env[password_env] = pfx_password
        if password_env:
            argv.extend(["-CertificatePasswordEnv", password_env])

        proc = subprocess.Popen(
            argv,
            shell=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            start_new_session=True,
        )
        try:
            stdout, stderr_raw = proc.communicate(timeout=EXCHANGE_SUBPROCESS_TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            proc.communicate()
            raise ExchangeSyncError("unavailable", "Exchange script timed out") from None
        completed = subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr_raw)
        stdout = completed.stdout or ""
        stderr = scrub_exchange_stderr(completed.stderr or "")
        data: dict | None = None
        try:
            # Script prints JSON as the last non-empty stdout line when banner-free.
            line = next((ln for ln in reversed(stdout.splitlines()) if ln.strip()), "")
            if line:
                data = _parse_delegate_json(line)
        except ExchangeSyncError:
            data = None

        if data is not None and data.get("ok") is not True:
            status_name = _classify_failure(completed.returncode or 1, stderr, data)
            raise ExchangeSyncError(status_name, _format_exchange_script_error(stderr, data))

        if completed.returncode != 0 or data is None:
            status_name = _classify_failure(completed.returncode, stderr, data)
            raise ExchangeSyncError(status_name, _format_exchange_script_error(stderr, data))

        errors_field = data.get("errors")
        if not isinstance(errors_field, list) or errors_field:
            status_name = _classify_failure(1, stderr, data)
            raise ExchangeSyncError(
                status_name,
                _format_exchange_script_error(stderr, data)
                if errors_field
                else "Exchange script reported errors",
            )
        mailboxes = data.get("mailboxes")
        if not isinstance(mailboxes, list):
            raise ExchangeSyncError("unavailable", "Exchange script mailboxes must be a list")
        for mb in mailboxes:
            if not isinstance(mb, dict):
                raise ExchangeSyncError("unavailable", "invalid mailbox entry in Exchange JSON")
            if "delegates" not in mb:
                raise ExchangeSyncError("unavailable", "Exchange mailbox entry missing delegates")
            delegates = mb["delegates"]
            if not isinstance(delegates, list) or not all(isinstance(d, str) for d in delegates):
                raise ExchangeSyncError("unavailable", "Exchange delegates must be a list of strings")
        return data
    finally:
        if cert_path and cert_path != (s.m365_client_cert_path or ""):
            try:
                Path(cert_path).unlink(missing_ok=True)
            except OSError:
                log.warning("could not delete temporary Exchange certificate file")
