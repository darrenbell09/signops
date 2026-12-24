#!/usr/bin/env python3
"""SignOps first-run setup wizard (stdlib only; Python 3.11+).

Generates a fail-closed `.env` with a strong admin token, deployment URLs/hosts,
and a database choice — without requiring any third-party packages.

  python scripts/setup.py                 # interactive
  python scripts/setup.py --defaults      # local eval + SQLite, non-interactive
  python scripts/setup.py --print-env     # also print a copy-paste env block
  ./scripts/setup.sh                      # Linux/macOS wrapper (Python → Docker → native)
  .\\scripts\\setup.ps1                   # Windows PowerShell wrapper (same order)

See docs/setup.md. Optional integrations stay commented; enable later from
.env.example.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import re
import secrets
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TextIO
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_PATH = ROOT / ".env"
DEFAULT_SQLITE_URL = "sqlite:///./data/signops.db"
LOCAL_PUBLIC_BASE_URL = "http://127.0.0.1:8742"
LOCAL_ALLOWED_HOSTS = "127.0.0.1,localhost"
LOCAL_UVICORN_PORT = 8742
MIN_TOKEN_LENGTH = 24  # matches app/auth.py
COMPOSE_NAMES = (
    "compose.yaml",
    "compose.yml",
    "docker-compose.yaml",
    "docker-compose.yml",
)

# Hostnames that are fine for local evaluation but never for production.
_LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_HOSTNAME_RE = re.compile(
    r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
    r"[a-zA-Z]{2,}$|^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$"
)


class SetupError(ValueError):
    """User-facing configuration error (safe to print; never includes secrets)."""


@dataclass(frozen=True)
class SetupConfig:
    admin_token: str
    mode: str  # "local" | "production"
    public_base_url: str
    allowed_hosts: str
    database_url: str
    token_was_kept: bool = False


def generate_admin_token() -> str:
    """Cryptographically strong token; always long enough for the fail-closed gate."""
    return secrets.token_hex(32)


def validate_admin_token(token: str) -> str:
    value = (token or "").strip()
    if not value:
        raise SetupError(
            "SIGNOPS_ADMIN_TOKEN cannot be empty; SignOps has no unauthenticated mode."
        )
    if len(value) < MIN_TOKEN_LENGTH:
        raise SetupError(
            f"SIGNOPS_ADMIN_TOKEN must be at least {MIN_TOKEN_LENGTH} characters."
        )
    return value


def validate_production_url(url: str) -> tuple[str, str]:
    """Return (PUBLIC_BASE_URL, ALLOWED_HOSTS) for a production HTTPS origin.

    Rejects non-https schemes, wildcards, paths/queries, and local-only hosts.
    """
    raw = (url or "").strip().rstrip("/")
    if not raw:
        raise SetupError("Production PUBLIC_BASE_URL is required (https://hostname).")
    if "*" in raw:
        raise SetupError("PUBLIC_BASE_URL must not contain '*'.")
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise SetupError("Production PUBLIC_BASE_URL must use https://.")
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        raise SetupError("PUBLIC_BASE_URL must be an origin only (no path, query, or fragment).")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise SetupError("Production PUBLIC_BASE_URL must include a hostname.")
    if host in _LOCAL_HOSTNAMES:
        raise SetupError(
            "Production PUBLIC_BASE_URL needs a real hostname, not localhost/127.0.0.1."
        )
    if "*" in host or not _HOSTNAME_RE.match(host):
        raise SetupError(f"Invalid production hostname: {host!r}.")
    # Origin without userinfo/port noise; keep explicit non-default port if given.
    if parsed.port and parsed.port != 443:
        origin = f"https://{host}:{parsed.port}"
        allowed = f"{host}:{parsed.port}"
    else:
        origin = f"https://{host}"
        allowed = host
    return origin, allowed


def validate_local_hosts(allowed_hosts: str) -> str:
    value = (allowed_hosts or "").strip()
    if not value:
        raise SetupError("ALLOWED_HOSTS cannot be empty.")
    if "*" in value:
        raise SetupError("ALLOWED_HOSTS must never be '*'; list exact hostnames.")
    return value


def validate_database_url(url: str, *, kind: str | None = None) -> str:
    """Validate DATABASE_URL for sqlite or postgres. kind forces the expected scheme."""
    value = (url or "").strip()
    if not value:
        raise SetupError("DATABASE_URL is required.")
    lower = value.lower()
    if kind == "sqlite":
        if not lower.startswith("sqlite:"):
            raise SetupError("SQLite DATABASE_URL must start with sqlite:.")
        return value
    if kind == "postgres":
        if not (lower.startswith("postgresql://") or lower.startswith("postgres://")):
            raise SetupError(
                "PostgreSQL DATABASE_URL must start with postgresql:// or postgres://."
            )
        return value
    if lower.startswith("sqlite:"):
        return value
    if lower.startswith("postgresql://") or lower.startswith("postgres://"):
        return value
    raise SetupError(
        "DATABASE_URL must be sqlite:///…, postgresql://…, or postgres://…."
    )


def read_env_value(env_text: str, key: str) -> str | None:
    """Return the last assignment for key in a .env body, or None."""
    found: str | None = None
    for line in env_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[7:].strip()
        if "=" not in stripped:
            continue
        name, _, raw = stripped.partition("=")
        if name.strip() != key:
            continue
        value = raw.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        found = value
    return found


def existing_admin_token(env_path: Path) -> str | None:
    if not env_path.is_file():
        return None
    try:
        text = env_path.read_text(encoding="utf-8")
    except OSError:
        return None
    token = read_env_value(text, "SIGNOPS_ADMIN_TOKEN")
    if token is None:
        return None
    try:
        return validate_admin_token(token)
    except SetupError:
        return None


def render_env_file(config: SetupConfig) -> str:
    """Render a day-one .env with optional integrations left commented out."""
    lines = [
        "# SignOps environment generated by scripts/setup.py",
        "# Full reference: .env.example  |  Guided setup: docs/setup.md",
        "# Restart SignOps after changing any of these values.",
        "",
        "APP_NAME=SignOps",
        f"DATABASE_URL={config.database_url}",
        "ASSET_PROVIDER=local",
        "DIRECTORY_PROVIDER=csv",
        "DEPLOY_PROVIDER=export",
        f"PUBLIC_BASE_URL={config.public_base_url}",
        f"ALLOWED_HOSTS={config.allowed_hosts}",
        "",
        "# Required: management APIs fail closed without this (or IT sign-in).",
        "# This is a SignOps admin token — not a Microsoft or Google app secret.",
        f"SIGNOPS_ADMIN_TOKEN={config.admin_token}",
        "",
        "# --- Optional integrations (enable later; see .env.example and docs/setup.md) ---",
        "# Entra ID SSO (IT sign-in): SSO_PROVIDERS=entra + SSO_ENTRA_*",
        "# Google SSO (IT sign-in): SSO_PROVIDERS=google + SSO_GOOGLE_*",
        "# Outlook add-in: OUTLOOK_ADDIN_ENABLED / OUTLOOK_ADDIN_CLIENT_ID / OUTLOOK_ADDIN_TENANT_ID",
        "# Gmail signature push: GMAIL_PUSH_* (and Google directory credentials)",
        "# Directory sync: M365_* and/or GOOGLE_* (docs/self-hosted-setup.md)",
        "",
    ]
    return "\n".join(lines)


def chmod_private(path: Path) -> None:
    """Best-effort owner-only permissions on POSIX; no-op where unsupported."""
    if os.name == "nt":
        return
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # 0o600
    except OSError:
        pass


def backup_env_file(env_path: Path) -> Path:
    stamp = _dt.datetime.now(tz=_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = env_path.with_name(f"{env_path.name}.{stamp}.bak")
    backup.write_bytes(env_path.read_bytes())
    chmod_private(backup)
    return backup


def write_env_file(env_path: Path, content: str, *, backup: bool = True) -> Path | None:
    """Write `.env` with private mode. Returns backup path if one was created."""
    backup_path: Path | None = None
    if env_path.exists() and backup:
        backup_path = backup_env_file(env_path)
    env_path.parent.mkdir(parents=True, exist_ok=True)
    # Create with owner-only mode when the OS honors the mode bits (POSIX).
    fd = os.open(
        env_path,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        stat.S_IRUSR | stat.S_IWUSR,
    )
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content if content.endswith("\n") else content + "\n")
    chmod_private(env_path)
    return backup_path


def find_compose_file(root: Path = ROOT) -> Path | None:
    for name in COMPOSE_NAMES:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def format_env_block(config: SetupConfig) -> str:
    """Copy-paste block for managed hosts (Azure Container Apps, Render, Railway, …)."""
    return "\n".join(
        [
            f"SIGNOPS_ADMIN_TOKEN={config.admin_token}",
            f"PUBLIC_BASE_URL={config.public_base_url}",
            f"ALLOWED_HOSTS={config.allowed_hosts}",
            f"DATABASE_URL={config.database_url}",
        ]
    )


def format_next_steps(config: SetupConfig, *, root: Path = ROOT, env_path: Path | None = None) -> str:
    lines = [
        "Next steps:",
        "  1. Save SIGNOPS_ADMIN_TOKEN in your password manager.",
        "     It is a SignOps admin token, not a Microsoft or Google app secret.",
        "  2. Install dependencies (once):",
        "       python3 -m venv .venv",
        "       source .venv/bin/activate   # Windows: .venv\\Scripts\\Activate.ps1",
        "       pip install -r requirements.txt",
        "  3. Start SignOps:",
    ]
    if config.mode == "local":
        lines.append(
            f"       uvicorn app.main:app --host 127.0.0.1 --port {LOCAL_UVICORN_PORT}"
        )
        lines.append(f"     Then open {config.public_base_url}")
    else:
        lines.append(
            "       uvicorn app.main:app --host 127.0.0.1 --port 8742"
            " --proxy-headers --forwarded-allow-ips=<proxy IP>"
        )
        lines.append(
            f"     Put a TLS reverse proxy in front; PUBLIC_BASE_URL is {config.public_base_url}"
        )
    compose = find_compose_file(root)
    if compose is not None:
        lines.append(f"     Or with Docker Compose ({compose.name}):")
        lines.append("       docker compose up -d")
    if env_path is not None:
        lines.append(f"  Config written to: {env_path}")
    lines.append("  More detail: docs/setup.md")
    return "\n".join(lines)


def build_config(
    *,
    mode: str,
    public_base_url: str | None,
    database: str,
    database_url: str | None,
    admin_token: str | None,
    keep_token: str | None = None,
) -> SetupConfig:
    mode_norm = (mode or "").strip().lower()
    if mode_norm in ("local", "eval", "evaluation"):
        mode_norm = "local"
        url = LOCAL_PUBLIC_BASE_URL
        hosts = validate_local_hosts(LOCAL_ALLOWED_HOSTS)
    elif mode_norm in ("production", "prod"):
        mode_norm = "production"
        if not public_base_url:
            raise SetupError("Production mode requires --public-base-url (https://…).")
        url, hosts = validate_production_url(public_base_url)
    else:
        raise SetupError("Mode must be 'local' or 'production'.")

    db_kind = (database or "sqlite").strip().lower()
    if db_kind in ("sqlite", "sql"):
        db_url = validate_database_url(database_url or DEFAULT_SQLITE_URL, kind="sqlite")
    elif db_kind in ("postgres", "postgresql", "pg"):
        if not database_url:
            raise SetupError("PostgreSQL requires --database-url (postgresql://… or postgres://…).")
        db_url = validate_database_url(database_url, kind="postgres")
    else:
        raise SetupError("Database must be 'sqlite' or 'postgres'.")

    token_kept = False
    if admin_token:
        token = validate_admin_token(admin_token)
    elif keep_token:
        token = validate_admin_token(keep_token)
        token_kept = True
    else:
        token = generate_admin_token()

    return SetupConfig(
        admin_token=token,
        mode=mode_norm,
        public_base_url=url,
        allowed_hosts=hosts,
        database_url=db_url,
        token_was_kept=token_kept,
    )


def _prompt(prompt: str, *, input_fn: Callable[[str], str], default: str | None = None) -> str:
    suffix = f" [{default}]" if default is not None else ""
    raw = input_fn(f"{prompt}{suffix}: ").strip()
    if not raw and default is not None:
        return default
    return raw


def run_interactive(
    *,
    env_path: Path,
    input_fn: Callable[[str], str],
    stdout: TextIO,
) -> SetupConfig:
    stdout.write("SignOps setup wizard\n")
    stdout.write("Fail-closed admin auth: a strong SIGNOPS_ADMIN_TOKEN is always set.\n\n")

    keep: str | None = None
    if env_path.is_file():
        existing = existing_admin_token(env_path)
        stdout.write(f"Existing {env_path.name} found.\n")
        if existing:
            choice = _prompt(
                "Admin token: [k]eep existing, [n]ew token, [a]bort",
                input_fn=input_fn,
                default="k",
            ).lower()
            if choice.startswith("a"):
                raise SetupError("Aborted; existing .env left unchanged.")
            if choice.startswith("k"):
                keep = existing
        else:
            choice = _prompt(
                "Overwrite existing .env? [y]es / [a]bort",
                input_fn=input_fn,
                default="a",
            ).lower()
            if not choice.startswith("y"):
                raise SetupError("Aborted; existing .env left unchanged.")

    mode_raw = _prompt(
        "Deployment mode: [1] Local evaluation  [2] Production",
        input_fn=input_fn,
        default="1",
    )
    if mode_raw.strip() in ("2", "production", "prod", "p"):
        mode = "production"
        public_url = _prompt(
            "HTTPS origin (e.g. https://signatures.example.com)",
            input_fn=input_fn,
        )
    else:
        mode = "local"
        public_url = None

    db_raw = _prompt(
        "Database: [1] SQLite (default)  [2] PostgreSQL",
        input_fn=input_fn,
        default="1",
    )
    if db_raw.strip() in ("2", "postgres", "postgresql", "pg", "p"):
        database = "postgres"
        database_url = _prompt(
            "DATABASE_URL (postgresql://… or postgres://…)",
            input_fn=input_fn,
        )
    else:
        database = "sqlite"
        database_url = DEFAULT_SQLITE_URL

    return build_config(
        mode=mode,
        public_base_url=public_url,
        database=database,
        database_url=database_url,
        admin_token=None,
        keep_token=keep,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Configure SignOps for first run (generates a private .env).",
    )
    parser.add_argument(
        "--defaults",
        action="store_true",
        help="Non-interactive: local evaluation + SQLite + new admin token.",
    )
    parser.add_argument(
        "--mode",
        choices=("local", "production"),
        help="Deployment mode (default: local with --defaults, else prompted).",
    )
    parser.add_argument(
        "--public-base-url",
        help="Required for --mode production (https://hostname, no path).",
    )
    parser.add_argument(
        "--database",
        choices=("sqlite", "postgres"),
        help="Database backend (default: sqlite).",
    )
    parser.add_argument(
        "--database-url",
        help="DATABASE_URL (required for postgres; default SQLite path otherwise).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing .env (writes a timestamped .bak first).",
    )
    parser.add_argument(
        "--keep-token",
        action="store_true",
        help="Keep SIGNOPS_ADMIN_TOKEN from an existing .env when overwriting.",
    )
    parser.add_argument(
        "--print-env",
        action="store_true",
        help="Print a copy-paste env block for managed hosts.",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="Do not write .env (use with --print-env for managed hosts).",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Path to write (default: .env in the repository root).",
    )
    return parser


def run(
    argv: list[str] | None = None,
    *,
    input_fn: Callable[[str], str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    root: Path | None = None,
) -> int:
    """Entry point used by __main__ and tests. Returns a process exit code."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    ask = input_fn or input
    repo = root or ROOT
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    env_path = Path(args.env_file) if args.env_file else (repo / ".env")

    try:
        if args.defaults or args.mode or args.database or args.public_base_url:
            mode = args.mode or "local"
            database = args.database or "sqlite"
            keep = None
            if args.keep_token:
                keep = existing_admin_token(env_path)
                if keep is None:
                    raise SetupError(
                        "--keep-token requires an existing .env with a valid SIGNOPS_ADMIN_TOKEN."
                    )
            if env_path.exists() and not args.force and not args.no_write:
                raise SetupError(
                    f"{env_path} already exists; pass --force to overwrite "
                    "(a timestamped .bak is written first), or --no-write."
                )
            config = build_config(
                mode=mode,
                public_base_url=args.public_base_url,
                database=database,
                database_url=args.database_url,
                admin_token=None,
                keep_token=keep,
            )
        else:
            config = run_interactive(env_path=env_path, input_fn=ask, stdout=out)
            if env_path.exists() and not args.force:
                # Interactive already confirmed; still back up on write.
                pass
    except SetupError as exc:
        err.write(f"error: {exc}\n")
        return 2
    except EOFError:
        err.write("error: input closed; re-run with --defaults or flags for non-interactive use.\n")
        return 2

    content = render_env_file(config)
    backup_path: Path | None = None
    if not args.no_write:
        try:
            backup_path = write_env_file(env_path, content, backup=env_path.exists())
        except OSError as exc:
            err.write(f"error: could not write {env_path}: {exc}\n")
            return 1

    out.write("\n")
    if config.token_was_kept:
        out.write("Kept existing SIGNOPS_ADMIN_TOKEN from .env.\n")
    else:
        out.write("Generated SIGNOPS_ADMIN_TOKEN (save this in a password manager):\n")
        out.write(f"  {config.admin_token}\n")
        out.write(
            "This is a SignOps admin token — not a Microsoft or Google app secret.\n"
        )
    out.write(f"Mode: {config.mode}\n")
    out.write(f"PUBLIC_BASE_URL={config.public_base_url}\n")
    out.write(f"ALLOWED_HOSTS={config.allowed_hosts}\n")
    out.write(f"DATABASE_URL={_redact_db_url(config.database_url)}\n")
    if backup_path is not None:
        out.write(f"Previous .env backed up to: {backup_path.name}\n")
    out.write("\n")
    if args.print_env:
        out.write("Copy-paste environment for managed hosts:\n")
        out.write(format_env_block(config))
        out.write("\n\n")
    out.write(
        format_next_steps(
            config,
            root=repo,
            env_path=None if args.no_write else env_path,
        )
    )
    out.write("\n")
    return 0


def _redact_db_url(url: str) -> str:
    """Hide password in postgres URLs when echoing status (never needed for sqlite)."""
    if "://" not in url or url.lower().startswith("sqlite:"):
        return url
    parsed = urlparse(url)
    if not parsed.password:
        return url
    # Rebuild without leaking the password into logs/stdout summaries.
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    user = parsed.username or ""
    auth = f"{user}:***@" if user else "***@"
    return f"{parsed.scheme}://{auth}{host}{parsed.path}"


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
