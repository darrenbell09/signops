"""The per-install secret behind keyed pseudonymisation (app/install_key.py)."""

import hashlib
import hmac
import logging
import os
import threading

import pytest

from app import install_key
from app.config import get_settings


@pytest.fixture()
def key_file(tmp_path, monkeypatch):
    path = tmp_path / "sub" / "install.key"
    monkeypatch.setenv("SIGNOPS_INSTALL_KEY_FILE", str(path))
    get_settings.cache_clear()
    monkeypatch.setattr(install_key, "_masters", {})
    monkeypatch.setattr(install_key, "_logged", {})
    return path


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_first_use_creates_an_owner_only_random_key(key_file):
    assert not key_file.exists()
    key = install_key.derive_key("test/a")
    assert key_file.stat().st_mode & 0o777 == 0o600
    assert len(key_file.read_bytes()) == 32 and len(key) == 32
    assert key != key_file.read_bytes()  # derived, never the master itself
    assert [p.name for p in key_file.parent.iterdir()] == ["install.key"]  # no temp file left


def test_the_key_survives_a_restart(key_file, monkeypatch):
    first = install_key.derive_key("test/a")
    monkeypatch.setattr(install_key, "_masters", {})  # a new process
    assert install_key.derive_key("test/a") == first


def test_purposes_get_independent_keys(key_file):
    assert install_key.derive_key("test/a") != install_key.derive_key("test/b")
    with pytest.raises(ValueError):
        install_key.derive_key("")


def test_a_different_install_gets_a_different_key(key_file, tmp_path, monkeypatch):
    first = install_key.derive_key("test/a")
    monkeypatch.setenv("SIGNOPS_INSTALL_KEY_FILE", str(tmp_path / "other.key"))
    get_settings.cache_clear()
    assert install_key.derive_key("test/a") != first


def test_concurrent_first_use_agrees_on_one_key(key_file, monkeypatch):
    """Workers starting together: whoever links first wins, the rest read the winner's key."""
    barrier = threading.Barrier(8)
    real_create = install_key._create
    results = []

    def racing_create(path):
        barrier.wait(5)
        real_create(path)

    monkeypatch.setattr(install_key, "_create", racing_create)
    monkeypatch.setattr(install_key, "_lock", type("NoLock", (), {"__enter__": lambda s: None,
                                                                  "__exit__": lambda s, *a: None})())

    def worker():
        install_key._masters.clear()
        results.append(install_key._master())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(results) == 8 and len(set(results)) == 1
    assert results[0] == key_file.read_bytes()


def test_a_corrupt_key_file_fails_closed_without_echoing_it(key_file):
    key_file.parent.mkdir(parents=True)
    key_file.write_bytes(b"not-a-key-but-secret-looking")
    with pytest.raises(install_key.InstallKeyError) as err:
        install_key.derive_key("test/a")
    assert "not-a-key" not in str(err.value) and str(key_file) in str(err.value)
    assert key_file.read_bytes() == b"not-a-key-but-secret-looking"  # never overwritten


def test_derivation_is_pinned_to_the_signops_v1_domain(key_file):
    """Devin #39: the "signops/v1/" prefix is part of the format. Changing it would silently
    re-key every purpose, so it is pinned here, not just used."""
    key = install_key.derive_key("sso/pending-partition")
    master = key_file.read_bytes()
    assert key == hmac.new(master, b"signops/v1/sso/pending-partition", hashlib.sha256).digest()
    assert install_key.DOMAIN == b"signops/v1/"


@pytest.mark.parametrize("size", [31, 33, 64])
def test_a_key_of_the_wrong_length_fails_closed(key_file, size):
    """Short and long both refused (a long file isn't silently truncated to 32 bytes)."""
    key_file.parent.mkdir(parents=True)
    key_file.write_bytes(b"k" * size)
    with pytest.raises(install_key.InstallKeyError):
        install_key.derive_key("test/a")
    assert key_file.read_bytes() == b"k" * size


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_a_permissive_key_file_is_used_but_logged_by_path_only(key_file, caplog):
    install_key.derive_key("test/a")  # create it (0600): no warning
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    master = key_file.read_bytes()
    os.chmod(key_file, 0o640)
    install_key._masters.clear()
    with caplog.at_level(logging.WARNING, logger="signops.install_key"):
        install_key.derive_key("test/a")
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and str(key_file) in warnings[0]
    assert master.hex() not in warnings[0] and "chmod 600" in warnings[0]


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_an_others_only_permission_bit_also_warns(key_file, caplog):
    """Devin #40: any group *or other* bit warns, e.g. 0604 with group bits clear."""
    install_key.derive_key("test/a")
    os.chmod(key_file, 0o604)
    install_key._masters.clear()
    with caplog.at_level(logging.WARNING, logger="signops.install_key"):
        install_key.derive_key("test/a")
    warnings = _warnings(caplog)
    assert len(warnings) == 1 and str(key_file) in warnings[0]


@pytest.mark.parametrize("mode", [0o601, 0o602, 0o610, 0o620])
@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_write_and_execute_bits_for_group_or_others_warn_too(key_file, caplog, mode):
    install_key.derive_key("test/a")
    os.chmod(key_file, mode)
    install_key._masters.clear()
    with caplog.at_level(logging.WARNING, logger="signops.install_key"):
        install_key.derive_key("test/a")
    assert len(_warnings(caplog)) == 1


@pytest.mark.skipif(os.name != "posix", reason="needs a real POSIX file to fake 'nt' over")
def test_no_permission_warning_on_windows(key_file, caplog, monkeypatch):
    """On Windows st_mode bits don't reflect the ACL, so the check is POSIX-only."""
    install_key.derive_key("test/a")
    os.chmod(key_file, 0o644)
    install_key._masters.clear()
    with caplog.at_level(logging.WARNING, logger="signops.install_key"):
        with monkeypatch.context() as m:
            m.setattr(install_key, "key_path", lambda: key_file)  # pathlib consults os.name too
            m.setattr(install_key.os, "name", "nt")
            install_key.derive_key("test/a")
    assert _warnings(caplog) == []


def test_a_directory_at_the_key_path_fails_closed(key_file):
    """Devin #40: an OSError (here IsADirectoryError) is the same InstallKeyError as a corrupt
    file, so sign-in answers 503 instead of a bare 500."""
    key_file.mkdir(parents=True)
    with pytest.raises(install_key.InstallKeyError) as err:
        install_key.derive_key("test/a")
    assert str(key_file) in str(err.value) and err.value.path == key_file
    assert key_file.is_dir()  # left alone


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name != "posix", reason="POSIX symlinks")
def test_a_dangling_symlink_fails_closed_and_is_picked_up_once_fixed(key_file):
    key_file.parent.mkdir(parents=True)
    target = key_file.parent / "elsewhere.key"
    key_file.symlink_to(target)
    with pytest.raises(install_key.InstallKeyError) as err:
        install_key.derive_key("test/a")
    assert str(key_file) in str(err.value)
    assert not target.exists()  # never written through the link
    assert sorted(p.name for p in key_file.parent.iterdir()) == ["install.key"]  # no temp left
    target.write_bytes(b"m" * 32)  # fixed: no restart needed, the bad state wasn't cached
    assert install_key.derive_key("test/a") == hmac.new(b"m" * 32, b"signops/v1/test/a", hashlib.sha256).digest()


def test_a_permission_error_fails_closed(key_file, monkeypatch):
    """Faked, so it also runs as root (where chmod 000 doesn't stop a read)."""
    key_file.parent.mkdir(parents=True)
    key_file.write_bytes(b"k" * 32)

    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied", str(key_file))

    monkeypatch.setattr(install_key, "open", denied, raising=False)
    with pytest.raises(install_key.InstallKeyError, match="Permission denied") as err:
        install_key.derive_key("test/a")
    assert str(key_file) in str(err.value)


def test_a_path_the_os_rejects_with_valueerror_fails_closed(key_file, monkeypatch):
    """open() raises ValueError (not OSError) for a path the OS can't take, such as one with a
    NUL byte. key_path() refuses NUL up front; this covers any other such path: the same
    InstallKeyError (so a 503, not a 500), naming the exception type and never content."""
    key_file.parent.mkdir(parents=True)
    key_file.write_bytes(b"k" * 32)

    def rejected(*args, **kwargs):
        raise ValueError("embedded null byte")

    monkeypatch.setattr(install_key, "open", rejected, raising=False)
    with pytest.raises(install_key.InstallKeyError, match="ValueError") as err:
        install_key.derive_key("test/a")
    assert str(key_file) in str(err.value)
    assert "null byte" not in str(err.value)


def test_a_folder_that_cannot_be_created_fails_closed(key_file, monkeypatch):
    real_mkdir = type(key_file).mkdir

    def read_only(self, *args, **kwargs):
        if self == key_file.parent:
            raise PermissionError(13, "Permission denied", str(self))
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(type(key_file), "mkdir", read_only)
    with pytest.raises(install_key.InstallKeyError, match="Permission denied"):
        install_key.derive_key("test/a")


def test_a_broken_key_is_not_cached_and_a_fix_is_picked_up(key_file):
    key_file.parent.mkdir(parents=True)
    key_file.write_bytes(b"short")
    for _ in range(3):
        with pytest.raises(install_key.InstallKeyError):
            install_key.derive_key("test/a")
    key_file.write_bytes(b"f" * 32)
    assert install_key.derive_key("test/a") == hmac.new(b"f" * 32, b"signops/v1/test/a", hashlib.sha256).digest()


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_repeated_log_lines_for_a_broken_key_are_throttled(key_file, caplog, monkeypatch):
    """Devin #40: a broken key is re-read on every attempt; its warning isn't repeated each time.
    It comes back after LOG_REPEAT_SECONDS with a count, and a good read resets the throttle."""
    assert install_key.LOG_REPEAT_SECONDS == 300  # "at most every 5 minutes" in the setup guide
    now = [1000.0]
    monkeypatch.setattr(install_key, "_now", lambda: now[0])
    key_file.parent.mkdir(parents=True)
    key_file.write_bytes(b"short")
    os.chmod(key_file, 0o644)
    with caplog.at_level(logging.WARNING, logger="signops.install_key"):
        for _ in range(5):
            with pytest.raises(install_key.InstallKeyError):
                install_key.derive_key("test/a")
        assert len(_warnings(caplog)) == 1
        now[0] += install_key.LOG_REPEAT_SECONDS - 1
        with pytest.raises(install_key.InstallKeyError):
            install_key.derive_key("test/a")
        assert len(_warnings(caplog)) == 1  # still inside the window
        now[0] += 1
        with pytest.raises(install_key.InstallKeyError):
            install_key.derive_key("test/a")
        warnings = _warnings(caplog)
        assert len(warnings) == 2 and str(key_file) in warnings[1]
        assert warnings[1].endswith("(5 more like this since the last report)")  # Devin #42 wording
        key_file.write_bytes(b"g" * 32)  # fixed (still 0644): the good read logs, then resets
        install_key.derive_key("test/a")
        warnings = _warnings(caplog)  # same line inside the window: held back, then reported by the reset
        assert len(warnings) == 3 and warnings[2].endswith("(1 more like this since the last report)")
        install_key._masters.clear()
        key_file.write_bytes(b"short")  # broken again right away: logged again at once
        with pytest.raises(install_key.InstallKeyError):
            install_key.derive_key("test/a")
        assert len(_warnings(caplog)) == 4 and "more like this" not in _warnings(caplog)[3]


@pytest.fixture()
def clock_and_timers(monkeypatch):
    now = [1000.0]
    timers: list[tuple[float, object, tuple]] = []
    monkeypatch.setattr(install_key, "_now", lambda: now[0])
    monkeypatch.setattr(install_key, "_start_timer", lambda delay, fn, *args: timers.append((delay, fn, args)))
    return now, timers


def _throttle_lines(caplog, name="signops.test_throttle"):
    return [r.getMessage() for r in caplog.records if r.name == name]


def test_held_back_counts_are_reported_when_attempts_stop(key_file, caplog, clock_and_timers):
    """Devin #42: a count held back by the throttle used to be lost if no attempt came after the
    window. Now the first held-back line schedules a report for the end of the window."""
    now, timers = clock_and_timers
    logger = logging.getLogger("signops.test_throttle")
    with caplog.at_level(logging.INFO, logger="signops.test_throttle"):
        install_key.log_throttled(logger, logging.ERROR, key_file, "broken: %s", "a")
        assert timers == []  # nothing held back yet
        now[0] += 10
        for _ in range(3):
            install_key.log_throttled(logger, logging.ERROR, key_file, "broken: %s", "a")
        assert [t[0] for t in timers] == [install_key.LOG_REPEAT_SECONDS - 10]  # one timer per window
        assert _throttle_lines(caplog) == ["broken: a"]
        now[0] = 1000.0 + install_key.LOG_REPEAT_SECONDS
        delay, fn, args = timers.pop()
        fn(*args)  # the window ended with no further attempt
        assert _throttle_lines(caplog) == ["broken: a", "broken: a (3 more like this since the last report)"]
        assert caplog.records[-1].levelno == logging.ERROR
        fn(*args)  # a late or repeated timer reports nothing twice
        assert len(_throttle_lines(caplog)) == 2
        now[0] += 1  # the report started a new window: a repeat is held back again, with a new timer
        install_key.log_throttled(logger, logging.ERROR, key_file, "broken: %s", "a")
        assert len(_throttle_lines(caplog)) == 2 and len(timers) == 1


def test_a_timer_from_an_old_window_does_not_report_a_newer_one(key_file, caplog, clock_and_timers):
    now, timers = clock_and_timers
    logger = logging.getLogger("signops.test_throttle")
    with caplog.at_level(logging.INFO, logger="signops.test_throttle"):
        install_key.log_throttled(logger, logging.ERROR, key_file, "broken")
        install_key.log_throttled(logger, logging.ERROR, key_file, "broken")
        now[0] += install_key.LOG_REPEAT_SECONDS  # an attempt at the window's end reports first
        install_key.log_throttled(logger, logging.ERROR, key_file, "broken")
        install_key.log_throttled(logger, logging.ERROR, key_file, "broken")  # held back in the new window
        old = timers[0]
        old[1](*old[2])
        assert _throttle_lines(caplog) == ["broken", "broken (1 more like this since the last report)"]
        new = timers[1]
        now[0] += install_key.LOG_REPEAT_SECONDS
        new[1](*new[2])
        assert _throttle_lines(caplog)[-1] == "broken (1 more like this since the last report)"
        assert len(_throttle_lines(caplog)) == 3


def test_shutdown_reports_every_held_back_count(key_file, caplog, clock_and_timers):
    logger = logging.getLogger("signops.test_throttle")
    with caplog.at_level(logging.INFO, logger="signops.test_throttle"):
        for line in ("x", "x", "x", "y", "y", "z"):
            install_key.log_throttled(logger, logging.WARNING, key_file, line)
        install_key.flush_held_back()
        assert _throttle_lines(caplog) == ["x", "y", "z", "x (2 more like this since the last report)",
                                           "y (1 more like this since the last report)"]
        install_key.flush_held_back()  # nothing left: nothing reported twice
        assert len(_throttle_lines(caplog)) == 5


def test_app_shutdown_flushes_held_back_counts(client, monkeypatch):
    import asyncio

    from app import main

    calls = []
    monkeypatch.setattr(main.install_key, "flush_held_back", lambda: calls.append("flush"))

    async def serve_once():
        async with main.lifespan(main.app):
            assert calls == []

    asyncio.run(serve_once())
    assert calls == ["flush"]


def test_a_successful_read_reports_held_back_counts_before_resetting(key_file, caplog, clock_and_timers):
    logger = logging.getLogger("signops.test_throttle")
    other = key_file.parent / "other.key"
    with caplog.at_level(logging.INFO, logger="signops.test_throttle"):
        for _ in range(3):
            install_key.log_throttled(logger, logging.ERROR, key_file, "broken")
        install_key.log_throttled(logger, logging.ERROR, other, "broken")
        install_key.log_throttled(logger, logging.ERROR, other, "broken")
        install_key._reset_log_throttle(key_file)
        assert _throttle_lines(caplog)[-1] == "broken (2 more like this since the last report)"
        assert len(_throttle_lines(caplog)) == 3  # the other file's count stays held
        assert (str(other), "broken") in install_key._logged and (str(key_file), "broken") not in install_key._logged


def test_the_real_timer_is_a_daemon_and_fires():
    fired = threading.Event()
    timer = install_key._daemon_timer(0.01, fired.set)  # the real one (conftest stubs _start_timer)
    assert timer.daemon
    assert fired.wait(5)
