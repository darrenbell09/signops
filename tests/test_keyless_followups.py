"""Follow-ups after #11/#12: token-file open race, reserved gcp- IDs, lifespan startup."""

import os
import shutil

import pytest

from app.providers import google_keyless
from app.providers.directory_http import DirectoryConfigError
from app.providers.google_keyless import validate_external_account
from tests.test_google_keyless import wif

linux_only = pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="needs /proc/self/fd")


def supplier(path, allowed):
    return google_keyless._SafeFileSupplier(str(path), {}, (str(allowed),), [])


# ---- 1. resolve-then-open race on the WIF token file ------------------------------------


@linux_only
def test_directory_swapped_for_a_symlink_between_resolve_and_open_is_refused(tmp_path, monkeypatch):
    allowed = tmp_path / "tokens"
    (allowed / "sub").mkdir(parents=True)
    (allowed / "sub" / "token").write_text("good-token")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "token").write_text("attacker-token")
    target = os.path.realpath(allowed / "sub" / "token")
    real_open = os.open
    swapped = []

    def swap_then_open(path, flags, *args, **kwargs):
        if os.fspath(path) == target and not swapped:  # after resolve, before open
            shutil.rmtree(allowed / "sub")
            (allowed / "sub").symlink_to(outside, target_is_directory=True)
            swapped.append(True)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    with pytest.raises(DirectoryConfigError, match="GOOGLE_WIF_TOKEN_DIRS") as exc:
        supplier(allowed / "sub" / "token", allowed).get_subject_token(None, None)
    assert swapped and "attacker-token" not in str(exc.value)


@linux_only
def test_swap_onto_a_protected_file_inside_the_allowed_dir_is_refused(tmp_path, monkeypatch):
    allowed = tmp_path / "tokens"
    (allowed / "sub").mkdir(parents=True)
    (allowed / "sub" / "token").write_text("good-token")
    (allowed / "keys").mkdir()
    key = allowed / "keys" / "token"
    key.write_text("{}")
    target = os.path.realpath(allowed / "sub" / "token")
    real_open = os.open

    def swap_then_open(path, flags, *args, **kwargs):
        if os.fspath(path) == target and (allowed / "sub").is_dir() and not (allowed / "sub").is_symlink():
            shutil.rmtree(allowed / "sub")
            (allowed / "sub").symlink_to(allowed / "keys", target_is_directory=True)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    s = google_keyless._SafeFileSupplier(str(allowed / "sub" / "token"), {}, (str(allowed),), [str(key)])
    with pytest.raises(DirectoryConfigError, match="SignOps secret"):
        s.get_subject_token(None, None)


def test_kubernetes_projected_token_symlink_chain_still_works(tmp_path):
    allowed = tmp_path / "tokens"
    stamp = allowed / "..2026_10_21_20_00_00.123456789"
    stamp.mkdir(parents=True)
    (stamp / "token").write_text("k8s-projected-token\n")
    (allowed / "..data").symlink_to(stamp.name, target_is_directory=True)
    (allowed / "token").symlink_to("..data/token")
    assert supplier(allowed / "token", allowed).get_subject_token(None, None) == "k8s-projected-token"


# ---- 2. reserved gcp- prefix ---------------------------------------------------------------

BASE = "//iam.googleapis.com/projects/123456/locations/global/workloadIdentityPools/{}/providers/{}"


@pytest.mark.parametrize("pool, provider", [("gcp-pool", "aks-1"), ("signops", "gcp-oidc")])
def test_reserved_gcp_prefix_is_refused_for_pool_and_provider(tmp_path, pool, provider):
    with pytest.raises(DirectoryConfigError, match="audience"):
        validate_external_account(str(wif(tmp_path, audience=BASE.format(pool, provider))))


def test_gcp_inside_an_id_is_fine(tmp_path):
    aud = BASE.format("signops-gcp-pool", "oidc-gcp")
    assert validate_external_account(str(wif(tmp_path, audience=aud)))["audience"] == aud


# ---- 3. lifespan instead of on_event ---------------------------------------------------------


def test_startup_runs_through_lifespan_not_on_event(env):
    from app.main import app
    from tests.rules_fixtures import AUTH

    assert app.router.on_startup == []  # no deprecated on_event("startup") handlers
    assert env.get("/api/org", headers=AUTH).status_code == 200  # org bootstrapped at startup


def test_importing_the_app_emits_no_on_event_deprecation(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    code = (
        "import warnings\n"
        "warnings.simplefilter('always')\n"
        "with warnings.catch_warnings(record=True) as seen:\n"
        "    warnings.simplefilter('always')\n"
        "    import app.main\n"
        "print('\\n'.join(str(w.message) for w in seen))\n"
    )
    # cwd=tmp_path: Settings reads ".env" from the working directory, so the repo's own .env
    # (if a developer has one) must not reach this child process. The app is found via PYTHONPATH.
    repo_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{tmp_path / 'x.db'}", PYTHONPATH=str(repo_root))
    out = subprocess.run([sys.executable, "-c", code], cwd=tmp_path,
                         env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "on_event" not in out.stdout


# ---- 1b. without /proc: macOS F_GETPATH, or re-resolve and compare inodes --------------


def hide_proc(monkeypatch, fcntl_module=None):
    """Simulate a system without /proc/self/fd (and, by default, without F_GETPATH)."""
    real_islink = os.path.islink

    def islink(p):
        return False if os.fspath(p).startswith("/proc/") else real_islink(p)

    monkeypatch.setattr(os.path, "islink", islink)
    monkeypatch.setattr(google_keyless, "_fcntl", fcntl_module, raising=False)


class FakeMacFcntl:
    """fcntl with F_GETPATH, answered from /proc so the test runs on Linux."""

    F_GETPATH = 50

    def __init__(self):
        self.calls = 0

    def fcntl(self, fd, cmd, buf):
        assert cmd == self.F_GETPATH and len(buf) == 1024
        self.calls += 1
        name = os.fsencode(os.readlink(f"/proc/self/fd/{fd}"))
        return name + bytes(len(buf) - len(name))


def persistent_swap(tmp_path, monkeypatch):
    """allowed/sub becomes a symlink to outside/ after resolve and before open, and stays."""
    allowed = tmp_path / "tokens"
    (allowed / "sub").mkdir(parents=True)
    (allowed / "sub" / "token").write_text("good-token")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "token").write_text("attacker-token")
    target = os.path.realpath(allowed / "sub" / "token")
    real_open = os.open
    swapped = []

    def swap_then_open(path, flags, *args, **kwargs):
        if os.fspath(path) == target and not swapped:
            shutil.rmtree(allowed / "sub")
            (allowed / "sub").symlink_to(outside, target_is_directory=True)
            swapped.append(True)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    return allowed, swapped


def test_without_proc_a_persistent_directory_to_symlink_swap_is_refused(tmp_path, monkeypatch):
    hide_proc(monkeypatch)
    allowed, swapped = persistent_swap(tmp_path, monkeypatch)
    with pytest.raises(DirectoryConfigError, match="GOOGLE_WIF_TOKEN_DIRS") as exc:
        supplier(allowed / "sub" / "token", allowed).get_subject_token(None, None)
    assert swapped and "attacker-token" not in str(exc.value)


def test_without_proc_a_swap_onto_a_protected_file_is_refused(tmp_path, monkeypatch):
    hide_proc(monkeypatch)
    allowed = tmp_path / "tokens"
    (allowed / "sub").mkdir(parents=True)
    (allowed / "sub" / "token").write_text("good-token")
    (allowed / "keys").mkdir()
    key = allowed / "keys" / "token"
    key.write_text("{}")
    target = os.path.realpath(allowed / "sub" / "token")
    real_open = os.open

    def swap_then_open(path, flags, *args, **kwargs):
        if os.fspath(path) == target and not (allowed / "sub").is_symlink():
            shutil.rmtree(allowed / "sub")
            (allowed / "sub").symlink_to(allowed / "keys", target_is_directory=True)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    s = google_keyless._SafeFileSupplier(str(allowed / "sub" / "token"), {}, (str(allowed),), [str(key)])
    with pytest.raises(DirectoryConfigError, match="SignOps secret"):
        s.get_subject_token(None, None)


def test_without_proc_an_unswapped_token_and_the_kubernetes_chain_still_work(tmp_path, monkeypatch):
    hide_proc(monkeypatch)
    allowed = tmp_path / "tokens"
    stamp = allowed / "..2026_10_21_20_00_00.123456789"
    stamp.mkdir(parents=True)
    (stamp / "token").write_text("k8s-projected-token\n")
    (allowed / "..data").symlink_to(stamp.name, target_is_directory=True)
    (allowed / "token").symlink_to("..data/token")
    assert supplier(allowed / "token", allowed).get_subject_token(None, None) == "k8s-projected-token"
    assert supplier(stamp / "token", allowed).get_subject_token(None, None) == "k8s-projected-token"


def test_without_proc_a_file_replaced_after_open_is_refused(tmp_path, monkeypatch):
    hide_proc(monkeypatch)
    allowed = tmp_path / "tokens"
    allowed.mkdir()
    token = allowed / "token"
    token.write_text("good-token")
    real_fstat = os.fstat

    def fstat_then_replace(fd):
        st = real_fstat(fd)
        token.unlink()
        token.write_text("replaced")  # new inode at the same path
        return st

    monkeypatch.setattr(os, "fstat", fstat_then_replace)
    with pytest.raises(DirectoryConfigError, match="could not confirm"):
        supplier(token, allowed).get_subject_token(None, None)


@linux_only
def test_macos_f_getpath_is_used_and_refuses_the_swap(tmp_path, monkeypatch):
    fake = FakeMacFcntl()
    hide_proc(monkeypatch, fake)
    allowed, swapped = persistent_swap(tmp_path, monkeypatch)
    with pytest.raises(DirectoryConfigError, match="GOOGLE_WIF_TOKEN_DIRS"):
        supplier(allowed / "sub" / "token", allowed).get_subject_token(None, None)
    assert swapped and fake.calls == 1


@linux_only
def test_macos_f_getpath_allows_a_normal_token(tmp_path, monkeypatch):
    fake = FakeMacFcntl()
    hide_proc(monkeypatch, fake)
    allowed = tmp_path / "tokens"
    allowed.mkdir()
    (allowed / "token").write_text("good-token")
    assert supplier(allowed / "token", allowed).get_subject_token(None, None) == "good-token"
    assert fake.calls == 1
