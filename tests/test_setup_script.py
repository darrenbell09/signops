"""Unit tests for scripts/setup.py and shell wrappers. Never reads docs/ or README.md."""

from __future__ import annotations

import importlib.util
import io
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "setup.py"
SETUP_SH = ROOT / "scripts" / "setup.sh"
SETUP_PS1 = ROOT / "scripts" / "setup.ps1"
BASH = shutil.which("bash")
PWSH = shutil.which("pwsh")
PWSH_SKIP = "pwsh (PowerShell 7) is not installed"

_spec = importlib.util.spec_from_file_location("signops_setup", SCRIPT)
setup = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules["signops_setup"] = setup
_spec.loader.exec_module(setup)


@pytest.fixture()
def env_path(tmp_path: Path) -> Path:
    return tmp_path / ".env"


def test_generate_admin_token_is_strong_and_unique():
    a = setup.generate_admin_token()
    b = setup.generate_admin_token()
    assert a != b
    assert len(a) >= setup.MIN_TOKEN_LENGTH
    assert re.fullmatch(r"[0-9a-f]{64}", a)
    assert setup.validate_admin_token(a) == a


def test_empty_or_short_token_rejected():
    with pytest.raises(setup.SetupError, match="cannot be empty"):
        setup.validate_admin_token("")
    with pytest.raises(setup.SetupError, match="at least"):
        setup.validate_admin_token("x" * (setup.MIN_TOKEN_LENGTH - 1))


def test_local_config_defaults():
    cfg = setup.build_config(
        mode="local",
        public_base_url=None,
        database="sqlite",
        database_url=None,
        admin_token=None,
    )
    assert cfg.mode == "local"
    assert cfg.public_base_url == "http://127.0.0.1:8742"
    assert cfg.allowed_hosts == "127.0.0.1,localhost"
    assert "*" not in cfg.allowed_hosts
    assert cfg.database_url == setup.DEFAULT_SQLITE_URL
    assert len(cfg.admin_token) == 64


def test_production_url_validation_accepts_https_hostname():
    url, hosts = setup.validate_production_url("https://signatures.example.com/")
    assert url == "https://signatures.example.com"
    assert hosts == "signatures.example.com"
    assert "*" not in hosts


def test_production_url_rejects_non_https_and_wildcards_and_local():
    for bad in (
        "http://signatures.example.com",
        "https://*",
        "https://*.example.com",
        "https://signatures.example.com/path",
        "https://signatures.example.com?x=1",
        "https://127.0.0.1",
        "https://localhost",
        "",
        "not-a-url",
    ):
        with pytest.raises(setup.SetupError):
            setup.validate_production_url(bad)


def test_allowed_hosts_never_star():
    with pytest.raises(setup.SetupError, match=r"\*"):
        setup.validate_local_hosts("*")
    with pytest.raises(setup.SetupError, match=r"\*"):
        setup.validate_local_hosts("app.example.com,*")


def test_sqlite_and_postgres_database_urls():
    assert setup.validate_database_url("sqlite:///./data/signops.db", kind="sqlite")
    assert setup.validate_database_url(
        "postgresql://signops:secret@db.example:5432/signops", kind="postgres"
    )
    assert setup.validate_database_url(
        "postgres://signops@db.example/signops", kind="postgres"
    )
    with pytest.raises(setup.SetupError, match="postgresql"):
        setup.validate_database_url("mysql://x", kind="postgres")
    with pytest.raises(setup.SetupError, match="sqlite"):
        setup.validate_database_url("postgresql://x", kind="sqlite")


def test_build_config_postgres_requires_url():
    with pytest.raises(setup.SetupError, match="--database-url|PostgreSQL"):
        setup.build_config(
            mode="local",
            public_base_url=None,
            database="postgres",
            database_url=None,
            admin_token=None,
        )


def test_render_env_keeps_optional_integrations_commented():
    cfg = setup.build_config(
        mode="local",
        public_base_url=None,
        database="sqlite",
        database_url=None,
        admin_token="a" * 32,
    )
    text = setup.render_env_file(cfg)
    assert "SIGNOPS_ADMIN_TOKEN=" + ("a" * 32) in text
    assert "PUBLIC_BASE_URL=http://127.0.0.1:8742" in text
    assert "ALLOWED_HOSTS=127.0.0.1,localhost" in text
    assert "DATABASE_URL=sqlite:///./data/signops.db" in text
    # Day-one clutter stays commented; pointers for later enablement.
    for needle in (
        "# Entra ID SSO",
        "# Google SSO",
        "# Outlook add-in",
        "# Gmail signature push",
        ".env.example",
        "docs/setup.md",
    ):
        assert needle in text
    assert not re.search(r"(?m)^SSO_PROVIDERS=", text)
    assert not re.search(r"(?m)^OUTLOOK_ADDIN_ENABLED=", text)
    assert not re.search(r"(?m)^GMAIL_PUSH_", text)


def test_write_env_sets_private_mode_on_posix(env_path: Path):
    cfg = setup.build_config(
        mode="local",
        public_base_url=None,
        database="sqlite",
        database_url=None,
        admin_token="b" * 32,
    )
    setup.write_env_file(env_path, setup.render_env_file(cfg), backup=False)
    assert env_path.is_file()
    if os.name != "nt":
        mode = stat.S_IMODE(env_path.stat().st_mode)
        assert mode == 0o600


def test_existing_env_overwrite_protection(env_path: Path, tmp_path: Path):
    env_path.write_text("SIGNOPS_ADMIN_TOKEN=" + ("c" * 32) + "\n", encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    code = setup.run(
        ["--defaults"],
        stdout=out,
        stderr=err,
        root=tmp_path,
    )
    assert code == 2
    assert "already exists" in err.getvalue()
    assert "--force" in err.getvalue()
    # Original untouched
    assert ("c" * 32) in env_path.read_text(encoding="utf-8")
    # No secret leaked into the error channel beyond the path message
    assert "c" * 32 not in err.getvalue()


def test_force_overwrites_with_backup_and_keep_token(env_path: Path, tmp_path: Path):
    old_token = "d" * 40
    env_path.write_text(f"SIGNOPS_ADMIN_TOKEN={old_token}\nAPP_NAME=Old\n", encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    code = setup.run(
        ["--defaults", "--force", "--keep-token"],
        stdout=out,
        stderr=err,
        root=tmp_path,
    )
    assert code == 0, err.getvalue()
    text = env_path.read_text(encoding="utf-8")
    assert f"SIGNOPS_ADMIN_TOKEN={old_token}" in text
    assert "Kept existing SIGNOPS_ADMIN_TOKEN" in out.getvalue()
    backups = list(tmp_path.glob(".env.*.bak"))
    assert len(backups) == 1
    assert old_token in backups[0].read_text(encoding="utf-8")


def test_force_generates_new_token_by_default(env_path: Path, tmp_path: Path):
    old_token = "e" * 40
    env_path.write_text(f"SIGNOPS_ADMIN_TOKEN={old_token}\n", encoding="utf-8")
    out = io.StringIO()
    code = setup.run(["--defaults", "--force"], stdout=out, stderr=io.StringIO(), root=tmp_path)
    assert code == 0
    new_token = setup.read_env_value(env_path.read_text(encoding="utf-8"), "SIGNOPS_ADMIN_TOKEN")
    assert new_token and new_token != old_token
    assert new_token in out.getvalue()
    assert "password manager" in out.getvalue().lower() or "password manager" in out.getvalue()


def test_print_env_output(env_path: Path, tmp_path: Path):
    out = io.StringIO()
    code = setup.run(
        [
            "--defaults",
            "--print-env",
            "--no-write",
            "--mode",
            "production",
            "--public-base-url",
            "https://signatures.example.com",
            "--database",
            "postgres",
            "--database-url",
            "postgresql://signops:s3cret@db.example:5432/signops",
        ],
        stdout=out,
        stderr=io.StringIO(),
        root=tmp_path,
    )
    assert code == 0
    text = out.getvalue()
    assert "Copy-paste environment for managed hosts:" in text
    assert "PUBLIC_BASE_URL=https://signatures.example.com" in text
    assert "ALLOWED_HOSTS=signatures.example.com" in text
    assert "DATABASE_URL=postgresql://signops:s3cret@db.example:5432/signops" in text
    assert re.search(r"(?m)^SIGNOPS_ADMIN_TOKEN=[0-9a-f]{64}$", text)
    assert not env_path.exists()
    # Summary line redacts the DB password; the print-env block keeps it for paste.
    assert "postgresql://signops:***@db.example:5432/signops" in text


def test_production_mode_cli_requires_https(tmp_path: Path):
    err = io.StringIO()
    code = setup.run(
        ["--defaults", "--mode", "production", "--public-base-url", "http://bad.example.com"],
        stdout=io.StringIO(),
        stderr=err,
        root=tmp_path,
    )
    assert code == 2
    assert "https://" in err.getvalue().lower()


def test_interactive_local_sqlite(env_path: Path, tmp_path: Path):
    answers = iter(["1", "1"])  # local, sqlite
    out = io.StringIO()

    def fake_input(_prompt: str) -> str:
        return next(answers)

    code = setup.run([], input_fn=fake_input, stdout=out, stderr=io.StringIO(), root=tmp_path)
    assert code == 0
    text = env_path.read_text(encoding="utf-8")
    assert "PUBLIC_BASE_URL=http://127.0.0.1:8742" in text
    assert "ALLOWED_HOSTS=127.0.0.1,localhost" in text
    assert "DATABASE_URL=sqlite:///./data/signops.db" in text
    assert "uvicorn app.main:app" in out.getvalue()
    assert "127.0.0.1" in out.getvalue()


def test_interactive_production_postgres_and_abort_on_existing(env_path: Path, tmp_path: Path):
    env_path.write_text("SIGNOPS_ADMIN_TOKEN=" + ("f" * 32) + "\n", encoding="utf-8")
    answers = iter(["a"])  # abort
    err = io.StringIO()
    code = setup.run(
        [],
        input_fn=lambda _p: next(answers),
        stdout=io.StringIO(),
        stderr=err,
        root=tmp_path,
    )
    assert code == 2
    assert "Aborted" in err.getvalue()
    assert ("f" * 32) in env_path.read_text(encoding="utf-8")


def test_interactive_keep_token_then_production(env_path: Path, tmp_path: Path):
    old = "g" * 48
    env_path.write_text(f"SIGNOPS_ADMIN_TOKEN={old}\n", encoding="utf-8")
    answers = iter(
        [
            "k",  # keep token
            "2",  # production
            "https://mail-sign.example.org",
            "2",  # postgres
            "postgres://signops@db/signops",
        ]
    )
    out = io.StringIO()
    code = setup.run(
        [],
        input_fn=lambda _p: next(answers),
        stdout=out,
        stderr=io.StringIO(),
        root=tmp_path,
    )
    assert code == 0
    text = env_path.read_text(encoding="utf-8")
    assert f"SIGNOPS_ADMIN_TOKEN={old}" in text
    assert "PUBLIC_BASE_URL=https://mail-sign.example.org" in text
    assert "ALLOWED_HOSTS=mail-sign.example.org" in text
    assert "DATABASE_URL=postgres://signops@db/signops" in text
    assert "*" not in setup.read_env_value(text, "ALLOWED_HOSTS")


def test_next_steps_mention_compose_when_present(tmp_path: Path):
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    cfg = setup.build_config(
        mode="local",
        public_base_url=None,
        database="sqlite",
        database_url=None,
        admin_token="h" * 32,
    )
    steps = setup.format_next_steps(cfg, root=tmp_path)
    assert "docker compose up -d" in steps
    assert "uvicorn app.main:app" in steps


def test_setup_error_messages_never_echo_secrets():
    secret = "super-secret-token-value-xxxxxxxxxxxx"
    with pytest.raises(setup.SetupError) as exc:
        setup.validate_admin_token(secret[:10])
    assert secret not in str(exc.value)
    with pytest.raises(setup.SetupError) as exc2:
        setup.validate_production_url("http://evil.example/" + secret)
    assert secret not in str(exc2.value)


def test_script_is_stdlib_only():
    """Guard: setup.py must not import third-party packages."""
    source = SCRIPT.read_text(encoding="utf-8")
    forbidden = ("pydantic", "fastapi", "sqlalchemy", "httpx", "requests", "yaml", "dotenv")
    for name in forbidden:
        assert not re.search(rf"(?m)^\s*(import|from)\s+{name}\b", source)


def test_shell_wrappers_exist_and_are_documented_in_script_header():
    assert SETUP_SH.is_file()
    assert SETUP_PS1.is_file()
    assert SETUP_SH.stat().st_mode & stat.S_IXUSR
    sh = SETUP_SH.read_text(encoding="utf-8")
    ps = SETUP_PS1.read_text(encoding="utf-8")
    assert "setup.py" in sh and "openssl" in sh and "/dev/urandom" in sh
    assert "RandomNumberGenerator" in ps and "setup.py" in ps
    assert "SIGNOPS_SETUP_FORCE_NATIVE" in sh and "SIGNOPS_SETUP_FORCE_NATIVE" in ps


@pytest.mark.skipif(BASH is None, reason="bash not available")
def test_setup_sh_bash_n_syntax():
    r = subprocess.run([BASH, "-n", str(SETUP_SH)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(BASH is None, reason="bash not available")
def test_setup_sh_forwards_to_python(tmp_path: Path):
    """With Python present, the wrapper must invoke setup.py (use --no-write to avoid repo .env)."""
    r = subprocess.run(
        [str(SETUP_SH), "--defaults", "--print-env", "--no-write"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Copy-paste environment for managed hosts:" in r.stdout
    assert "PUBLIC_BASE_URL=http://127.0.0.1:8742" in r.stdout
    assert re.search(r"(?m)^SIGNOPS_ADMIN_TOKEN=[0-9a-f]{64}$", r.stdout)
    assert "native fallback" not in r.stderr.lower()


def _clone_setup_scripts(dest: Path) -> Path:
    scripts = dest / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(SETUP_SH, scripts / "setup.sh")
    shutil.copy2(SETUP_PS1, scripts / "setup.ps1")
    shutil.copy2(SCRIPT, scripts / "setup.py")
    sh = scripts / "setup.sh"
    sh.chmod(sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return scripts


@pytest.mark.skipif(BASH is None, reason="bash not available")
def test_setup_sh_native_fallback_writes_private_env(tmp_path: Path):
    scripts = _clone_setup_scripts(tmp_path)
    env_file = tmp_path / ".env"
    env = os.environ.copy()
    env["SIGNOPS_SETUP_FORCE_NATIVE"] = "1"
    r = subprocess.run(
        [str(scripts / "setup.sh"), "--defaults", "--print-env"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert env_file.is_file()
    text = env_file.read_text(encoding="utf-8")
    token = setup.read_env_value(text, "SIGNOPS_ADMIN_TOKEN")
    assert token and re.fullmatch(r"[0-9a-f]{64}", token)
    assert setup.read_env_value(text, "PUBLIC_BASE_URL") == "http://127.0.0.1:8742"
    assert setup.read_env_value(text, "ALLOWED_HOSTS") == "127.0.0.1,localhost"
    assert "*" not in text.split("ALLOWED_HOSTS", 1)[1].splitlines()[0]
    if os.name != "nt":
        assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert token in r.stdout
    assert "Copy-paste environment for managed hosts:" in r.stdout


@pytest.mark.skipif(BASH is None, reason="bash not available")
def test_setup_sh_native_refuses_existing_env_without_force(tmp_path: Path):
    scripts = _clone_setup_scripts(tmp_path)
    (tmp_path / ".env").write_text("SIGNOPS_ADMIN_TOKEN=" + ("n" * 32) + "\n", encoding="utf-8")
    env = os.environ.copy()
    env["SIGNOPS_SETUP_FORCE_NATIVE"] = "1"
    r = subprocess.run(
        [str(scripts / "setup.sh"), "--defaults"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert r.returncode == 2
    assert "already exists" in r.stderr
    assert ("n" * 32) not in r.stderr  # do not leak the existing token in errors


@pytest.mark.skipif(BASH is None, reason="bash not available")
def test_setup_sh_native_rejects_production_flags(tmp_path: Path):
    scripts = _clone_setup_scripts(tmp_path)
    env = os.environ.copy()
    env["SIGNOPS_SETUP_FORCE_NATIVE"] = "1"
    r = subprocess.run(
        [str(scripts / "setup.sh"), "--defaults", "--mode", "production",
         "--public-base-url", "https://signatures.example.com"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert r.returncode == 2
    assert "native fallback" in r.stderr.lower() or "cannot handle" in r.stderr


@pytest.mark.skipif(PWSH is None, reason=PWSH_SKIP)
def test_setup_ps1_parses_in_pwsh():
    # Parser-only check: dot-sourcing would run the script; use the AST parser instead.
    code = (
        "$e = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{SETUP_PS1.as_posix()}', [ref]$null, [ref]$e); "
        "if ($e) { $e | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    r = subprocess.run([PWSH, "-NoProfile", "-Command", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(PWSH is None, reason=PWSH_SKIP)
def test_setup_ps1_forwards_to_python():
    r = subprocess.run(
        [PWSH, "-NoProfile", "-File", str(SETUP_PS1), "--defaults", "--print-env", "--no-write"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Copy-paste environment for managed hosts:" in r.stdout
    assert re.search(r"(?m)^SIGNOPS_ADMIN_TOKEN=[0-9a-f]{64}$", r.stdout)


@pytest.mark.skipif(PWSH is None, reason=PWSH_SKIP)
def test_setup_ps1_native_fallback(tmp_path: Path):
    scripts = _clone_setup_scripts(tmp_path)
    env = os.environ.copy()
    env["SIGNOPS_SETUP_FORCE_NATIVE"] = "1"
    r = subprocess.run(
        [PWSH, "-NoProfile", "-File", str(scripts / "setup.ps1"), "--defaults", "--print-env"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    env_file = tmp_path / ".env"
    assert env_file.is_file()
    text = env_file.read_text(encoding="utf-8")
    token = setup.read_env_value(text, "SIGNOPS_ADMIN_TOKEN")
    assert token and re.fullmatch(r"[0-9a-f]{64}", token)
    assert "ALLOWED_HOSTS=127.0.0.1,localhost" in text
    assert token in r.stdout

