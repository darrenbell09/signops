"""Console host for the vendored signops-designer package."""

from __future__ import annotations

import json
import subprocess

import pytest

from app.visual import compile_visual_html, parse_visual_json, starter_layout
from tests.rules_fixtures import AUTH, seed_world
from tests.ui_helpers import NODE, STATIC, code, needs_node, read, run_js


def bundle(expr):
    """Evaluate expr with the vendored designer bound to `d`."""
    script = (
        'const vm = require("vm"); const c = { console, URL, structuredClone, crypto: require("crypto").webcrypto };'
        "vm.createContext(c);"
        f'vm.runInContext(require("fs").readFileSync({json.dumps(str(STATIC / "designer" / "designer.js"))}, "utf8"), c);'
        f"const d = c.SignOpsDesigner; console.log(JSON.stringify({expr}));"
    )
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_designer_bundle_is_self_hosted():
    js = read("designer/designer.js")
    css = read("designer/designer.css")
    assert "SignOpsDesigner" in js
    assert "/static/designer/social/" in js
    assert "./assets/social/" not in js
    assert "@import" not in css
    pin = read("designer/PIN.txt")
    assert pin.startswith("signops-designer ")
    sha = pin.splitlines()[0].split(" ", 1)[1]
    assert len(sha) == 40 and set(sha) <= set("0123456789abcdef")
    for net in ("linkedin", "x", "website", "github"):
        assert (STATIC / "designer" / "social" / "brand" / f"{net}.png").is_file()


def test_pages_load_designer_css_not_builder():
    html = read("index.html")
    assert '/static/designer/designer.css' in html
    assert "builder/dist" not in html
    assert "usewaypoint" not in read("app.js").lower()


@needs_node
def test_blank_document_is_schema_2():
    doc = json.loads(run_js("signatures.js", "m.blankDocument()"))
    assert doc["schemaVersion"] == 2
    assert doc["newMessage"] and doc["reply"]


@needs_node
def test_migrated_designs_survive_the_designer_round_trip():
    for name in ("classic_logo_details", "headshot_brand_rail", "social_cta", "executive_multi_office"):
        doc = starter_layout(name)
        doc["newMessage"][0]["external_only"] = True
        back = json.loads(bundle(f"d.saveDocument(d.loadDocument({json.dumps(doc)}))"))
        again = parse_visual_json(back)
        assert again["newMessage"][0]["external_only"] is True
        assert compile_visual_html(again, include_legal_html="N") == compile_visual_html(doc, include_legal_html="N"), name


@needs_node
@pytest.mark.parametrize("use_cta", [False, True])
def test_every_gallery_layout_saves_and_keeps_the_legal_notice(env, use_cta):
    seed_world()
    docs = bundle(f"d.galleryDocuments({{ useTemplateCta: {json.dumps(use_cta)} }})")
    assert len(docs) >= 5
    for i, doc in enumerate(docs):
        r = env.post("/api/templates", headers=AUTH, json={
            "name": f"G{i}", "editor_mode": "visual", "visual_json": json.dumps(doc),
            "compact_reply_enabled": True, "compact_include_legal": True,
            "cta_label": "Book", "cta_url": "https://example.com/book",
        })
        assert r.status_code == 200, (doc["name"], r.text)
        saved = r.json()["visual_json"]
        assert "/static/designer/assets/" not in saved
        for key in ("html_body", "compact_html"):
            assert "SIGNOPS" in r.json()[key], (doc["name"], key)


def test_vendored_files_match_their_hashes():
    out = subprocess.run(["bash", str(STATIC / "designer" / "build.sh")], capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin"})
    assert out.returncode == 0, out.stderr
    assert "Apache License" in read("designer/LICENSE")


def test_app_mounts_signops_designer():
    app, host = code("app.js"), code("designer-host.js")
    assert "openDesigner(root, lib" in app
    assert "mountDesigner" in host and "/static/designer/designer.js" in host
    assert "SignOpsBuilder" not in app + host
    assert "Preview sent email" not in host
    assert "Preview sent email" not in read("designer/designer.js")
    assert "Click to rename" in read("designer/designer.js")
    assert "Custom hex color" in read("designer/designer.js")
    assert "Edit as Raw HTML" not in host
    assert "Back to Classic form" in host
    assert "topEnd:" in host
    assert "sod-host-more" in host
    assert "designer-overflow" not in host
    assert "designer-open" in app


def test_email_builder_package_is_gone():
    root = STATIC.parent
    assert not (STATIC / "builder").exists()
    assert not (root / ".github" / "workflows" / "builder-bundle.yml").exists()
    assert not list(root.glob("**/node_modules/@usewaypoint/**"))


def test_social_icons_are_public_static(client):
    seed_world()
    for net in ("linkedin", "x", "website", "github"):
        r = client.get(f"/static/designer/social/brand/{net}.png")
        assert r.status_code == 200, net
        assert r.headers["content-type"].startswith("image/")
        assert "script-src 'self'" in r.headers["content-security-policy"]
        # Brand tiles are @2x of the ~26px rendered size (52×52 IHDR).
        assert r.content[0:8] == b"\x89PNG\r\n\x1a\n"
        assert int.from_bytes(r.content[16:20], "big") == 52
        assert int.from_bytes(r.content[20:24], "big") == 52
