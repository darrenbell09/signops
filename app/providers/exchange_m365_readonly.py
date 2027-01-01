"""Opt-in Exchange Online read-only delegate sync for Microsoft 365 (part B).

Shells out to scripts/exchange-readonly-delegates.ps1 with argv only. Never mutates Exchange.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app import leases, models, services
from app.config import ROOT, Settings, get_settings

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

EXCHANGE_DELEGATES_CONFIRMED_KEY = "exchange:delegates_confirmed"
EXCHANGE_DELEGATES_PREVIEWED_KEY = "exchange:delegates_previewed"
EXCHANGE_DELEGATES_PREVIEW_HASH_KEY = "exchange:delegates_preview_hash"


@dataclass(frozen=True)
class ExchangeStatus:
    state: str
    enabled: bool
    configured: bool
    missing: tuple[str, ...]
    reason: str
    organization: str


class ExchangeSyncError(Exception):
    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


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


def delegate_remove_limit(mapping_count: int) -> int:
    pct = max(get_settings().directory_sync_max_delegate_remove_pct, 0.0)
    return max(5, math.floor(mapping_count * pct / 100))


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


def _norm_external_id(ext: str) -> str:
    return (ext or "").strip().lower()


def _meta_flag(db: Session, key: str) -> bool:
    row = db.get(models.AppMeta, key)
    return row is not None and bool((row.value or "").strip())


def _set_meta_flag(db: Session, key: str) -> None:
    row = db.get(models.AppMeta, key)
    if row is None:
        db.add(models.AppMeta(key=key, value="1"))
    else:
        row.value = "1"


def _delegates_confirmed(db: Session) -> bool:
    return _meta_flag(db, EXCHANGE_DELEGATES_CONFIRMED_KEY)


def _set_delegates_confirmed(db: Session) -> None:
    _set_meta_flag(db, EXCHANGE_DELEGATES_CONFIRMED_KEY)


def _delegates_previewed(db: Session) -> bool:
    return _meta_flag(db, EXCHANGE_DELEGATES_PREVIEWED_KEY)


def _set_delegates_previewed(db: Session) -> None:
    _set_meta_flag(db, EXCHANGE_DELEGATES_PREVIEWED_KEY)


def _meta_value(db: Session, key: str) -> str:
    row = db.get(models.AppMeta, key)
    return (row.value or "").strip() if row is not None else ""


def _set_meta_value(db: Session, key: str, value: str) -> None:
    row = db.get(models.AppMeta, key)
    if row is None:
        db.add(models.AppMeta(key=key, value=value))
    else:
        row.value = value


def _preview_fingerprint(
    db: Session,
    org: models.Organization,
    organization: str,
    planned: list[tuple[models.Employee, list[int]]],
    payload: dict,
) -> str:
    employees = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.active.is_(True))
        .all()
    )
    plans = _parse_mailbox_plans(payload.get("mailboxes") or [], employees)
    projected = {plan.employee.id: _projected_shared_flag(plan) for plan in plans}
    parts = [organization.strip().lower()]
    for emp, ids in sorted(planned, key=lambda item: item[0].id):
        current = sorted(
            row.delegate_employee_id
            for row in db.query(models.SharedMailboxDelegate)
            .filter(
                models.SharedMailboxDelegate.organization_id == org.id,
                models.SharedMailboxDelegate.shared_employee_id == emp.id,
            )
            .all()
        )
        parts.append(
            f"{emp.id}:shared={int(projected.get(emp.id, bool(emp.is_shared_mailbox)))}:"
            f"now={','.join(str(i) for i in current)}:"
            f"plan={','.join(str(i) for i in sorted(ids))}"
        )
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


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
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.serialization import pkcs12
    except ImportError as exc:
        raise ExchangeSyncError("unavailable", "cryptography is required for Exchange certificate handling") from exc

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


def _shared_sync_mode(emp: models.Employee) -> str:
    mode = (emp.shared_mailbox_sync or "auto").strip().lower()
    return mode if mode in ("auto", "exclude", "force") else "auto"


@dataclass(frozen=True)
class _MailboxPlan:
    employee: models.Employee
    recipient_type: str
    match_kind: str  # m365_ext | email
    delegate_emails: list[str]
    mailbox_external_id: str


def _employee_indexes(employees: list[models.Employee]) -> tuple[dict[str, models.Employee], dict[str, models.Employee]]:
    by_email = {e.email.lower(): e for e in employees}
    by_m365_ext: dict[str, models.Employee] = {}
    for emp in employees:
        if emp.source == "m365" and emp.external_id:
            by_m365_ext[_norm_external_id(emp.external_id)] = emp
    return by_email, by_m365_ext


def _resolve_mailbox_employee(
    mb: dict,
    by_email: dict[str, models.Employee],
    by_m365_ext: dict[str, models.Employee],
) -> tuple[models.Employee | None, str]:
    ext = _norm_external_id(str(mb.get("external_id") or ""))
    smtp = str(mb.get("smtp") or "").strip().lower()
    if ext and ext in by_m365_ext:
        return by_m365_ext[ext], "m365_ext"
    if smtp and smtp in by_email:
        return by_email[smtp], "email"
    return None, "none"


def _parse_mailbox_plans(mailboxes: list, employees: list[models.Employee]) -> list[_MailboxPlan]:
    by_email, by_m365_ext = _employee_indexes(employees)
    plans: list[_MailboxPlan] = []
    for mb in mailboxes:
        if not isinstance(mb, dict):
            raise ExchangeSyncError("unavailable", "invalid mailbox entry in Exchange JSON")
        if "delegates" not in mb:
            raise ExchangeSyncError("unavailable", "mailbox entry missing delegates key")
        delegates_raw = mb["delegates"]
        if not isinstance(delegates_raw, list) or not all(isinstance(d, str) for d in delegates_raw):
            raise ExchangeSyncError("unavailable", "delegates must be a list of strings")
        rtype = str(mb.get("recipient_type") or "")
        if rtype not in ("SharedMailbox", "UserMailbox"):
            continue
        emp, match_kind = _resolve_mailbox_employee(mb, by_email, by_m365_ext)
        if emp is None or match_kind == "none":
            continue
        if rtype == "SharedMailbox" and match_kind != "m365_ext":
            continue
        if rtype == "UserMailbox" and match_kind not in ("m365_ext", "email"):
            continue
        delegate_emails = [str(d).strip().lower() for d in delegates_raw if d]
        plans.append(
            _MailboxPlan(
                emp,
                rtype,
                match_kind,
                delegate_emails,
                _norm_external_id(str(mb.get("external_id") or "")),
            )
        )
    return plans


def _projected_shared_flag(plan: _MailboxPlan) -> bool:
    emp = plan.employee
    mode = _shared_sync_mode(emp)
    flag_src = (emp.shared_mailbox_flag_source or "sync").strip().lower()
    if plan.recipient_type == "SharedMailbox" and mode != "exclude":
        if (
            plan.match_kind == "m365_ext"
            and emp.source == "m365"
            and _norm_external_id(emp.external_id) == plan.mailbox_external_id
        ):
            return True
    if (
        plan.recipient_type == "UserMailbox"
        and plan.match_kind == "m365_ext"
        and mode not in ("force", "exclude")
    ):
        if emp.is_shared_mailbox and flag_src in ("sync", "exchange"):
            return False
    return bool(emp.is_shared_mailbox)


def _delegate_ids_for_plan(
    plan: _MailboxPlan,
    by_email: dict[str, models.Employee],
    skipped: int,
    projected_shared: dict[int, bool] | None = None,
) -> tuple[list[int], int]:
    smtp = plan.employee.email.lower()
    delegate_ids: list[int] = []
    projected_shared = projected_shared or {}
    for d_email in plan.delegate_emails:
        if d_email == smtp:
            continue
        delegate = by_email.get(d_email)
        if delegate is None:
            skipped += 1
            continue
        is_shared = projected_shared.get(delegate.id, bool(delegate.is_shared_mailbox))
        if is_shared:
            skipped += 1
            continue
        delegate_ids.append(delegate.id)
    return delegate_ids, skipped


def _count_delegate_removals(
    db: Session, org: models.Organization, planned: list[tuple[models.Employee, list[int]]]
) -> int:
    total = 0
    for emp, new_ids in planned:
        current = sorted(
            row.delegate_employee_id
            for row in db.query(models.SharedMailboxDelegate)
            .filter(
                models.SharedMailboxDelegate.organization_id == org.id,
                models.SharedMailboxDelegate.shared_employee_id == emp.id,
            )
            .all()
        )
        new_sorted = sorted(new_ids)
        total += len(set(current) - set(new_sorted))
    return total


def plan_exchange_delegate_apply(
    db: Session,
    org: models.Organization,
    payload: dict,
) -> tuple[list[tuple[models.Employee, list[int]]], dict[str, int], int]:
    """Return (delegate writes, preview stats, skipped unknown trustees from script)."""
    mailboxes = payload.get("mailboxes") or []
    employees = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.active.is_(True))
        .all()
    )
    by_email, _by_m365 = _employee_indexes(employees)
    plans = _parse_mailbox_plans(mailboxes, employees)
    skipped = int(payload.get("skipped_unknown_delegates") or 0)
    projected_shared = {plan.employee.id: _projected_shared_flag(plan) for plan in plans}
    planned: list[tuple[models.Employee, list[int]]] = []
    preview = {"mailboxes": 0, "delegate_adds": 0, "delegate_removes": 0}
    for plan in plans:
        preview["mailboxes"] += 1
        delegate_ids, skipped = _delegate_ids_for_plan(
            plan, by_email, skipped, projected_shared
        )
        current = sorted(
            row.delegate_employee_id
            for row in db.query(models.SharedMailboxDelegate)
            .filter(
                models.SharedMailboxDelegate.organization_id == org.id,
                models.SharedMailboxDelegate.shared_employee_id == plan.employee.id,
            )
            .all()
        )
        preview["delegate_adds"] += len(set(delegate_ids) - set(current))
        preview["delegate_removes"] += len(set(current) - set(delegate_ids))
        planned.append((plan.employee, delegate_ids))
    return planned, preview, skipped


def _permission_label(raw: str | None) -> str:
    text = (raw or "").strip().lower().replace("_", " ").replace("-", " ")
    if "behalf" in text:
        return "Send on Behalf"
    return "Send As"


def _delegate_permission_map(payload: dict) -> dict[tuple[str, str], str]:
    """Optional mailbox.permissions [{email, permission}] → (mailbox, delegate) → one UI label.

    The worker may emit both Send As and Send on Behalf rows for the same delegate.
    Preview add/remove rows still show one pill; prefer Send As when both rights exist.
    Flat string delegates stay valid; missing labels default to Send As in the preview UI.
    """
    out: dict[tuple[str, str], str] = {}
    for mb in payload.get("mailboxes") or []:
        if not isinstance(mb, dict):
            continue
        mailbox = str(mb.get("smtp") or "").strip().lower()
        if not mailbox:
            continue
        perms = mb.get("permissions")
        if not isinstance(perms, list):
            continue
        for row in perms:
            if not isinstance(row, dict):
                continue
            email = str(row.get("email") or "").strip().lower()
            if not email:
                continue
            label = _permission_label(str(row.get("permission") or row.get("kind") or ""))
            key = (mailbox, email)
            # Preview UI is one pill per mapping; prefer Send As when both rights exist.
            if key in out and out[key] == "Send As":
                continue
            out[key] = label
    return out


def preview_exchange_delegate_changes(
    db: Session,
    org: models.Organization,
    payload: dict,
) -> dict:
    """Mailbox/delegate emails for a Review dialog. Read-only; does not mutate AppMeta."""
    employees = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.active.is_(True))
        .all()
    )
    by_id = {emp.id: emp for emp in employees}
    planned, preview, skipped = plan_exchange_delegate_apply(db, org, payload)
    organization = (get_settings().m365_exchange_organization or "").strip().lower()
    fingerprint = _preview_fingerprint(db, org, organization, planned, payload)
    perm_map = _delegate_permission_map(payload)
    adds: list[dict[str, str]] = []
    removes: list[dict[str, str]] = []
    for emp, delegate_ids in planned:
        current = {
            row.delegate_employee_id
            for row in db.query(models.SharedMailboxDelegate)
            .filter(
                models.SharedMailboxDelegate.organization_id == org.id,
                models.SharedMailboxDelegate.shared_employee_id == emp.id,
            )
            .all()
        }
        planned_set = set(delegate_ids)
        mailbox = emp.email.strip().lower()
        for did in sorted(planned_set - current):
            delegate = by_id.get(did)
            if delegate is None:
                continue
            d_email = delegate.email.strip().lower()
            adds.append(
                {
                    "mailbox_email": emp.email,
                    "delegate_email": delegate.email,
                    "permission": perm_map.get((mailbox, d_email), "Send As"),
                }
            )
        for did in sorted(current - planned_set):
            delegate = by_id.get(did)
            if delegate is None:
                continue
            d_email = delegate.email.strip().lower()
            removes.append(
                {
                    "mailbox_email": emp.email,
                    "delegate_email": delegate.email,
                    "permission": perm_map.get((mailbox, d_email), "Send As"),
                }
            )
    preview_matches = (
        _delegates_previewed(db)
        and _meta_value(db, EXCHANGE_DELEGATES_PREVIEW_HASH_KEY) == fingerprint
    )
    return {
        "ok": True,
        "state": "preview",
        "preview": preview,
        "adds": adds,
        "removes": removes,
        "skipped_unknown_delegates": skipped,
        "fingerprint_matches_stored_preview": preview_matches,
        "confirm_available": preview_matches,
        "preview_fingerprint": fingerprint,
    }


def live_delegate_preview_fingerprint(
    db: Session,
    org: models.Organization,
    payload: dict,
) -> str:
    """Fingerprint of the live Exchange plan (same inputs as Review delegates)."""
    planned, _preview, _skipped = plan_exchange_delegate_apply(db, org, payload)
    organization = (get_settings().m365_exchange_organization or "").strip().lower()
    return _preview_fingerprint(db, org, organization, planned, payload).strip().lower()


def store_delegate_preview(db: Session, fingerprint: str) -> None:
    """Record a preview hash so Review delegates can Confirm the current plan."""
    _set_delegates_previewed(db)
    _set_meta_value(db, EXCHANGE_DELEGATES_PREVIEW_HASH_KEY, fingerprint.strip().lower())


def stored_preview_fingerprint(db: Session) -> str:
    return (_meta_value(db, EXCHANGE_DELEGATES_PREVIEW_HASH_KEY) or "").strip().lower()


def reviewed_fingerprint_matches_stored(db: Session, reviewed: str | None) -> bool:
    """True when the admin's reviewed fingerprint still equals the stored preview hash."""
    if not reviewed:
        return False
    stored = stored_preview_fingerprint(db)
    if not stored:
        return False
    return hmac.compare_digest(reviewed.strip().lower(), stored)


def reviewed_fingerprint_matches_live(reviewed: str | None, live: str | None) -> bool:
    """True when the reviewed fingerprint equals the live Exchange plan hash."""
    if not reviewed or not live:
        return False
    return hmac.compare_digest(reviewed.strip().lower(), live.strip().lower())


def apply_delegate_snapshot(
    db: Session,
    org: models.Organization,
    payload: dict,
    *,
    skipped_unknown_external: int = 0,
    actor: str = "it-admin",
) -> int:
    """Apply a successful Exchange JSON snapshot to SignOps. Returns skipped-unknown-delegate count."""
    if payload.get("ok") is not True:
        raise ExchangeSyncError("unavailable", "refusing partial or failed Exchange snapshot")
    errors_field = payload.get("errors")
    if not isinstance(errors_field, list) or errors_field:
        raise ExchangeSyncError("unavailable", "refusing partial or failed Exchange snapshot")
    mailboxes = payload.get("mailboxes") or []
    if not isinstance(mailboxes, list):
        raise ExchangeSyncError("unavailable", "invalid mailboxes in Exchange JSON")

    employees = (
        db.query(models.Employee)
        .filter(models.Employee.organization_id == org.id, models.Employee.active.is_(True))
        .all()
    )
    by_email, _by_m365_ext = _employee_indexes(employees)
    plans = _parse_mailbox_plans(mailboxes, employees)
    skipped = int(payload.get("skipped_unknown_delegates") or 0) + skipped_unknown_external

    try:
        with db.begin_nested():
            for plan in plans:
                emp = plan.employee
                mode = _shared_sync_mode(emp)
                flag_src = (emp.shared_mailbox_flag_source or "sync").strip().lower()
                if plan.recipient_type == "SharedMailbox" and mode != "exclude":
                    if (
                        plan.match_kind == "m365_ext"
                        and emp.source == "m365"
                        and _norm_external_id(emp.external_id) == plan.mailbox_external_id
                        and not emp.is_shared_mailbox
                    ):
                        emp.is_shared_mailbox = True
                        emp.shared_mailbox_flag_source = "exchange"
                        services.audit(
                            db,
                            org.id,
                            "shared_mailbox_flag_changed",
                            f"email={emp.email} is_shared_mailbox=False->True source=exchange "
                            f"flag_source=exchange external_id={plan.mailbox_external_id}",
                            actor=actor,
                        )
                elif (
                    plan.recipient_type == "UserMailbox"
                    and plan.match_kind == "m365_ext"
                    and mode not in ("force", "exclude")
                ):
                    if emp.is_shared_mailbox and flag_src in ("sync", "exchange"):
                        emp.is_shared_mailbox = False
                        emp.shared_mailbox_flag_source = "sync"
                        services.audit(
                            db,
                            org.id,
                            "shared_mailbox_flag_changed",
                            f"email={emp.email} is_shared_mailbox=True->False source=exchange "
                            f"UserMailbox flag_source={flag_src}_clear",
                            actor=actor,
                        )
            projected_shared = {plan.employee.id: bool(plan.employee.is_shared_mailbox) for plan in plans}
            planned: list[tuple[models.Employee, list[int]]] = []
            for plan in plans:
                delegate_ids, skipped = _delegate_ids_for_plan(
                    plan, by_email, skipped, projected_shared
                )
                planned.append((plan.employee, delegate_ids))
            for emp, delegate_ids in planned:
                try:
                    services.replace_shared_mailbox_delegates(
                        db, org, emp, delegate_ids, actor=actor
                    )
                except ValueError as exc:
                    log.warning("exchange delegate replace failed for %s: %s", emp.email, exc)
                    raise ExchangeSyncError(
                        "unavailable", f"delegate replace failed for {emp.email}"
                    ) from exc
    except ExchangeSyncError:
        raise
    except Exception as exc:
        log.warning("exchange delegate apply rolled back: %s", type(exc).__name__)
        raise ExchangeSyncError("unavailable", "delegate apply failed; no delegates changed") from exc
    return skipped


def run_exchange_delegate_step(
    db: Session,
    org: models.Organization,
    lease: leases.Lease,
    *,
    lease_ttl: float,
    run: models.DirectorySyncRun | None = None,
    actor: str = "it-admin",
    allow_delegate_removals: int = 0,
    confirm_exchange_delegates: bool = False,
    exchange_preview_fingerprint: str | None = None,
) -> tuple[str, int, str | None]:
    """After Graph directory sync committed: fetch Exchange delegates and apply. Never rolls back Graph."""
    st = status()
    if not st.enabled:
        return "off", 0, None
    if not st.configured:
        return "unavailable", 0, None
    try:
        leases.assert_held_in(db, lease, ttl=lease_ttl)
        db.commit()
        payload = fetch_delegates()
        leases.assert_held_in(db, lease, ttl=lease_ttl)
        planned, preview, skipped_script = plan_exchange_delegate_apply(db, org, payload)
        organization = (get_settings().m365_exchange_organization or "").strip().lower()
        fingerprint = _preview_fingerprint(db, org, organization, planned, payload)
        already_confirmed = _delegates_confirmed(db) and _meta_value(
            db, EXCHANGE_DELEGATES_CONFIRMED_KEY
        ) in ("1", organization)
        stored_fingerprint = stored_preview_fingerprint(db)
        preview_matches = (
            _delegates_previewed(db)
            and bool(stored_fingerprint)
            and hmac.compare_digest(stored_fingerprint, fingerprint.strip().lower())
        )
        reviewed_fingerprint = (exchange_preview_fingerprint or "").strip().lower()
        # Manual Confirm (dialog or checkbox) always binds to the reviewed plan,
        # including after the org is already confirmed. Scheduled runs omit confirm
        # and keep applying later Exchange reads under the removal-limit guard.
        if confirm_exchange_delegates and stored_fingerprint and _delegates_previewed(db):
            if not reviewed_fingerprint:
                msg = "exchange: confirm requires exchange_preview_fingerprint from Review delegates"
                services.audit(db, org.id, "exchange_delegate_blocked", msg[:500], actor=actor)
                db.flush()
                return "error", skipped_script, msg[:500]
            if not hmac.compare_digest(reviewed_fingerprint, stored_fingerprint):
                msg = (
                    "exchange: reviewed preview does not match stored preview; "
                    "open Review delegates again"
                )
                services.audit(db, org.id, "exchange_delegate_blocked", msg[:500], actor=actor)
                db.flush()
                return "error", skipped_script, msg[:500]
            if not hmac.compare_digest(reviewed_fingerprint, fingerprint.lower()):
                msg = (
                    "exchange: reviewed preview does not match current Exchange plan; "
                    "open Review delegates again"
                )
                services.audit(db, org.id, "exchange_delegate_blocked", msg[:500], actor=actor)
                if already_confirmed:
                    # GET preview is read-only, so store the live plan for the next Review.
                    store_delegate_preview(db, fingerprint)
                    db.flush()
                    return (
                        "preview",
                        skipped_script,
                        f"{msg[:500]}; exchange: preview pending confirmation",
                    )
                db.flush()
                return "error", skipped_script, msg[:500]
            preview_matches = True
        # First successful Exchange read is always a preview, even if confirm is set on that run.
        may_apply = already_confirmed or (confirm_exchange_delegates and preview_matches)
        if not may_apply:
            preview_detail = (
                f"mailboxes={preview['mailboxes']} delegate_adds={preview['delegate_adds']} "
                f"delegate_removes={preview['delegate_removes']}"
            )
            services.audit(
                db, org.id, "exchange_delegate_preview", preview_detail, actor=actor
            )
            log.info("exchange delegate preview pending confirmation: %s", preview_detail)
            _set_delegates_previewed(db)
            _set_meta_value(db, EXCHANGE_DELEGATES_PREVIEW_HASH_KEY, fingerprint)
            db.flush()
            return (
                "preview",
                skipped_script,
                f"exchange: preview pending confirmation ({preview_detail})",
            )
        removals = _count_delegate_removals(db, org, planned)
        planned_ids = [emp.id for emp, _ids in planned]
        mapping_count = 0
        if planned_ids:
            mapping_count = (
                db.query(models.SharedMailboxDelegate)
                .filter(
                    models.SharedMailboxDelegate.organization_id == org.id,
                    models.SharedMailboxDelegate.shared_employee_id.in_(planned_ids),
                )
                .count()
            )
        limit = delegate_remove_limit(mapping_count)
        wipe = mapping_count > 0 and removals >= mapping_count
        if (wipe or removals > limit) and removals > allow_delegate_removals:
            msg = (
                f"exchange: would remove {removals} delegate mappings (limit {limit}); "
                f"re-run with allow_delegate_removals={removals}"
            )
            services.audit(
                db, org.id, "exchange_delegate_blocked", msg[:500], actor=actor
            )
            db.flush()
            return "error", skipped_script, msg[:500]
        leases.assert_held_in(db, lease, ttl=lease_ttl)
        skipped = apply_delegate_snapshot(db, org, payload, actor=actor)
        if confirm_exchange_delegates and not already_confirmed:
            _set_meta_value(db, EXCHANGE_DELEGATES_CONFIRMED_KEY, organization or "1")
        db.flush()
        return "connected", skipped, None
    except ExchangeSyncError as exc:
        log.warning("exchange delegate sync failed (%s): %s", exc.status, exc)
        return exc.status, 0, f"exchange: {exc}"[:500]
    except leases.LeaseLost:
        log.warning("exchange delegate sync skipped: directory lease lost")
        return "unavailable", 0, "exchange: directory lease lost"