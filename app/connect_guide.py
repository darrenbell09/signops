"""Guided Microsoft 365 and Google Workspace connect.

Easy path: SignOps generates the Microsoft certificate, the admin runs a browser
sign-in script, and Google uses the existing keyless Cloud Shell command. No device
code. No OpenSSL for the admin. No Google key file on the Easy path.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import stat
from pathlib import Path

import app.db as dbmod
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import setup_wizard
from app import sso
from app.config import ROOT, get_settings
from app.models import AppMeta, DirectorySyncRun, Organization
from app.providers.directory_google import CUSTOMER_ID_RE, GoogleWorkspaceDirectoryProvider
from app.providers.directory_m365 import Microsoft365DirectoryProvider
from app.providers.google_keyless import SERVICE_ACCOUNT_EMAIL_RE

router = APIRouter()

M365_PERMISSIONS = ("User.Read.All", "GroupMember.Read.All")
GOOGLE_DWD_SCOPE = "https://www.googleapis.com/auth/gmail.settings.basic"

META_M365_TENANT = "connect:m365_tenant_id"
META_M365_CLIENT = "connect:m365_client_id"
META_M365_CERT = "connect:m365_cert_path"
META_GOOGLE_EMAIL = "connect:google_sa_email"
META_GOOGLE_CUSTOMER = "connect:google_customer_id"
META_GOOGLE_MODE = "connect:google_auth_mode"


class M365SaveBody(BaseModel):
    tenant_id: str = Field(min_length=8, max_length=80)
    client_id: str = Field(min_length=8, max_length=80)


class M365RotateBody(BaseModel):
    confirm: bool = False


class GoogleSaveBody(BaseModel):
    service_account_email: str = Field(min_length=8, max_length=200)
    customer_id: str = Field(min_length=2, max_length=40)
    project_id: str = Field(default="", max_length=80)
    runtime_principal: str = Field(default="", max_length=300)


def _plain(code: str, message: str, status: int = 400) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def _meta(db: Session, key: str) -> str:
    row = db.get(AppMeta, key)
    return row.value if row is not None else ""


def _set_meta(db: Session, key: str, value: str) -> None:
    row = db.get(AppMeta, key)
    if row is None:
        db.add(AppMeta(key=key, value=value))
    else:
        row.value = value


def cert_paths() -> tuple[Path, Path]:
    folder = setup_wizard.secrets_dir()
    return folder / "m365.pem", folder / "m365.cer"


def certificate_exists() -> bool:
    pem_path, _cer_path = cert_paths()
    return pem_path.is_file()


def _under_system_temp(path: Path) -> bool:
    """True when path lives under a system temp root (lost on cold start / multi-instance)."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    text = str(resolved)
    temps = []
    for key in ("TMPDIR", "TMP", "TEMP"):
        value = (os.environ.get(key) or "").strip()
        if value:
            temps.append(value)
    temps.extend(["/tmp", "/var/tmp"])
    for root in temps:
        try:
            root_path = Path(root).resolve()
        except OSError:
            root_path = Path(root)
        if text == str(root_path) or text.startswith(str(root_path) + os.sep):
            return True
    return False


def _ephemeral_host() -> bool:
    """True on known serverless / explicit ephemeral hosts (not ordinary /tmp pytest paths)."""
    return bool(
        os.environ.get("VERCEL")
        or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
        or os.environ.get("SIGNOPS_EPHEMERAL_FS") == "1"
    )


def persistence_issues() -> list[dict]:
    """Plain-English blockers when directory connect cannot survive the next request.

    Ordinary single-process installs (including pytest under /tmp) are not blocked. Hosts that
    set VERCEL, AWS_LAMBDA_FUNCTION_NAME, or SIGNOPS_EPHEMERAL_FS=1 fail closed before Prepare.
    """
    issues: list[dict] = []
    if not _ephemeral_host():
        return issues
    url = (os.environ.get("DATABASE_URL") or "").strip()
    sqlite_tmp = url.startswith("sqlite:///") and _under_system_temp(Path(url.removeprefix("sqlite:///")))
    postgres = url.startswith("postgres://") or url.startswith("postgresql://")
    if sqlite_tmp or not postgres:
        issues.append({
            "code": "ephemeral_database",
            "message": (
                "This SignOps host is serverless (or marked ephemeral) and does not keep a durable "
                "database. Directory connection settings are lost between requests or cold starts, "
                "so connect cannot finish here. Set DATABASE_URL to PostgreSQL (or SQLite on a "
                "mounted volume), then open Connect again."
            ),
            "docs": "docs/troubleshooting.md (Directory connect goes in circles)",
        })
    issues.append({
        "code": "ephemeral_certificate_storage",
        "message": (
            "Microsoft 365 connect needs a certificate file that survives the next request. "
            "This host is serverless (or marked ephemeral), so Prepare cannot finish safely. "
            "Mount a persistent volume and set M365_CLIENT_CERT_PATH there, or set "
            "M365_TENANT_ID, M365_CLIENT_ID and M365_CLIENT_CERT_PATH in the environment on a "
            "durable host."
        ),
        "docs": "docs/self-hosted-setup.md",
    })
    return issues


def connect_status_payload() -> dict:
    """What the Connect UI needs: blockers, saved IDs (never secrets), provider readiness."""
    from app.providers.exchange_m365_readonly import status as exchange_worker_status

    issues = persistence_issues()
    db = dbmod.SessionLocal()
    try:
        saved = {
            "m365_tenant_id": _meta(db, META_M365_TENANT),
            "m365_client_id": _meta(db, META_M365_CLIENT),
            "m365_certificate_present": certificate_exists(),
            "google_service_account_email": _meta(db, META_GOOGLE_EMAIL),
            "google_customer_id": _meta(db, META_GOOGLE_CUSTOMER),
        }
        org = db.query(Organization).order_by(Organization.id).first()
        last_exchange: str | None = None
        if org is not None:
            last_run = (
                db.query(DirectorySyncRun)
                .filter(
                    DirectorySyncRun.organization_id == org.id,
                    DirectorySyncRun.provider == "m365",
                )
                .order_by(DirectorySyncRun.id.desc())
                .first()
            )
            if last_run is not None:
                last_exchange = last_run.exchange_status
    finally:
        db.close()
    m365 = Microsoft365DirectoryProvider().status()
    google = GoogleWorkspaceDirectoryProvider().status()
    exo = exchange_worker_status(last_exchange_status=last_exchange)
    project_id, runtime_principal = derived_google_ids()
    blocked = bool(issues)
    return {
        "ok": True,
        "can_prepare_m365": not any(i["code"] == "ephemeral_certificate_storage" for i in issues),
        "can_save_directory": not any(i["code"] == "ephemeral_database" for i in issues),
        "issues": issues,
        "banner": {
            "blocked": blocked,
            "message": (
                "This host can't store connection settings, so directory connect is off."
                if blocked else ""
            ),
        },
        "saved": saved,
        "google": {
            "project_id": project_id,
            "runtime_principal": runtime_principal,
        },
        "providers": [m365, google],
        "permissions": {"m365": list(M365_PERMISSIONS)},
        "exchange": {
            "enabled": exo.enabled,
            "state": exo.state,
            "configured": exo.configured,
            "organization": exo.organization,
            "reason": exo.reason,
            "missing": list(exo.missing),
            "grant_script_path": "scripts/grant-m365-exchange-read.ps1",
            "last_sync_status": last_exchange or "off",
            "env_enable": "M365_EXCHANGE_DELEGATE_SYNC=1",
            "env_organization": "M365_EXCHANGE_ORGANIZATION=example.onmicrosoft.com",
        },
        "next_step": (
            "This host can't store connection settings, so directory connect is off."
            if blocked
            else "Prepare the Microsoft 365 script or the Google Cloud Shell command, save the IDs, then validate."
        ),
    }


def _public_certificate_pem_from_private(pem_bytes: bytes) -> bytes:
    text = pem_bytes.decode("utf-8")
    start = text.find("-----BEGIN CERTIFICATE-----")
    end = text.find("-----END CERTIFICATE-----")
    if start < 0 or end < 0:
        raise ValueError("The saved Microsoft 365 certificate is incomplete.")
    block = text[start : end + len("-----END CERTIFICATE-----")] + "\n"
    cert = x509.load_pem_x509_certificate(block.encode("utf-8"))
    return cert.public_bytes(serialization.Encoding.PEM)


def ensure_m365_certificate() -> None:
    """Keep the existing private key. Rebuild only the public certificate file if it is missing."""
    pem_path, cer_path = cert_paths()
    if pem_path.is_file():
        if not cer_path.is_file():
            _write_owner_only(cer_path, _public_certificate_pem_from_private(pem_path.read_bytes()))
        return
    generate_m365_certificate()


def _write_owner_only(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def generate_m365_certificate() -> Path:
    pem_path, cer_path = cert_paths()
    pem_path.parent.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SignOps Microsoft 365")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ) + cert.public_bytes(serialization.Encoding.PEM)
    _write_owner_only(pem_path, pem)
    _write_owner_only(cer_path, cert.public_bytes(serialization.Encoding.PEM))
    return pem_path


def public_certificate_pem() -> str:
    _, cer_path = cert_paths()
    if not cer_path.is_file():
        return ""
    return cer_path.read_text(encoding="utf-8")


def m365_script(public_pem: str) -> str:
    pem = public_pem.strip()
    return f"""# SignOps Microsoft 365 connect.
# Run this on your own computer in Windows PowerShell or PowerShell 7.
# Do not run it in Azure Cloud Shell. Cloud Shell cannot open a browser and falls back to a device code.
# Prerequisite: Install-Module Microsoft.Graph -Scope CurrentUser
$ErrorActionPreference = 'Stop'
if ($env:ACC_CLOUD -or $env:CLOUD_SHELL -or ($env:AZUREPS_HOST_ENVIRONMENT -match 'cloud-shell')) {{
  throw 'Run this script on your own computer with a browser. Azure Cloud Shell cannot open that sign-in and would fall back to a device code.'
}}
if ($env:WSL_DISTRO_NAME -or $env:WSL_INTEROP) {{
  throw 'Run this script in Windows PowerShell on your own computer. This environment cannot open the browser sign-in, and Microsoft Graph would fall back to a device code.'
}}
if (-not [Environment]::UserInteractive) {{
  throw 'Run this script in an interactive PowerShell window on your own computer so the browser sign-in can open.'
}}
$onWindows = $false
$isMac = $false
try {{
  $onWindows = [bool]([System.Runtime.InteropServices.RuntimeInformation]::IsOSPlatform([System.Runtime.InteropServices.OSPlatform]::Windows))
  $isMac = [bool]([System.Runtime.InteropServices.RuntimeInformation]::IsOSPlatform([System.Runtime.InteropServices.OSPlatform]::OSX))
}} catch {{
  $onWindows = $false
  $isMac = $false
}}
if (-not $onWindows -and -not $isMac) {{
  throw 'Run this script on Windows or macOS with a browser. Linux cannot be used, because Microsoft Graph would fall back to a device code.'
}}
if (-not (Get-Module -ListAvailable -Name Microsoft.Graph.Authentication)) {{
  throw 'Install the Microsoft Graph module first: Install-Module Microsoft.Graph -Scope CurrentUser'
}}
Connect-MgGraph -Scopes 'Application.ReadWrite.All','AppRoleAssignment.ReadWrite.All' -NoWelcome -ContextScope Process
$context = Get-MgContext
if (-not $context -or -not $context.TokenCredentialType -or ([string]$context.TokenCredentialType -ne 'InteractiveBrowser')) {{
  if ($context) {{ Disconnect-MgGraph | Out-Null }}
  throw 'Microsoft sign-in did not use a browser. Device code sign-in is not allowed. Run the script again on your own computer with a browser.'
}}
$certPem = @"
{pem}
"@
$b64 = ($certPem -replace '-----BEGIN CERTIFICATE-----','' -replace '-----END CERTIFICATE-----','' -replace '\\s','')
$cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 -ArgumentList @(,[Convert]::FromBase64String($b64))
# Upload only the public certificate. The private key stays on the SignOps server.
$app = New-MgApplication -DisplayName 'SignOps Directory Read' -SignInAudience 'AzureADMyOrg' -KeyCredentials @(@{{
  Type = 'AsymmetricX509Cert'; Usage = 'Verify'; Key = $cert.RawData
}})
$sp = New-MgServicePrincipal -AppId $app.AppId
$graph = Get-MgServicePrincipal -Filter "appId eq '00000003-0000-0000-c000-000000000000'"
foreach ($name in @('User.Read.All','GroupMember.Read.All')) {{
  $role = $graph.AppRoles | Where-Object {{ $_.Value -eq $name -and $_.AllowedMemberTypes -contains 'Application' }}
  New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $sp.Id -PrincipalId $sp.Id -ResourceId $graph.Id -AppRoleId $role.Id
}}
Write-Host "Tenant ID: $((Get-MgContext).TenantId)"
Write-Host "Client ID: $($app.AppId)"
Write-Host "A Global Administrator or Privileged Role Administrator must grant admin consent."
Disconnect-MgGraph | Out-Null
"""


_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_RUNTIME = re.compile(r"^(serviceAccount|user):[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$")


def derived_google_ids() -> tuple[str, str]:
    """Project and runtime identity from the environment, when this host already knows them."""
    project = (os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCLOUD_PROJECT") or "").strip()
    runtime = (os.environ.get("SIGNOPS_RUNTIME_PRINCIPAL") or "").strip()
    email = (os.environ.get("SIGNOPS_RUNTIME_SERVICE_ACCOUNT") or "").strip()
    if not runtime and email:
        runtime = email if email.startswith("serviceAccount:") else f"serviceAccount:{email}"
    return project, runtime


def google_command(project_id: str, runtime_principal: str) -> str:
    project = project_id.strip()
    runtime = runtime_principal.strip()
    if not project or not runtime:
        derived_project, derived_runtime = derived_google_ids()
        project = project or derived_project
        runtime = runtime or derived_runtime
    if project and not _PROJECT_ID.fullmatch(project):
        raise _plain("bad_project", "Enter the Google Cloud project ID for SignOps.")
    if runtime and not _RUNTIME.fullmatch(runtime):
        raise _plain("bad_runtime", "Enter the SignOps runtime identity, for example serviceAccount:signops-runtime@PROJECT.iam.gserviceaccount.com.")
    if project and runtime:
        return (
            "bash scripts/google-setup.sh "
            f"--project {project} "
            f"--runtime-principal '{runtime}'"
        )
    return (
        "bash -c 'read -r -p \"Google Cloud project ID: \" PROJECT; "
        "read -r -p \"SignOps runtime identity: \" RUNTIME; "
        "bash scripts/google-setup.sh --project \"$PROJECT\" --runtime-principal \"$RUNTIME\"'"
    )


def apply_connect_overlay(settings) -> None:
    db = dbmod.SessionLocal()
    try:
        tenant = _meta(db, META_M365_TENANT)
        client = _meta(db, META_M365_CLIENT)
        cert = _meta(db, META_M365_CERT)
        if tenant and not setup_wizard._setting_explicit("M365_TENANT_ID"):
            settings.m365_tenant_id = tenant
        if client and not setup_wizard._setting_explicit("M365_CLIENT_ID"):
            settings.m365_client_id = client
        if cert and not setup_wizard._setting_explicit("M365_CLIENT_CERT_PATH"):
            settings.m365_client_cert_path = cert
        email = _meta(db, META_GOOGLE_EMAIL)
        customer = _meta(db, META_GOOGLE_CUSTOMER)
        mode = _meta(db, META_GOOGLE_MODE)
        if mode and not setup_wizard._setting_explicit("GOOGLE_AUTH_MODE"):
            settings.google_auth_mode = mode
        if email and not setup_wizard._setting_explicit("GOOGLE_SERVICE_ACCOUNT_EMAIL"):
            settings.google_service_account_email = email
        if customer and not setup_wizard._setting_explicit("GOOGLE_CUSTOMER_ID"):
            settings.google_customer_id = customer
    except Exception:
        return
    finally:
        db.close()


def _reload_settings() -> None:
    get_settings.cache_clear()
    settings = get_settings()
    setup_wizard.apply_setup_overlay(settings)
    apply_connect_overlay(settings)


def _require_admin_or_setup(request: Request) -> None:
    if setup_wizard.wizard_active():
        if not setup_wizard._setup_session_ok(request):
            raise _plain("setup_locked", "Enter the setup code first.", 401)
        # Setup cookie alone is not enough for mutating connect calls: refuse
        # cross-site browser requests and mismatched Origin the same way sessions do.
        if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
            if not sso._fetch_site_ok(request):
                raise HTTPException(
                    403,
                    {"code": "cross_site", "message": "Request refused: it came from another site."},
                )
            origin = request.headers.get("origin")
            if origin is not None and origin.lower() != sso.public_origin():
                raise HTTPException(
                    403,
                    {"code": "csrf", "message": "Request refused (CSRF check). Reload the page."},
                )
        return
    auth = getattr(request.state, "console_auth", None)
    if auth is None or getattr(auth, "kind", None) != "session":
        raise HTTPException(401, {"code": "signin_required", "message": "Sign in with your administrator account."})
    if getattr(auth, "role", None) != "admin":
        raise HTTPException(403, {"code": "read_only", "message": "Your role is read-only."})


def _assert_safe_script(script: str) -> None:
    lowered = script.lower()
    if "usedevicecode" in lowered or "device authentication" in lowered or "openssl" in lowered:
        raise _plain("unsafe_script", "The connect script failed a safety check.", 500)
    if "cloud shell" not in lowered or "install-module microsoft.graph -scope currentuser" not in lowered:
        raise _plain("unsafe_script", "The connect script failed a safety check.", 500)
    if "connect-mggraph" in lowered and "azure cloud shell" not in lowered:
        raise _plain("unsafe_script", "The connect script failed a safety check.", 500)
    if "connect-mggraph" in lowered and (
        "tokencredentialtype" not in lowered
        or "interactivebrowser" not in lowered
        or "linux cannot be used" not in lowered
    ):
        raise _plain("unsafe_script", "The connect script failed a safety check.", 500)
    if "PRIVATE KEY" in script:
        raise _plain("unsafe_script", "The connect script failed a safety check.", 500)
    for banned in ("Mail.", "Directory.ReadWrite", "User.ReadWrite"):
        if banned in script:
            raise _plain("unsafe_script", "The connect script failed a safety check.", 500)
    if "New-MgServicePrincipalAppRoleAssignment" in script:
        for extra in ("Application.ReadWrite.All", "Directory.ReadWrite.All"):
            if extra in script.split("foreach")[-1]:
                raise _plain("unsafe_script", "The connect script failed a safety check.", 500)


@router.get("/api/connect/status")
def connect_status(request: Request):
    _require_admin_or_setup(request)
    return connect_status_payload()


@router.get("/api/connect/m365/exchange-grant-script")
def exchange_grant_script(request: Request):
    """Serve the grant script as text for the Connect UI Copy block. No secrets."""
    _require_admin_or_setup(request)
    path = ROOT / "scripts" / "grant-m365-exchange-read.ps1"
    if not path.is_file():
        raise _plain("missing_script", "The Exchange grant script is missing from this install.", 500)
    text = path.read_text(encoding="utf-8")
    if "PRIVATE KEY" in text or "BEGIN RSA" in text:
        raise _plain("unsafe_script", "The Exchange grant script failed a safety check.", 500)
    return {
        "ok": True,
        "path": "scripts/grant-m365-exchange-read.ps1",
        "script": text,
    }


@router.post("/api/connect/m365/prepare")
def prepare_m365(request: Request):
    _require_admin_or_setup(request)
    issues = persistence_issues()
    cert_block = next((i for i in issues if i["code"] == "ephemeral_certificate_storage"), None)
    if cert_block:
        raise _plain("ephemeral_storage", cert_block["message"], 503)
    ensure_m365_certificate()
    public_pem = public_certificate_pem()
    script = m365_script(public_pem)
    _assert_safe_script(script)
    return {
        "ok": True,
        "permissions": list(M365_PERMISSIONS),
        "certificate_public_pem": public_pem,
        "private_key_stays_on_server": True,
        "script": script,
        "consent": "A Global Administrator or Privileged Role Administrator must grant admin consent.",
        "prerequisite": "Install-Module Microsoft.Graph -Scope CurrentUser",
        "run_on": "Run the script on your own computer. Do not run it in Azure Cloud Shell.",
        "issues": issues,
    }


@router.post("/api/connect/m365/rotate")
def rotate_m365(body: M365RotateBody, request: Request):
    _require_admin_or_setup(request)
    if not body.confirm:
        raise _plain("confirm_required", "Replacing the Microsoft 365 certificate needs an explicit confirm. The current private key stays in place until you confirm.")
    cert_block = next((i for i in persistence_issues() if i["code"] == "ephemeral_certificate_storage"), None)
    if cert_block:
        raise _plain("ephemeral_storage", cert_block["message"], 503)
    generate_m365_certificate()
    public_pem = public_certificate_pem()
    script = m365_script(public_pem)
    _assert_safe_script(script)
    return {
        "ok": True,
        "rotated": True,
        "certificate_public_pem": public_pem,
        "script": script,
        "prerequisite": "Install-Module Microsoft.Graph -Scope CurrentUser",
    }


@router.post("/api/connect/m365/save")
def save_m365(body: M365SaveBody, request: Request):
    _require_admin_or_setup(request)
    issues = persistence_issues()
    cert_block = next((i for i in issues if i["code"] == "ephemeral_certificate_storage"), None)
    if cert_block:
        raise _plain("ephemeral_storage", cert_block["message"], 503)
    db_block = next((i for i in issues if i["code"] == "ephemeral_database"), None)
    if db_block:
        raise _plain("ephemeral_storage", db_block["message"], 503)
    pem, _ = cert_paths()
    if not pem.is_file():
        raise _plain(
            "cert_missing",
            "SignOps cannot prove its identity to Microsoft 365. The certificate file is missing on this host — "
            "often because temporary disk was cleared or a different server instance handled Prepare. "
            "On a host with persistent storage, click Prepare Microsoft 365 script again, re-run the script so the "
            "new public certificate is uploaded, then save the Tenant ID and Client ID. "
            "Or set M365_TENANT_ID, M365_CLIENT_ID and M365_CLIENT_CERT_PATH in the environment.",
        )
    tenant = body.tenant_id.strip()
    client = body.client_id.strip()
    if not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", tenant):
        raise _plain("bad_tenant", "Enter the Microsoft Entra tenant ID (a GUID from the Entra overview).")
    if not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", client):
        raise _plain("bad_client", "Enter the app registration's Application (client) ID (a GUID).")
    db = dbmod.SessionLocal()
    try:
        _set_meta(db, META_M365_TENANT, tenant)
        _set_meta(db, META_M365_CLIENT, client)
        _set_meta(db, META_M365_CERT, str(pem))
        db.commit()
    finally:
        db.close()
    _reload_settings()
    return {"ok": True, "next_step": "Validate the connection. A Global Administrator must grant admin consent for the two read-only permissions first."}


@router.post("/api/connect/m365/validate")
def validate_m365(request: Request):
    _require_admin_or_setup(request)
    provider = Microsoft365DirectoryProvider()
    status = provider.status()
    if not status["configured"]:
        missing = ", ".join(status.get("missing") or [])
        raise _plain(
            "m365_incomplete",
            "Microsoft 365 is not connected yet. "
            + (f"Still missing: {missing}. " if missing else "")
            + "Prepare the script, save the Tenant ID and Client ID, then validate. "
            "Do not return to Overview until validate succeeds.",
        )
    if status.get("warnings"):
        for warning in status["warnings"]:
            if "does not point to a readable file" in warning:
                raise _plain(
                    "cert_missing",
                    "The Microsoft certificate path is set but the file is not readable on this host. "
                    "Restore the certificate on persistent storage, or Prepare again on a durable host.",
                    503,
                )
    try:
        provider.fetch()
    except Exception:
        raise _plain(
            "consent_missing",
            "Microsoft 365 has not approved SignOps yet. Sign in as a Global Administrator or Privileged Role "
            "Administrator and accept User.Read.All and GroupMember.Read.All (application). Then click Validate again. "
            "Stay on this Connect page — Overview will show Connected only after validate succeeds.",
            403,
        )
    return {
        "ok": True,
        "message": "Microsoft 365 directory read succeeded.",
        "next_step": "Run Sync now on the Directory sync tab to import licensed users.",
    }


@router.get("/api/connect/google/command")
def google_connect_command(request: Request, project_id: str = "", runtime_principal: str = ""):
    _require_admin_or_setup(request)
    return {
        "ok": True,
        "command": google_command(project_id, runtime_principal),
        "dwd_scope": GOOGLE_DWD_SCOPE,
        "warning": "Token Creator plus domain-wide delegation can change Gmail settings for every user in the domain. Grant Token Creator only to the SignOps runtime identity.",
        "key_file": False,
    }


@router.post("/api/connect/google/save")
def save_google(body: GoogleSaveBody, request: Request):
    _require_admin_or_setup(request)
    db_block = next((i for i in persistence_issues() if i["code"] == "ephemeral_database"), None)
    if db_block:
        raise _plain("ephemeral_storage", db_block["message"], 503)
    email = body.service_account_email.strip()
    customer = body.customer_id.strip()
    if not SERVICE_ACCOUNT_EMAIL_RE.fullmatch(email):
        raise _plain(
            "bad_service_account",
            "Enter the Google service account email (ends with .iam.gserviceaccount.com).",
        )
    if customer == "my_customer" or not CUSTOMER_ID_RE.fullmatch(customer):
        raise _plain("bad_customer", "Enter the Customer ID from Google Admin → Account → Account settings.")
    db = dbmod.SessionLocal()
    try:
        _set_meta(db, META_GOOGLE_MODE, "keyless")
        _set_meta(db, META_GOOGLE_EMAIL, email)
        _set_meta(db, META_GOOGLE_CUSTOMER, customer)
        db.commit()
    finally:
        db.close()
    _reload_settings()
    return {"ok": True, "auth_mode": "keyless", "next_step": "Validate the Google Workspace connection."}


@router.post("/api/connect/google/validate")
def validate_google(request: Request):
    _require_admin_or_setup(request)
    settings = get_settings()
    if (settings.google_auth_mode or "") == "key_file":
        raise _plain("key_file_refused", "Easy setup does not use a Google key file. Use the Cloud Shell command.")
    provider = GoogleWorkspaceDirectoryProvider()
    status = provider.status()
    if not status.get("configured"):
        raise _plain(
            "google_incomplete",
            "Google Workspace is not connected yet. Run the Cloud Shell command, then save the service account email "
            "and Customer ID. Stay on this Connect page until validate succeeds.",
        )
    try:
        provider.fetch()
    except Exception:
        raise _plain(
            "google_read_failed",
            "SignOps cannot read Google Workspace yet. Check the SignOps Directory Read role and the Customer ID, "
            "then validate again without leaving this page.",
            403,
        )
    return {
        "ok": True,
        "message": "Google Workspace directory read succeeded.",
        "next_step": "Run Sync now on the Directory sync tab to import licensed users.",
    }
