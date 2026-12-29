"""Linux VM installer invariants from the easy-setup security review."""

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install-vm.sh"


def run_installer(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def test_installer_is_executable_and_shellcheck_clean():
    assert SCRIPT.is_file()
    text = SCRIPT.read_text(encoding="utf-8")
    assert "SIGNOPS_SETUP_TOKEN" in text
    assert "chmod 600" in text
    assert "sqlite:////app/data/signops.db" in text
    assert "PasswordAuthentication" not in text
    assert "get.docker.com" not in text
    assert "caddy:2.10.2" in text
    assert "umask 077" in text
    assert "0.5.0" in text
    assert 'IMAGE_TAG="${2#v}"' in text
    mode = SCRIPT.stat().st_mode
    assert mode & stat.S_IXUSR


def test_installer_reexecs_under_bash_when_started_with_sh():
    res = subprocess.run(
        ["sh", str(SCRIPT), "--dry-run", "--release", "v0.5.0"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert "ghcr.io/darrenbell09/signops:0.5.0" in res.stdout


def test_dry_run_keeps_backups_on_and_pins_release():
    ok = run_installer("--dry-run", "--release", "v0.5.0")
    assert ok.returncode == 0
    assert "Would keep backups" in ok.stdout
    assert "ghcr.io/darrenbell09/signops:0.5.0" in ok.stdout
    assert "signops:v0.5.0" not in ok.stdout
    bad = run_installer("--dry-run", "--release", "main")
    assert bad.returncode != 0
    assert "release tag" in bad.stderr


def test_refuses_http_and_unpinned_source_urls():
    http = run_installer(
        "--dry-run",
        "--source-url",
        "http://raw.githubusercontent.com/darrenbell09/signops/v0.5.0/scripts/install-vm.sh",
    )
    assert http.returncode != 0
    unpinned = run_installer(
        "--dry-run",
        "--source-url",
        "https://raw.githubusercontent.com/darrenbell09/signops/main/scripts/install-vm.sh",
    )
    assert unpinned.returncode != 0
    pinned = run_installer(
        "--dry-run",
        "--release",
        "v0.5.0",
        "--source-url",
        "https://raw.githubusercontent.com/darrenbell09/signops/v0.5.0/scripts/install-vm.sh",
    )
    assert pinned.returncode == 0


def test_advanced_cannot_disable_backups():
    res = run_installer("--dry-run", "--backup-keep-days", "1")
    assert res.returncode != 0
    assert "Backups cannot be turned off" in res.stderr
    domain = run_installer("--dry-run", "--domain", "signatures.example.org", "--backup-keep-days", "14")
    assert domain.returncode == 0
    assert "trusted HTTPS certificate" in domain.stdout


def test_shellcheck_if_installed():
    if os.environ.get("SKIP_SHELLCHECK"):
        return
    from shutil import which

    if which("shellcheck") is None:
        return
    subprocess.run(["shellcheck", str(SCRIPT)], check=True)
