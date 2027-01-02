"""Assets are PNG, JPEG, GIF or WebP only: uploads are typed by their bytes (never by the declared
Content-Type or the filename), the stored extension follows the detected type, /assets/* serves
only the stored type with nosniff, an inline safe filename and a sandbox CSP, and registered URLs
must be https links with an allowed declared type."""

import logging

import httpx
import pytest

from app.images import detect_image_type, safe_filename
from app.security_headers import ASSET_CSP, CSP, header_pairs
from tests.image_fixtures import GIF, JPEG, PNG, WEBP, png
from tests.rules_fixtures import AUTH, session

HTML = b"<!doctype html><html><body><script>alert(document.domain)</script></body></html>"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(2)</script></svg>'


def _upload(env, name, content, declared):
    return env.post("/api/assets", files={"file": (name, content, declared)}, headers=AUTH)


def _fetch(env, asset):
    return env.get(httpx.URL(asset["public_url"]).path)


def _assert_image_headers(res, mime, filename):
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == mime  # exact: no charset, nothing guessed
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["content-security-policy"] == ASSET_CSP
    assert res.headers.get_list("content-security-policy") == [ASSET_CSP]
    assert res.headers["content-disposition"] == f'inline; filename="{filename}"'


# ---- detection -------------------------------------------------------------------------------


@pytest.mark.parametrize("content,mime", [(PNG, "image/png"), (JPEG, "image/jpeg"), (GIF, "image/gif"),
                                          (WEBP, "image/webp"), (b"GIF87a" + GIF[6:], "image/gif")])
def test_detects_the_four_raster_types(content, mime):
    assert detect_image_type(content) == mime


@pytest.mark.parametrize("content", [
    b"", HTML, SVG, b"<?xml version='1.0'?>" + SVG, b"%PDF-1.7\n", b"\x89PNG\r\n\x1a\n",  # PNG sig, no IHDR
    b"\x89PNG-ours", b"GIF89a", b"RIFF\x00\x00\x00\x00WAVEfmt ", b"RIFF\x00\x00\x00\x00WEBPXXXX",
    b"BM" + b"\x00" * 40, b"II*\x00" + b"\x00" * 20, b"  " + PNG, b"\xef\xbb\xbf" + PNG, HTML + PNG,
])
def test_everything_else_is_not_an_image(content):
    assert detect_image_type(content) is None


@pytest.mark.parametrize("name,mime,out", [
    ("logo.png", "image/png", "logo.png"), ("x.html", "image/png", "x.png"),
    ("logo.png.html", "image/gif", "logo.gif"), ("photo.PNG", "image/jpeg", "photo.jpg"),
    ("../../etc/passwd", "image/webp", "passwd.webp"), ("..\\..\\a b\".svg", "image/png", "a_b.png"),
    ('lo"go\r\n;x=1.png', "image/png", "lo_go_x_1.png"), ("ünïcødé.png", "image/png", "n_c_d.png"),
    ("", "image/png", "image.png"), (".htaccess", "image/png", "image.png"),
])
def test_safe_filename_forces_the_extension(name, mime, out):
    assert safe_filename(name, mime) == out


# ---- upload ----------------------------------------------------------------------------------


def test_html_named_html_declared_png_is_refused(env):
    for name, declared in [("x.html", "image/png"), ("logo.png", "image/png"), ("x.htm", "text/html")]:
        r = _upload(env, name, HTML, declared)
        assert r.status_code == 400, (name, r.text)
        assert "PNG, JPEG, GIF or WebP" in r.json()["detail"]
    names = {item["filename"] for item in env.get("/api/assets", headers=AUTH).json()}
    assert names
    assert not any(name.endswith((".html", ".htm")) or name in {"x.png", "logo.png"} for name in names)


@pytest.mark.parametrize("name,declared", [("logo.svg", "image/svg+xml"), ("logo.png", "image/png"),
                                           ("logo.svg", "image/png")])
def test_svg_is_refused_whatever_it_is_called(env, name, declared):
    for body in (SVG, b"<?xml version='1.0'?>\n" + SVG):
        assert _upload(env, name, body, declared).status_code == 400


def test_real_png_named_html_is_stored_and_served_as_png(env):
    r = _upload(env, "x.html", png(b"-x"), "text/html")
    assert r.status_code == 200, r.text
    asset = r.json()
    assert asset["content_type"] == "image/png" and asset["filename"] == "x.png"
    assert asset["public_url"].endswith("_x.png") and ".html" not in asset["public_url"]
    got = _fetch(env, asset)
    _assert_image_headers(got, "image/png", "x.png")
    assert got.content == png(b"-x")


@pytest.mark.parametrize("name,declared,content,mime,stored", [
    ("logo.png", "image/png", JPEG + b"jpeg", "image/jpeg", "logo.jpg"),  # wrong extension and type
    ("logo.jpg", "image/jpeg", GIF + b"gif", "image/gif", "logo.gif"),
    ("logo.gif", "application/octet-stream", WEBP, "image/webp", "logo.webp"),
    ("logo.png.html", "image/png", png(b"p"), "image/png", "logo.png"),
    ("logo", "", png(b"q"), "image/png", "logo.png"),  # no extension, no declared type
])
def test_wrong_extension_and_declared_type_follow_the_bytes(env, name, declared, content, mime, stored):
    asset = _upload(env, name, content, declared).json()
    assert asset["content_type"] == mime and asset["filename"] == stored
    assert asset["public_url"].endswith("_" + stored)
    _assert_image_headers(_fetch(env, asset), mime, stored)


@pytest.mark.parametrize("content,mime", [
    (GIF + b"/*" + HTML + b"*/", "image/gif"),  # GIFAR-style GIF/HTML/JS polyglot
    (png(b"\x00" * 8 + HTML), "image/png"),
    (JPEG + b"<script>alert(1)</script>", "image/jpeg"),
    (WEBP + SVG, "image/webp"),
])
@pytest.mark.parametrize("name,declared", [("evil.html", "text/html"), ("evil.svg", "image/svg+xml"),
                                           ("evil.png", "image/png")])
def test_polyglots_are_only_ever_served_as_the_detected_image(env, content, mime, name, declared):
    asset = _upload(env, name, content, declared).json()
    stored = "evil" + {"image/gif": ".gif", "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
    assert asset["content_type"] == mime and asset["filename"] == stored
    got = _fetch(env, asset)
    _assert_image_headers(got, mime, stored)  # nosniff + sandbox CSP: a browser will not run it
    assert got.content == content


def test_same_org_control_upload_is_served_and_set_as_logo(env):
    r = env.post("/api/assets?set_as_logo=true", files={"file": ("brand.png", png(b"ok"), "image/png")},
                 headers=AUTH)
    assert r.status_code == 200, r.text
    asset = r.json()
    assert env.get("/api/org", headers=AUTH).json()["logo_asset_id"] == asset["id"]
    _assert_image_headers(_fetch(env, asset), "image/png", "brand.png")
    org_id = httpx.URL(asset["public_url"]).path.split("/")[2]
    other = httpx.URL(asset["public_url"]).path.replace(f"/assets/{org_id}/", f"/assets/{int(org_id) + 1}/")
    assert env.get(other).status_code == 404


def test_content_disposition_filename_is_safe(env):
    asset = _upload(env, 'q"; filename*=UTF-8\'\'evil.html\r\nX-Evil: 1.png', png(), "image/png").json()
    got = _fetch(env, asset)
    assert "x-evil" not in got.headers
    cd = got.headers["content-disposition"]
    assert cd.startswith('inline; filename="') and cd.count('"') == 2 and "*=" not in cd
    assert cd.endswith('.png"')


# ---- assets stored before these checks -------------------------------------------------------


def _legacy(org_id, name, content, content_type):
    from app import main, models

    folder = main.ASSETS_DIR / str(org_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(content)
    db = session()
    db.add(models.Asset(organization_id=org_id, provider="local", provider_ref=f"{org_id}/{name}",
                        filename=name, content_type=content_type,
                        public_url=f"http://testserver/assets/{org_id}/{name}"))
    db.commit()
    db.close()
    return f"/assets/{org_id}/{name}"


def _org_id():
    from app import models

    db = session()
    try:
        return db.query(models.Organization).first().id
    finally:
        db.close()


def test_legacy_assets_that_are_not_allowed_images_are_404_and_counted(env, caplog):
    from app import main

    org = _org_id()
    bad = [
        _legacy(org, "legacy-logo.svg", SVG, "image/svg+xml"),       # SVG (accepted before)
        _legacy(org, "page.html", HTML, "image/png"),                # declared png, bytes are HTML
        _legacy(org, "page2.png", HTML, "text/html"),                # stored type not an image
        _legacy(org, "fake.gif", png(), "image/gif"),                # bytes do not match stored type
        _legacy(org, "x.bmp", b"BM" + b"\x00" * 40, "image/bmp"),    # image, but not an allowed one
    ]
    good = _legacy(org, "fine.png", png(b"fine"), "image/png")
    for path in bad:
        res = env.get(path)
        assert res.status_code == 404, path
        assert res.headers["content-security-policy"] == ASSET_CSP
        assert res.headers["x-content-type-options"] == "nosniff"
        assert b"<script" not in res.content and b"<svg" not in res.content
    _assert_image_headers(env.get(good), "image/png", "fine.png")

    db = session()
    from app import models
    db.add(models.Asset(organization_id=org, provider="url", provider_ref="http://cdn.example/old.png",
                        filename="old.png", content_type="image/png", public_url="http://cdn.example/old.png"))
    db.add(models.Asset(organization_id=org, provider="url", provider_ref="https://cdn.example/a.svg",
                        filename="a.svg", content_type="image/svg+xml", public_url="https://cdn.example/a.svg"))
    db.commit()
    db.close()
    caplog.set_level(logging.WARNING, logger="signops.main")
    main.on_startup()
    assert ("stored assets that fail the image rules: local=5 (not served), url=2 (not rendered as a logo)"
            in caplog.text)
    for secret in ("legacy-logo", "page.html", "cdn.example", ".svg"):  # counts only
        assert secret not in caplog.text


# ---- headers for every /assets/* answer ------------------------------------------------------


def test_asset_paths_get_the_asset_csp_and_other_paths_keep_the_global_one(env):
    miss = env.get("/assets/1/missing.png")
    assert miss.status_code == 404
    assert miss.headers.get_list("content-security-policy") == [ASSET_CSP]
    assert env.get("/api/health").headers["content-security-policy"] == CSP
    assert ("Content-Security-Policy", ASSET_CSP) in header_pairs("/assets/1/x.png")
    assert ("Content-Security-Policy", CSP) in header_pairs("/api/org")
    assert ASSET_CSP == "default-src 'none'; sandbox"


# ---- registered URLs ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", [
    "http://cdn.example/logo.png", "javascript:alert(1)", "data:image/png;base64,AAAA",
    "https://user:pw@cdn.example/logo.png", "https://cdn.example/lo go.png", 'https://cdn.example/"x.png',
    "//cdn.example/logo.png", "https://cdn.example/\x85logo.png", "https://cdn.example:0/logo.png",
    "https://pay\u200bpal.example/logo.png",
    "https:///logo.png", "   ",
])
def test_register_url_requires_an_https_link(env, url):
    r = env.post("/api/assets/url", json={"public_url": url, "filename": "logo.png"}, headers=AUTH)
    assert r.status_code in (400, 422), (url, r.text)


@pytest.mark.parametrize("declared", ["image/svg+xml", "text/html", "image/bmp", "application/octet-stream",
                                      "image/*", "image/png; charset=utf-8"])
def test_register_url_refuses_other_declared_types(env, declared):
    r = env.post("/api/assets/url", json={"public_url": "https://cdn.example/a.png", "content_type": declared},
                 headers=AUTH)
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("filename,declared,mime,stored", [
    ("logo.html", "image/png", "image/png", "logo.png"), ("", "image/jpg", "image/jpeg", "logo.jpg"),
    ("brand.svg", "IMAGE/GIF", "image/gif", "brand.gif"), ("a.png", "image/webp", "image/webp", "a.webp"),
])
def test_register_url_forces_the_extension_to_the_declared_type(env, filename, declared, mime, stored):
    r = env.post("/api/assets/url", json={"public_url": "https://cdn.example/x/logo.svg?v=1",
                                          "filename": filename, "content_type": declared}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["content_type"] == mime and r.json()["filename"] == stored
    assert r.json()["public_url"] == "https://cdn.example/x/logo.svg?v=1"  # never fetched or rewritten
