"""/assets/* never follows a symlink and answers HEAD with the same headers; image uploads are
capped at 2 MB while the body streams in (413)."""

import asyncio
import os

import httpx
import pytest

from app.security_headers import ASSET_CSP
from app.upload_limit import MAX_UPLOAD_BYTES, MULTIPART_OVERHEAD
from tests.image_fixtures import png
from app import sso
from tests.rules_fixtures import AUTH, session
from tests.session_fixtures import csrf_headers

needs_symlinks = pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="POSIX symlinks")


def _upload(env, content, name="logo.png"):
    return env.post("/api/assets", files={"file": (name, content, "image/png")}, headers=AUTH)


def _path(asset):
    return httpx.URL(asset["public_url"]).path


def _file(asset):
    from app import main

    return main.ASSETS_DIR / _path(asset).removeprefix("/assets/")


def _assert_404(env, path):
    for method in ("GET", "HEAD"):
        res = env.request(method, path)
        assert res.status_code == 404, (method, path)
        assert res.headers["content-security-policy"] == ASSET_CSP
        assert b"OUTSIDE" not in res.content and b"OTHER" not in res.content


# ---- symlinks --------------------------------------------------------------------------------


@needs_symlinks
def test_stored_file_replaced_by_symlink_to_outside_is_not_served(env, tmp_path):
    asset = _upload(env, png(b"inside")).json()
    assert env.get(_path(asset)).status_code == 200  # control
    outside = tmp_path / "outside.png"
    outside.write_bytes(png(b"OUTSIDE-SECRET"))
    target = _file(asset)
    target.unlink()
    target.symlink_to(outside)
    _assert_404(env, _path(asset))


@needs_symlinks
def test_symlink_inside_assets_dir_is_not_served(env):
    real = _upload(env, png(b"OTHER-real")).json()
    link_asset = _upload(env, png(b"link")).json()
    link = _file(link_asset)
    link.unlink()
    link.symlink_to(_file(real).name)  # relative, same folder, still under ASSETS_DIR
    _assert_404(env, _path(link_asset))
    assert env.get(_path(real)).content == png(b"OTHER-real")  # the real file is still served


@needs_symlinks
def test_symlinked_org_folder_is_not_served(env, tmp_path):
    from app import main

    asset = _upload(env, png(b"x")).json()
    org_dir = _file(asset).parent
    elsewhere = tmp_path / "elsewhere"
    org_dir.rename(elsewhere)
    (elsewhere / _file(asset).name).write_bytes(png(b"OUTSIDE"))
    org_dir.symlink_to(elsewhere, target_is_directory=True)
    assert main.ASSETS_DIR.resolve() not in (org_dir / _file(asset).name).resolve().parents
    _assert_404(env, _path(asset))


@needs_symlinks
@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="O_NOFOLLOW")
def test_open_refuses_a_symlink_even_if_it_appears_after_the_path_check(env, tmp_path, monkeypatch):
    """The realpath check is skipped here (as if the file were swapped for a symlink right after
    it): O_NOFOLLOW on the open that the response is read from still refuses it."""
    from app import main

    asset = _upload(env, png(b"inside")).json()
    outside = tmp_path / "outside.png"
    outside.write_bytes(png(b"OUTSIDE-SECRET"))
    target = _file(asset)
    target.unlink()
    target.symlink_to(outside)
    monkeypatch.setattr(main.os.path, "realpath", os.path.abspath)
    _assert_404(env, _path(asset))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs")
def test_fifo_in_place_of_the_file_is_404_without_hanging(env):
    asset = _upload(env, png(b"x")).json()
    target = _file(asset)
    target.unlink()
    os.mkfifo(target)
    _assert_404(env, _path(asset))


# ---- HEAD ------------------------------------------------------------------------------------


def test_head_has_the_get_headers_and_no_body(env):
    content = png(b"head-check")
    asset = _upload(env, content, name="brand.png").json()
    got = env.get(_path(asset))
    head = env.head(_path(asset))
    assert got.status_code == head.status_code == 200
    assert head.content == b""
    for name in ("content-type", "content-length", "content-disposition", "x-content-type-options",
                 "content-security-policy"):
        assert head.headers[name] == got.headers[name], name
    assert head.headers["content-length"] == str(len(content))
    assert head.headers["content-type"] == "image/png"
    assert head.headers.get_list("content-security-policy") == [ASSET_CSP]
    assert env.head("/assets/1/missing.png").status_code == 404


# ---- upload size cap -------------------------------------------------------------------------


def _count_assets():
    from app import models

    db = session()
    try:
        return db.query(models.Asset).count()
    finally:
        db.close()


def test_upload_of_exactly_2_mb_is_accepted(env):
    content = png(b"\x00" * (MAX_UPLOAD_BYTES - len(png())))
    assert len(content) == MAX_UPLOAD_BYTES
    r = _upload(env, content)
    assert r.status_code == 200, r.text
    assert env.head(_path(r.json())).headers["content-length"] == str(MAX_UPLOAD_BYTES)


def test_upload_one_byte_over_2_mb_is_413(env):
    before = _count_assets()
    r = _upload(env, png(b"\x00" * (MAX_UPLOAD_BYTES + 1 - len(png()))))
    assert r.status_code == 413 and r.json()["detail"] == "Image is larger than 2 MB"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert _count_assets() == before


def test_large_declared_content_length_is_413_before_the_body_is_read(env):
    before = _count_assets()
    r = _upload(env, png(b"\x00" * (5 * MAX_UPLOAD_BYTES)))
    assert r.status_code == 413
    assert _count_assets() == before


def test_chunked_upload_is_cut_off_while_streaming(env):
    """No Content-Length: the body is counted as it arrives and refused once past the cap, so
    an endless upload is never read whole."""
    from app import main

    boundary = b"XyZboundary"
    head = (b"--" + boundary + b'\r\nContent-Disposition: form-data; name="file"; filename="big.png"\r\n'
            b"Content-Type: image/png\r\n\r\n" + png())
    chunk = b"\x00" * 65536
    total_chunks = 800  # ~50 MB offered
    consumed = 0
    sent = []
    state = {"i": 0}

    async def receive():
        nonlocal consumed
        i = state["i"]
        state["i"] += 1
        body = head if i == 0 else chunk
        if i > total_chunks:
            return {"type": "http.disconnect"}
        consumed += len(body)
        return {"type": "http.request", "body": body, "more_body": i < total_chunks}

    async def send(message):
        sent.append(message)

    session_cookie = env.cookies.get(sso.SESSION_COOKIE, "")
    csrf = csrf_headers(env)["X-CSRF-Token"].encode()
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "https", "path": "/api/assets", "raw_path": b"/api/assets", "query_string": b"",
        "root_path": "", "client": ("127.0.0.1", 50000), "server": ("testserver", 443),
        "headers": [
            (b"host", b"testserver"),
            (b"cookie", f"{sso.SESSION_COOKIE}={session_cookie}".encode()),
            (b"x-csrf-token", csrf),
            (b"content-type", b"multipart/form-data; boundary=" + boundary),
            (b"transfer-encoding", b"chunked"),
        ],
    }
    asyncio.run(main.app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 413, [m.get("body") for m in sent]
    assert consumed <= MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD + len(chunk)
    assert consumed < total_chunks * len(chunk) // 10


# ---- no fd leak when the client goes away ----------------------------------------------------

proc_fds = pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="needs /proc/self/fd")


def _fd_count():
    return len(os.listdir("/proc/self/fd"))


def _asgi_get(app, path, receive, send, method="GET"):
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "client": ("127.0.0.1", 50001), "server": ("testserver", 80), "headers": [(b"host", b"testserver")],
    }
    return app(scope, receive, send)


async def _disconnected():
    return {"type": "http.disconnect"}


async def _ignore(message):
    return None


async def _send_fails(message):
    raise OSError("client went away")


@proc_fds
@pytest.mark.parametrize("mode", ["disconnect_first", "send_raises", "head", "normal"])
def test_asset_responses_never_leak_the_file(env, mode):
    from app import main

    asset = _upload(env, png(b"\x00" * 200_000)).json()  # several chunks
    path = _path(asset)
    receive = _disconnected if mode == "disconnect_first" else _never_disconnects
    send = _send_fails if mode == "send_raises" else _ignore
    method = "HEAD" if mode == "head" else "GET"

    async def run_many():
        for _ in range(60):
            try:
                await _asgi_get(main.app, path, receive, send, method)
            except Exception:
                pass  # send raising surfaces here; what matters is the fd

    asyncio.run(run_many())  # warm-up (thread pool, lazily opened files)
    before = _fd_count()
    asyncio.run(run_many())
    assert _fd_count() - before <= 3, (mode, before, _fd_count())


async def _never_disconnects():
    await asyncio.sleep(3600)
    return {"type": "http.disconnect"}


@proc_fds
def test_refused_assets_never_leak_the_file(env):
    """Every refusal after the open (type mismatch, wrong stored type) closes the file."""
    from app import main, models

    org = httpx.URL(_upload(env, png()).json()["public_url"]).path.split("/")[2]
    (main.ASSETS_DIR / org / "mismatch.png").write_bytes(b"GIF89a" + b"\x00" * 20)
    db = session()
    db.add(models.Asset(organization_id=int(org), provider="local", provider_ref=f"{org}/mismatch.png",
                        filename="mismatch.png", content_type="image/png", public_url="x"))
    db.commit()
    db.close()
    for _ in range(5):
        env.get(f"/assets/{org}/mismatch.png")
    before = _fd_count()
    for _ in range(60):
        assert env.get(f"/assets/{org}/mismatch.png").status_code == 404
        assert env.head(f"/assets/{org}/mismatch.png").status_code == 404
    assert _fd_count() - before <= 3


def test_download_is_byte_exact_across_chunks(env):
    import random

    rng = random.Random(26)
    content = png(bytes(rng.randrange(256) for _ in range(300_000)))  # > 4 chunks of 64 KiB
    asset = _upload(env, content).json()
    got = env.get(_path(asset))
    assert got.status_code == 200 and got.content == content
    assert got.headers["content-length"] == str(len(content))
