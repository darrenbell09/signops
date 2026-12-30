"""Dark-mode compile output: light inline baseline, dark CSS rules, sanitizer allowlist."""

from __future__ import annotations

from app.dark_mode import (
    DARK_INK,
    LIGHT_INK,
    build_dark_mode_css,
    lighten_for_dark,
    resolve_dark_colors,
    sanitize_dark_mode_css,
)
from app.signature_html import sanitize_signature
from app.visual import compile_visual_html, merge_tokens, parse_visual_json


BASE = "https://sig.example.com"
VALUES = {
    "primary_color": "#0B3D2E",
    "accent_color": "#C45C26",
    "font_stack": "Arial",
    "brand_name": "Acme",
    "display_name": "Ada L",
    "email": "ada@example.com",
    "linkedin_url": "https://www.linkedin.com/in/ada",
}


def doc(*blocks, dark_mode=None, reply=()):
    body = {
        "schemaVersion": 2,
        "newMessage": [{"columns": [{"blocks": list(blocks)}]}],
        "reply": [{"columns": [{"blocks": list(reply)}]}],
    }
    if dark_mode is not None:
        body["darkMode"] = dark_mode
    return body


def compiled(*blocks, dark_mode=None, base=BASE, **kw):
    raw = parse_visual_json(doc(*blocks, dark_mode=dark_mode))
    return compile_visual_html(raw, public_base_url=base, **kw)


def sanitized(*blocks, dark_mode=None, **kw):
    html = compiled(*blocks, dark_mode=dark_mode, **kw)
    stored = sanitize_signature(html, allow_merge_tokens=True)
    assert stored.ok, stored.errors
    assert "removed_style" not in stored.warnings, stored.warnings
    merged, _ = merge_tokens(stored.html, VALUES)
    final = sanitize_signature(merged)
    assert final.ok, final.errors
    return stored.html, final.html


def test_lighten_for_dark_raises_dark_brand_tints():
    assert lighten_for_dark("#0B3D2E") != "#0B3D2E"
    assert lighten_for_dark("#0B3D2E").startswith("#")
    # Already light colors stay put.
    assert lighten_for_dark("#E8EEF2") == "#E8EEF2"


def test_resolve_dark_colors_auto_and_overrides():
    auto = resolve_dark_colors(None, primary="#0B3D2E", accent="#C45C26")
    assert auto["text"] == DARK_INK
    assert auto["link"] == lighten_for_dark("#0B3D2E")
    custom = resolve_dark_colors(
        {"text": "#abcdef", "muted": "nope", "link": "#112233", "icon": "#445566"},
        primary="#0B3D2E",
    )
    assert custom["text"] == "#ABCDEF"
    assert custom["muted"] == auto["muted"]  # invalid → default
    assert custom["link"] == "#112233"
    assert custom["icon"] == "#445566"


def test_dark_mode_css_sanitizer_keeps_compiler_output_only():
    colors = resolve_dark_colors({"text": "#E8EEF2", "link": "#7DD3C7"}, primary="#0B3D2E")
    css = build_dark_mode_css(colors)
    assert sanitize_dark_mode_css(css) == css
    assert sanitize_dark_mode_css("p{color:red}") is None
    assert sanitize_dark_mode_css(css + "body{display:none}") is None
    assert sanitize_dark_mode_css("expression(alert(1))") is None


def test_compile_emits_light_inline_and_dark_rules():
    stored, final = sanitized({"type": "text", "content": "{{display_name}}"})
    assert f"color:{LIGHT_INK}" in stored
    assert 'class="so-ink"' in stored
    assert 'name="color-scheme" content="light dark"' in stored
    assert 'name="supported-color-schemes"' in stored
    assert "@media (prefers-color-scheme: dark)" in stored
    assert "[data-ogsc]" in stored and "[data-ogsb]" in stored
    assert f"color:{DARK_INK} !important" in stored
    assert "#000000" not in stored and "#FFFFFF" not in stored and "#ffffff" not in stored
    assert "Ada L" in final
    assert "javascript:" not in final.lower()
    assert "expression(" not in final.lower()


def test_sanitizer_keeps_dark_mode_style_and_meta_drops_unsafe():
    stored, _ = sanitized({"type": "text", "content": "Hi"})
    # Unsafe style / meta / class still refused.
    poisoned = (
        stored
        + '<style>body{background:url(https://evil.example/x)}</style>'
        + '<meta name="viewport" content="width=device-width">'
        + '<td class="evil onload">x</td>'
    )
    r = sanitize_signature(poisoned)
    assert r.ok
    assert "evil.example" not in r.html
    assert "viewport" not in r.html
    assert 'class="evil' not in r.html
    assert "prefers-color-scheme" in r.html
    assert 'class="so-ink"' in r.html or 'class="so-root"' in r.html


def test_designer_dark_mode_overrides_reach_css():
    stored, _ = sanitized(
        {"type": "text", "content": "{{display_name}}"},
        dark_mode={"text": "#F0F4F8", "muted": "#A8B3B8", "link": "#88D4C8", "icon": "#F0F4F8"},
    )
    assert "#F0F4F8 !important" in stored
    assert "#88D4C8 !important" in stored
    assert "#A8B3B8 !important" in stored


def test_social_icons_emit_light_and_dark_variants():
    stored, final = sanitized({
        "type": "social",
        "iconStyle": "brand",
        "networks": [{"network": "linkedin", "link": {"kind": "token", "token": "linkedin_url"}}],
    })
    # LinkedIn brand is colorful on both themes — single image, no swap pair.
    assert "/social/brand/linkedin.png" in stored
    assert 'class="so-icon-light"' not in stored
    stored_x, _ = sanitized({
        "type": "social",
        "iconStyle": "brand",
        "networks": [{"network": "x", "link": {"kind": "url", "url": "https://x.com/acme"}}],
    })
    # Near-black brand marks swap to the white variant in dark mode.
    assert 'class="so-icon-light"' in stored_x and 'class="so-icon-dark"' in stored_x
    assert "/social/brand/x.png" in stored_x and "/social/white/x.png" in stored_x
    assert "display:none" in stored_x
    assert "https://www.linkedin.com/in/ada" in final


def test_mono_icons_use_dark_ink_folder_in_swap():
    stored, _ = sanitized({
        "type": "social",
        "iconStyle": "mono",
        "color": "ink",
        "networks": [{"network": "github", "link": {"kind": "url", "url": "https://github.com/acme"}}],
    })
    assert "/social/mono/ink/github.png" in stored
    assert "/social/mono/dark-ink/github.png" in stored


def test_without_public_base_url_skips_icon_swap_css():
    html = compiled(
        {"type": "text", "content": "Hi"},
        base="",
    )
    assert "so-icon-light" not in html
    # Text remaps still present; icon display rules omitted when no hosted icons.
    assert "@media (prefers-color-scheme: dark)" in html
    assert "so-icon-light{display:none" not in html
    r = sanitize_signature(html)
    assert r.ok and "removed_style" not in r.warnings


def test_logo_plate_and_divider_rules_are_in_dark_css():
    stored, _ = sanitized({"type": "logo", "source": "brand", "width": 120})
    assert 'class="so-logo"' in stored
    assert 'class="so-logo-plate"' in stored
    assert "background:transparent" in stored
    assert ".so-logo-plate{background:#F4F6F6 !important;}" in stored
    stored_rule, _ = sanitized({"type": "divider"})
    assert "so-rule" in stored_rule
    assert "border-top-color:" in stored_rule


def test_badge_fill_uses_dark_icon_override_only():
    auto, _ = sanitized({
        "type": "social",
        "iconStyle": "badge-square",
        "color": "ink",
        "networks": [{"network": "linkedin", "link": {"kind": "url", "url": "https://www.linkedin.com/company/acme"}}],
    })
    assert 'class="so-badge"' in auto
    assert ".so-badge{" not in auto
    custom, _ = sanitized(
        {
            "type": "social",
            "iconStyle": "badge-square",
            "color": "ink",
            "networks": [{"network": "linkedin", "link": {"kind": "url", "url": "https://www.linkedin.com/company/acme"}}],
        },
        dark_mode={"icon": "#1C2426"},
    )
    assert ".so-badge{background:#1C2426 !important;}" in custom
    light_icon, _ = sanitized(
        {
            "type": "social",
            "iconStyle": "badge-square",
            "color": "ink",
            "networks": [{"network": "linkedin", "link": {"kind": "url", "url": "https://www.linkedin.com/company/acme"}}],
        },
        dark_mode={"icon": "#F0F4F6"},
    )
    assert ".so-badge{" not in light_icon


def test_parse_rejects_non_object_dark_mode_but_accepts_bad_hex_as_empty():
    parsed = parse_visual_json(doc({"type": "text", "content": "x"}, dark_mode={"text": "red", "link": "#abc"}))
    assert parsed["darkMode"]["text"] == ""
    assert parsed["darkMode"]["link"] == ""  # not 6-digit
    parsed2 = parse_visual_json(doc({"type": "text", "content": "x"}, dark_mode={"text": "#aabbcc"}))
    assert parsed2["darkMode"]["text"] == "#AABBCC"
