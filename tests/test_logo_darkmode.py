"""Dark-mode logo advisory: local PNG inspection, no remote fetches, fail-safe decode."""

from __future__ import annotations

import struct
import zlib

from app.deliverability import check_deliverability
from app.logo_darkmode import MAX_PIXELS, png_dark_on_transparent
from tests.image_fixtures import png
from tests.png_rgba import dark_transparent_png, light_transparent_png, opaque_dark_on_light_png
from tests.rules_fixtures import AUTH, seed_world


def _codes(warnings: list[dict]) -> set[str]:
    return {w["code"] for w in warnings}


def test_dark_transparent_png_is_flagged():
    assert png_dark_on_transparent(dark_transparent_png()) is True


def test_light_transparent_png_is_not_flagged():
    assert png_dark_on_transparent(light_transparent_png()) is False


def test_opaque_dark_png_with_light_background_is_not_flagged():
    assert png_dark_on_transparent(opaque_dark_on_light_png()) is False


def test_corrupt_png_is_not_flagged_and_does_not_raise():
    assert png_dark_on_transparent(b"") is False
    assert png_dark_on_transparent(b"not a png") is False
    assert png_dark_on_transparent(png(b"truncated")) is False
    truncated = dark_transparent_png()[:40]
    assert png_dark_on_transparent(truncated) is False


def test_idat_inflate_larger_than_ihdr_is_skipped():
    """A valid small IHDR with an IDAT that inflates past the declared size is ignored."""
    honest = dark_transparent_png(8)
    # Rebuild with extra uncompressed payload so inflate exceeds 8×8 RGBA rows.
    width = height = 8
    raw = bytearray()
    for _y in range(height + 4):
        raw.append(0)
        raw.extend(b"\x00\x00\x00\xff" * width)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    bomb = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )
    assert png_dark_on_transparent(honest) is True
    assert png_dark_on_transparent(bomb) is False


def test_oversize_ihdr_is_skipped_without_decode():
    width = height = int(MAX_PIXELS**0.5) + 10
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")
    assert png_dark_on_transparent(raw) is False


def test_deliverability_warns_for_local_dark_transparent_logo():
    src = "http://testserver/assets/1/logo.png"
    html = f'<img src="{src}" alt=""/>'
    w = check_deliverability(
        html,
        compact_reply_enabled=True,
        local_images={src: dark_transparent_png()},
    )
    assert "dark_logo_dark_mode" in _codes(w)
    msg = next(x["message"] for x in w if x["code"] == "dark_logo_dark_mode")
    assert "dark mode" in msg.lower()
    assert "outline" in msg.lower() or "background" in msg.lower()


def test_deliverability_skips_light_transparent_and_opaque_local_png():
    src = "http://testserver/assets/1/logo.png"
    html = f'<img src="{src}" alt=""/>'
    light = check_deliverability(html, compact_reply_enabled=True, local_images={src: light_transparent_png()})
    opaque = check_deliverability(html, compact_reply_enabled=True, local_images={src: opaque_dark_on_light_png()})
    assert "dark_logo_dark_mode" not in _codes(light)
    assert "dark_logo_dark_mode" not in _codes(opaque)


def test_remote_url_is_not_fetched_and_does_not_warn(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("deliverability must not fetch remote images")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    html = '<img src="https://cdn.example.com/logo.png" alt=""/>'
    w = check_deliverability(html, compact_reply_enabled=True, local_images={})
    assert "dark_logo_dark_mode" not in _codes(w)
    w2 = check_deliverability(html, compact_reply_enabled=True)
    assert "dark_logo_dark_mode" not in _codes(w2)


def test_corrupt_local_image_does_not_crash_check():
    src = "http://testserver/assets/1/logo.png"
    html = f'<img src="{src}" alt=""/>'
    w = check_deliverability(html, compact_reply_enabled=True, local_images={src: b"\x89PNG\r\n\x1a\nnope"})
    assert isinstance(w, list)
    assert "dark_logo_dark_mode" not in _codes(w)


def _default_template_id(client) -> int:
    rows = client.get("/api/templates", headers=AUTH).json()
    return next(t["id"] for t in rows if t.get("is_default"))


def _https_assets(monkeypatch) -> None:
    """Local asset URLs must be https or the signature sanitizer drops img src."""
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://testserver")
    from app.config import get_settings
    get_settings.cache_clear()


def test_preview_warns_for_uploaded_dark_transparent_logo(env, monkeypatch):
    _https_assets(monkeypatch)
    seed_world()
    up = env.post(
        "/api/assets?set_as_logo=true",
        files={"file": ("logo.png", dark_transparent_png(), "image/png")},
        headers=AUTH,
    )
    assert up.status_code == 200, up.text
    tid = _default_template_id(env)
    prev = env.get(f"/api/templates/{tid}/preview", headers=AUTH)
    assert prev.status_code == 200, prev.text
    codes = {w["code"] for w in prev.json()["deliverability_warnings"]}
    assert "dark_logo_dark_mode" in codes
    saved = env.patch(
        f"/api/templates/{tid}",
        headers=AUTH,
        json={"name": "Default"},
    )
    assert saved.status_code == 200, saved.text


def test_preview_light_transparent_logo_has_no_dark_mode_warning(env, monkeypatch):
    _https_assets(monkeypatch)
    seed_world()
    up = env.post(
        "/api/assets?set_as_logo=true",
        files={"file": ("logo.png", light_transparent_png(), "image/png")},
        headers=AUTH,
    )
    assert up.status_code == 200, up.text
    prev = env.get(f"/api/templates/{_default_template_id(env)}/preview", headers=AUTH)
    assert prev.status_code == 200, prev.text
    assert "dark_logo_dark_mode" not in {w["code"] for w in prev.json()["deliverability_warnings"]}


def test_preview_opaque_dark_logo_has_no_dark_mode_warning(env, monkeypatch):
    _https_assets(monkeypatch)
    seed_world()
    up = env.post(
        "/api/assets?set_as_logo=true",
        files={"file": ("logo.png", opaque_dark_on_light_png(), "image/png")},
        headers=AUTH,
    )
    assert up.status_code == 200, up.text
    prev = env.get(f"/api/templates/{_default_template_id(env)}/preview", headers=AUTH)
    assert prev.status_code == 200, prev.text
    assert "dark_logo_dark_mode" not in {w["code"] for w in prev.json()["deliverability_warnings"]}


def test_preview_remote_logo_does_not_fetch(env, monkeypatch):
    _https_assets(monkeypatch)
    seed_world()

    def boom(*_a, **_k):
        raise AssertionError("preview must not fetch remote logo URLs")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    r = env.post(
        "/api/assets/url",
        json={
            "public_url": "https://cdn.example.com/logo.png",
            "filename": "logo.png",
            "set_as_logo": True,
        },
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    prev = env.get(f"/api/templates/{_default_template_id(env)}/preview", headers=AUTH)
    assert prev.status_code == 200, prev.text
    assert "dark_logo_dark_mode" not in {w["code"] for w in prev.json()["deliverability_warnings"]}


def test_preview_corrupt_uploaded_logo_does_not_crash(env, monkeypatch):
    _https_assets(monkeypatch)
    seed_world()
    up = env.post(
        "/api/assets?set_as_logo=true",
        files={"file": ("logo.png", png(b"corrupt-payload"), "image/png")},
        headers=AUTH,
    )
    assert up.status_code == 200, up.text
    prev = env.get(f"/api/templates/{_default_template_id(env)}/preview", headers=AUTH)
    assert prev.status_code == 200, prev.text
    assert "deliverability_warnings" in prev.json()
    assert "dark_logo_dark_mode" not in {w["code"] for w in prev.json()["deliverability_warnings"]}
