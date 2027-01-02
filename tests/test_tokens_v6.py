"""v6 tokens: SignOps copies must match the designer source of truth under static/tokens/."""

import json
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"


def test_flat_tokens_json_matches_designer_css_copy():
    css = (STATIC / "tokens" / "signops.tokens.css").read_text()
    from_css = dict(re.findall(r"--([\w-]+):\s*([^;]+);", css))
    flat = json.loads((STATIC / "tokens.json").read_text())
    # Font stacks are normalized in tokens.json for the styles.css block.
    for key, value in from_css.items():
        if key in ("so-font", "so-font-heading", "so-font-mono", "so-font-features"):
            continue
        assert flat[key] == value, key
    assert "Inter" in flat["so-font"]
    assert "Source Serif 4" in flat["so-font-heading"]
    assert "JetBrains Mono" in flat["so-font-mono"]


def test_designer_token_json_matches_site_system():
    data = json.loads((STATIC / "tokens" / "signops.tokens.json").read_text())
    assert data["meta"]["version"] == "steep"
    assert data["color"]["accent"] == "#17191C"
    assert data["color"]["bgTint"] == "#FAFAFB"
    assert data["radius"]["card"] == "24px"
    assert data["radius"]["pill"] == "999px"


def test_tokens_source_matches_designer_pin():
    source = (STATIC / "tokens" / "SOURCE.txt").read_text()
    pin = (STATIC / "designer" / "PIN.txt").read_text().splitlines()[0]
    assert pin.startswith("signops-designer ")
    assert pin in source


def test_console_nav_avoids_basecoat_sidebar_class():
    assert 'class="console-nav"' in (STATIC / "index.html").read_text()
    assert 'class="sidebar"' not in (STATIC / "index.html").read_text()
    assert 'class="sidebar"' not in (STATIC / "directory.html").read_text()


def test_logo_a_unchanged():
    import hashlib
    digest = hashlib.md5((STATIC / "logo.svg").read_bytes()).hexdigest()
    assert digest == "b02d81400a03827301a039d937c5b8dd"


def test_basecoat_bundle_is_self_hosted():
    css = (STATIC / "basecoat.css").read_text()
    urls = re.findall(r"url\(\s*['\"]?([^'\")]+)", css)
    assert not any(u.startswith("http://") or u.startswith("https://") for u in urls)
    assert (STATIC / "vendor" / "basecoat" / "basecoat.min.js").is_file()
