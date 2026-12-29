"""Interim designer: gallery, blank template, social icons and styling."""

import json
import re
import struct
import subprocess
import zlib

import pytest

from app.security_headers import CSP
from tests.rules_fixtures import AUTH, seed_world
from tests.ui_helpers import NODE, STATIC, code, needs_node, read

B = STATIC / "builder"


def src(name):
    return (B / "src" / name).read_text()


def run(tmp_path, expr):
    for f in (B / "src").rglob("*.js"):
        out = tmp_path / f.relative_to(B / "src").with_suffix(".mjs")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(re.sub(r'(from "\.{1,2}/[\w/]+)\.js"', r'\1.mjs"', f.read_text()))
    imports = "".join(f'import * as {n} from "{(tmp_path / p).as_uri()}";\n' for n, p in
                      [("s", "model/starters.mjs"), ("h", "compile/html.mjs")])
    res = subprocess.run([NODE, "--input-type=module", "-e", f"{imports}console.log(JSON.stringify({expr}));"],
                         capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


@pytest.mark.parametrize("name", ["linkedin", "x", "website"])
def test_social_icons_are_valid_pngs(client, name):
    r = client.get(f"/static/builder/social/{name}.png")
    assert r.status_code == 200 and r.headers["content-security-policy"] == CSP
    data = r.content
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat = 8, b""
    while pos < len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + size]
        assert zlib.crc32(kind + body) == struct.unpack(">I", data[pos + 8 + size:pos + 12 + size])[0]
        if kind == b"IDAT":
            idat += body
        pos += size + 12
    assert zlib.decompress(idat)
    assert f"${{SOCIAL_BASE}}/{name}.png" in src("compile/html.js")


def test_gallery_is_reachable_and_always_offers_blank():
    app = src("BuilderApp.jsx")
    assert "onLayouts={() => setShowGallery(true)}" in app and "opts.startWithGallery" in app
    assert "[BLANK, ...layouts]" in src("components/Gallery.jsx")
    assert "startWithGallery: true" in code("app.js")


def test_builder_previews_stay_sandboxed():
    for f in (B / "src").rglob("*.jsx"):
        text = f.read_text()
        assert "dangerouslySetInnerHTML" not in text and "allow-" not in text, f.name
        assert text.count("<iframe") == text.count('sandbox=""'), f.name


def test_builder_styles_use_console_tokens():
    css = src("builder.css")
    assert css == (B / "dist/builder.css").read_text()
    defined = set(re.findall(r"(--[\w-]+)\s*:", read("styles.css")))
    assert set(re.findall(r"var\((--[\w-]+)\)", css)) <= defined
    assert "url(" not in css and not re.search(r"border-radius:\s*(?:9{2,}|[1-9]\d{2,})px", css)
    assert re.search(r"\.sob-badge\s*\{[^}]*color: #11181C", css)


@needs_node
def test_every_gallery_layout_saves(env, tmp_path):
    seed_world()
    docs = run(tmp_path, "[s.blankDocument(), ...s.STARTER_LAYOUTS.map((l) => l.doc)]")
    assert docs[0]["root"] == []
    for doc in docs:
        r = env.post("/api/templates", headers=AUTH, json={"name": "L", "editor_mode": "visual", "visual_json": json.dumps(doc)})
        assert r.status_code == 200, r.text


@needs_node
def test_client_preview_escapes_values(tmp_path):
    html = run(tmp_path, 'h.compileVisualHtml(s.STARTER_LAYOUTS[0].doc, {employee: {first_name: "<script>x</script>", email: "a@b.c"},'
                         ' brandKitSummary: {name: \'"><img src=y>\', logo_url: "/assets/1/a.png"}})')
    assert "<script" not in html and "<img src=y>" not in html and "&lt;script&gt;" in html


@needs_node
def test_visual_save_and_detach_payloads_are_accepted(env, tmp_path):
    seed_world()
    app = src("BuilderApp.jsx")
    assert 'html_body: editorMode === "raw_html" ? rawHtml : null' in app
    assert 'html_body: ctx.editorMode === "raw_html" ? ctx.rawHtml : null' in app
    doc, body = run(tmp_path, "[s.STARTER_LAYOUTS[0].doc, h.compileVisualHtmlBody(s.STARTER_LAYOUTS[0].doc, {})]")
    visual = {"name": "V", "editor_mode": "visual", "visual_json": json.dumps(doc), "html_body": None}
    assert env.post("/api/templates/preview", headers=AUTH, json=visual).status_code == 200
    r = env.post("/api/templates", headers=AUTH, json=visual)
    assert r.status_code == 200, r.text
    r = env.patch(f"/api/templates/{r.json()['id']}", headers=AUTH,
                  json={"editor_mode": "raw_html", "html_body": body, "confirm_detach": True})
    assert r.status_code == 200, r.text
