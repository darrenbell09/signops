import os
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent
# The install key on the Vercel test host already lives here. The app directory
# itself is read-only, so the default SQLite file and uploaded assets cannot.
EPHEMERAL_DATA_DIR = Path("/tmp/signops-data")


def _directory_writable(path: Path) -> bool:
    """True when SignOps can create the directory and a file inside it."""
    probe = path / f".signops-write-{os.getpid()}"
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        try:
            probe.unlink()
        except OSError:
            pass
        return False


def choose_data_dir(preferred: Path | None = None) -> Path:
    """Use the app data directory when it is writable, otherwise /tmp.

    Vercel sets VERCEL and mounts the deployment read-only except /tmp, so the
    default SQLite file and sample images go under ``/tmp/signops-data``. A local
    checkout stays on ``data/`` because that directory is writable.
    """
    if preferred is None and os.environ.get("VERCEL"):
        fallback = EPHEMERAL_DATA_DIR
        fallback.mkdir(parents=True, exist_ok=True)
        (fallback / "assets").mkdir(parents=True, exist_ok=True)
        return fallback
    preferred = ROOT / "data" if preferred is None else preferred
    if _directory_writable(preferred):
        return preferred
    fallback = EPHEMERAL_DATA_DIR
    fallback.mkdir(parents=True, exist_ok=True)
    (fallback / "assets").mkdir(parents=True, exist_ok=True)
    return fallback


DATA_DIR = choose_data_dir()
ASSETS_DIR = DATA_DIR / "assets"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "SignOps"
    database_url: str = f"sqlite:///{DATA_DIR / 'signops.db'}"
    asset_provider: str = "local"
    directory_provider: str = "csv"
    deploy_provider: str = "export"
    public_base_url: str = "http://127.0.0.1:8742"
    # Extra Host header values to accept (comma-separated), e.g. a reverse-proxy hostname.
    allowed_hosts: str = ""
    # Reverse-proxy addresses or CIDRs whose X-Forwarded-For and X-Forwarded-Proto are trusted.
    # Empty (the default) ignores those headers. The VM installer sets the Docker bridge gateway.
    signops_trusted_proxies: str = ""
    # How many trusted proxies append to X-Forwarded-For. Easy AWS uses 2 because
    # CloudFront and then the load balancer each append an address. Other hosts use 1.
    signops_trusted_proxy_hops: int = 1
    # Interactive API docs (/docs, /redoc, /openapi.json). Off by default; when enabled they
    # still require an IT sign-in session (same gate as other API routes).
    enable_api_docs: bool = False

    # Directory sync safety limits.
    # A run may deactivate at most max(5, this % of currently active synced people)
    # unless the admin passes an explicit ?allow_deactivations=N override.
    directory_sync_max_deactivate_pct: float = 10.0
    # Exchange delegate step (B): cap delegate removals per sync (same formula as deactivation).
    directory_sync_max_delegate_remove_pct: float = 10.0
    directory_sync_timeout_seconds: int = 900  # overall deadline for one provider fetch

    # Cross-process lock (app/leases.py) for directory sync, rules apply and Gmail push: a
    # holder renews every TTL/3; a crashed worker's lock frees itself after at most one TTL.
    # Clamped to 30..3600 seconds.
    lock_lease_ttl_seconds: int = 120

    # Scheduled directory sync (in-app scheduler). Off by default. To enable it, set BOTH a
    # cadence and the providers to sync, e.g. DIRECTORY_SYNC_SCHEDULE_MINUTES=360 and
    # DIRECTORY_SYNC_SCHEDULE_PROVIDERS=google. It also needs valid IT sign-in (SSO_PROVIDERS).
    # Cadence is clamped to 15..10080 minutes. Scheduled runs never override the
    # mass-deactivation guard and never apply rule drift (it waits for IT review).
    # Signed-in admins keep Sync now in the console; there is no shared admin token for cron.
    directory_sync_schedule_minutes: int = 0
    directory_sync_schedule_providers: str = ""

    # Microsoft 365 / Entra ID directory sync (app-only, customer's own app registration).
    # Certificate is preferred; client secret is supported as a fallback.
    m365_tenant_id: str | None = None
    m365_client_id: str | None = None
    m365_client_cert_path: str | None = None  # PEM with private key + certificate
    m365_client_cert_password: SecretStr | None = None
    m365_client_secret: SecretStr | None = None
    # Opt-in Exchange Online read of Send As / Send on Behalf during M365 directory sync (part B).
    # Off by default. Requires certificate auth, M365_EXCHANGE_ORGANIZATION (primary *.onmicrosoft.com),
    # pwsh + ExchangeOnlineManagement on the host, and Entra Exchange.ManageAsApp with narrow EXO RBAC.
    m365_exchange_delegate_sync: bool = False
    m365_exchange_organization: str = ""

    # Google credentials (slice 2g), chosen explicitly:
    #   GOOGLE_AUTH_MODE=keyless  (recommended) no key file. The SignOps runtime identity
    #     (attached service account on Google Cloud, or Workload Identity Federation via
    #     GOOGLE_APPLICATION_CREDENTIALS) holds Token Creator on GOOGLE_SERVICE_ACCOUNT_EMAIL
    #     and uses the IAM Credentials API (generateAccessToken / signJwt).
    #   GOOGLE_AUTH_MODE=key_file (fallback) JSON key files below.
    # Unset keeps older installs working: key_file when a key file is set, else not configured.
    google_auth_mode: str = ""
    google_service_account_email: str = ""  # e.g. signops-sync@PROJECT.iam.gserviceaccount.com
    # Keyless outside Google Cloud: path to a Workload Identity Federation credential
    # configuration (type external_account; contains no private key). Validated before use.
    # Unset = the Google Cloud metadata server (attached service account).
    google_application_credentials: str | None = None
    # Executable-sourced WIF configurations are refused unless this is true (google-auth also
    # needs GOOGLE_EXTERNAL_ACCOUNT_ALLOW_EXECUTABLES=1 in the environment).
    google_wif_allow_executable: bool = False
    # Directories a file-sourced WIF subject token may be read from (comma-separated). SignOps'
    # own key files, .env and the WIF configuration itself are always refused.
    google_wif_token_dirs: str = "/var/run/secrets,/run/secrets"

    # Google Workspace directory sync (customer-owned service account).
    google_service_account_key_file: str | None = None  # key_file mode: path to JSON key; never the key itself
    # Your Workspace customer ID (C0xxxxxxx; Admin console > Account > Account settings >
    # Customer ID). Required when the service account calls as itself: Google's
    # "my_customer" alias only resolves for a user, i.e. with GOOGLE_ADMIN_SUBJECT set.
    google_customer_id: str = ""
    # Optional: impersonate an admin via domain-wide delegation instead of assigning
    # the read-only custom role to the service account itself (recommended).
    google_admin_subject: str | None = None

    # Gmail signature push (slice 2b): customer-owned service account with domain-wide
    # delegation for exactly https://www.googleapis.com/auth/gmail.settings.basic.
    # key_file mode: a separate service account just for push is recommended. If unset, the
    # directory key (GOOGLE_SERVICE_ACCOUNT_KEY_FILE) is used and its client ID needs the DWD
    # entry. Keyless mode uses GOOGLE_SERVICE_ACCOUNT_EMAIL for both (one account, see
    # docs/google-keyless-design.md decision 2) and ignores this setting.
    gmail_push_service_account_key_file: str | None = None
    gmail_push_concurrency: int = 4  # parallel mailboxes, clamped to 1..10
    # Stop a run once failures reach max(3, this % of planned updates).
    gmail_push_max_failure_pct: float = 10.0
    gmail_push_timeout_seconds: int = 1800  # overall deadline for one preview or push
    gmail_push_preview_ttl_minutes: int = 30  # a preview must be confirmed within this
    gmail_signature_max_chars: int = 10000  # Gmail's limit; lower it to be stricter
    # Reject (not just flag) signatures containing plain http:// links.
    gmail_block_http_links: bool = True

    # IT sign-in (OIDC). Required for the console (Phase 6). Set SSO_PROVIDERS to one IdP
    # ("entra" or "google"). Dual values remain a tested edge case only. See docs/phase2-it-signin.md
    # and docs/PROJECT_PLAN.md Phase 6. Sign-in uses its own app registration, never the
    # directory-sync one, and requests only "openid email profile" (Entra: openid profile).
    sso_providers: str = ""
    sso_entra_tenant_id: str = ""  # GUID; the only tenant whose users may sign in
    sso_entra_client_id: str = ""
    sso_entra_client_cert_path: str | None = None  # recommended: PEM with key + certificate
    sso_entra_client_cert_password: SecretStr | None = None
    sso_entra_client_secret: SecretStr | None = None  # fallback when no certificate
    sso_entra_admin_role: str = "SignOps.Admin"  # Entra app role value that grants admin
    sso_entra_viewer_role: str = "SignOps.Viewer"  # app role value that grants read-only
    sso_google_client_id: str = ""
    sso_google_client_secret: SecretStr | None = None
    sso_google_hosted_domains: str = ""  # comma-separated Workspace domains (hd claim)
    sso_admin_emails: str = ""  # bootstrap admins, comma-separated; always admin
    sso_session_idle_minutes: int = 30  # clamped to 5..480
    sso_session_max_hours: int = 8  # clamped to 1..24
    # Per-install random secret for keyed pseudonymisation (app/install_key.py). Generated on
    # first use; the default is data/install.key. Set this only to move it; it must be an
    # absolute path (startup fails on a relative one).
    signops_install_key_file: str = ""

    # Outlook add-in (slice 2d, event-based signature insertion). Off by default. See
    # docs/phase2d-outlook-addin.md. Uses its own app registration (public client, no secret, no
    # Graph permission); active only when enabled, both IDs are GUIDs and PUBLIC_BASE_URL is an
    # https origin. The tenant is explicit: it never falls back to the sign-in or sync tenant.
    outlook_addin_enabled: bool = False
    outlook_addin_client_id: str = ""
    outlook_addin_tenant_id: str = ""
    outlook_addin_cache_seconds: int = 300  # per-signature server cache, clamped 0..3600
    # Comma-separated shared (or delegated) mailbox emails. Any authenticated licensed user in
    # the same org may request those signatures via from_email. Prefer People › Delegates
    # (shared_mailbox_delegates, with optional is_shared_mailbox badge) for per-delegate control.
    # See docs/phase2d-outlook-addin.md.
    outlook_addin_allow_shared_mailboxes: str = ""

    # Server-side legal notice (slice 3a): generates PowerShell scripts IT runs in Exchange Online.
    # Off by default; the /api/server-rule endpoints return 404 while it's off. SignOps never
    # connects to Exchange and asks for no new permission. See docs/phase3-server-side.md.
    server_rule_enabled: bool = False


@lru_cache
def get_settings() -> Settings:
    # Import must not require a writable app directory. choose_data_dir already
    # picked a writable location; creating it again is a no-op when it exists.
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    return Settings()
