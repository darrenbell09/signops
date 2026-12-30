"""Email-safe dark-mode colors and CSS for compiled visual signatures.

Light-mode colors stay inline (clients that strip ``<style>`` still look right).
Clients that keep style blocks get ``color-scheme`` meta/CSS, ``prefers-color-scheme``
rules, and Outlook.com ``[data-ogsc]`` / ``[data-ogsb]`` overrides. Mid-contrast
defaults avoid pure ``#000`` / ``#fff`` so forced inversion (Gmail / some Outlook
apps) stays readable.
"""

from __future__ import annotations

import re
from html import escape

# Light baseline: mid-contrast brand tints (not pure black / white).
LIGHT_INK = "#344054"
LIGHT_MUTED = "#667085"
LIGHT_ON_BRAND = "#F2F4F7"  # button / badge text on filled backgrounds

# Dark defaults when the design does not override them.
DARK_INK = "#E8EEF2"
DARK_MUTED = "#C5D0D2"
DARK_LINK = "#7DD3C7"
DARK_ICON = "#E8EEF2"
DARK_SURFACE = "#1C2426"
LOGO_PLATE = "#F4F6F6"

# CSS class names the compiler emits and the sanitizer may keep.
SO_CLASSES = frozenset({
    "so-root",
    "so-ink",
    "so-muted",
    "so-primary",
    "so-accent",
    "so-link",
    "so-icon-light",
    "so-icon-dark",
    "so-logo",
    "so-logo-plate",
    "so-rule",
    "so-badge",
})

_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
_CLASS_TOKEN = re.compile(r"^so-[a-z0-9-]+$")
_META_NAME = frozenset({"color-scheme", "supported-color-schemes"})
_META_CONTENT = frozenset({"light dark", "dark light", "light", "dark"})

# One color/display rule used inside the dark-mode style block.
_RULE = (
    r"(?:"
    r"\.so-(?:ink|muted|primary|accent|link)(?: a)?\{(?:color|background|background-color|border-color|border-top-color):#[0-9A-Fa-f]{6} !important;\}"
    r"|\.so-rule\{border-top-color:#[0-9A-Fa-f]{6} !important;\}"
    r"|\.so-logo-plate\{background:#[0-9A-Fa-f]{6} !important;\}"
    r"|\.so-badge\{background:#[0-9A-Fa-f]{6} !important;\}"
    r"|\.so-icon-light\{display:none !important;\}"
    r"|\.so-icon-dark\{display:inline-block !important;\}"
    r")"
)
# Strict CSS grammar for the SignOps dark-mode style block only.
_SAFE_CSS = re.compile(
    r"^"
    r":root\{color-scheme:light dark;\}"
    r"@media \(prefers-color-scheme: dark\)\{" + _RULE + r"+\}"
    r"(?:\[data-ogs[cb]\] " + _RULE + r")+"
    r"$"
)


def safe_hex(value: str | None, fallback: str) -> str:
    raw = (value or "").strip()
    return raw.upper() if _HEX.match(raw) else fallback


def _parse_hex(value: str) -> tuple[int, int, int]:
    h = safe_hex(value, "#808080").lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _luma(r: int, g: int, b: int) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def color_luma(hex_color: str) -> float:
    r, g, b = _parse_hex(hex_color)
    return _luma(r, g, b)


def dark_badge_fill(light_fill: str, icon: str) -> str:
    """Badge fill for dark mode. White glyphs need a fill dark enough to stay readable.

    A custom icon color is used only when it is dark enough; otherwise the light-mode
    badge fill is kept (auto icon tints are light and would hide white badge glyphs).
    """
    icon_hex = safe_hex(icon, "")
    if icon_hex and color_luma(icon_hex) <= 140:
        return icon_hex
    fill = safe_hex(light_fill, LIGHT_INK)
    if color_luma(fill) <= 160:
        return fill
    return LIGHT_INK


def lighten_for_dark(hex_color: str, *, floor: float = 170.0) -> str:
    """Raise a brand color toward a mid-light tint that stays readable on dark surfaces."""
    r, g, b = _parse_hex(hex_color)
    luma = _luma(r, g, b)
    if luma >= floor:
        return f"#{r:02X}{g:02X}{b:02X}"
    # Blend toward white enough to clear the floor without washing out the hue.
    t = min(1.0, max(0.35, (floor - luma) / max(floor, 1.0)))
    nr = round(r + (255 - r) * t)
    ng = round(g + (255 - g) * t)
    nb = round(b + (255 - b) * t)
    return f"#{nr:02X}{ng:02X}{nb:02X}"


def resolve_dark_colors(
    dark_mode: dict | None,
    *,
    primary: str = "#0B3D2E",
    accent: str = "#C45C26",
) -> dict[str, str]:
    """Resolve designer overrides (or auto defaults) for dark text / link / icon colors."""
    raw = dark_mode if isinstance(dark_mode, dict) else {}
    primary_hex = safe_hex(primary, "#0B3D2E")
    link_auto = lighten_for_dark(primary_hex)
    icon_hex = safe_hex(raw.get("icon"), "")
    return {
        "text": safe_hex(raw.get("text"), DARK_INK),
        "muted": safe_hex(raw.get("muted"), DARK_MUTED),
        "link": safe_hex(raw.get("link"), link_auto),
        "icon": safe_hex(raw.get("icon"), DARK_ICON),
        "primary": safe_hex(raw.get("link"), link_auto),
        "accent": lighten_for_dark(safe_hex(accent, "#C45C26"), floor=160.0),
        "badge": icon_hex if icon_hex and color_luma(icon_hex) <= 140 else "",
    }


def light_color_map() -> dict[str, str]:
    """Semantic light-mode colors used as the inline baseline."""
    return {
        "primary": "{{primary_color}}",
        "accent": "{{accent_color}}",
        "ink": LIGHT_INK,
        "muted": LIGHT_MUTED,
    }


def filter_so_classes(value: str) -> str | None:
    """Keep only allowlisted ``so-*`` class tokens; drop the attribute when none remain."""
    tokens = []
    for part in (value or "").split():
        token = part.strip().lower()
        if _CLASS_TOKEN.match(token) and token in SO_CLASSES and token not in tokens:
            tokens.append(token)
    return " ".join(tokens) if tokens else None


def meta_is_color_scheme(name: str, content: str) -> bool:
    return name.strip().lower() in _META_NAME and content.strip().lower() in _META_CONTENT


def sanitize_dark_mode_css(css: str) -> str | None:
    """Return the CSS when it matches the SignOps dark-mode grammar; otherwise None."""
    # Drop newlines/tabs only. Significant single spaces (after ``[data-ogsc]`` and
    # before ``!important``) must remain for the grammar and for email clients.
    text = re.sub(r"[\n\r\t]", "", (css or "").strip())
    if not text or not _SAFE_CSS.match(text):
        return None
    return text


def build_dark_mode_css(colors: dict[str, str], *, include_icon_swap: bool = True) -> str:
    """Build the allowlisted style block body for dark-mode clients."""
    ink = safe_hex(colors.get("text"), DARK_INK)
    muted = safe_hex(colors.get("muted"), DARK_MUTED)
    primary = safe_hex(colors.get("primary"), DARK_LINK)
    accent = safe_hex(colors.get("accent"), lighten_for_dark("#C45C26", floor=160.0))
    link = safe_hex(colors.get("link"), primary)
    badge = safe_hex(colors.get("badge"), "")

    def rules(prefix: str = "") -> str:
        parts = [
            f"{prefix}.so-ink{{color:{ink} !important;}}",
            f"{prefix}.so-ink a{{color:{link} !important;}}",
            f"{prefix}.so-muted{{color:{muted} !important;}}",
            f"{prefix}.so-primary{{color:{primary} !important;}}",
            f"{prefix}.so-accent{{color:{accent} !important;}}",
            f"{prefix}.so-link{{color:{link} !important;}}",
            f"{prefix}.so-rule{{border-top-color:{muted} !important;}}",
            f"{prefix}.so-logo-plate{{background:{LOGO_PLATE} !important;}}",
        ]
        if badge:
            parts.append(f"{prefix}.so-badge{{background:{badge} !important;}}")
        if include_icon_swap:
            parts.append(f"{prefix}.so-icon-light{{display:none !important;}}")
            parts.append(f"{prefix}.so-icon-dark{{display:inline-block !important;}}")
        return "".join(parts)

    # Each Outlook.com rule repeats the [data-ogs*] prefix (email CSS has no nesting).
    return (
        ":root{color-scheme:light dark;}"
        f"@media (prefers-color-scheme: dark){{{rules()}}}"
        f"{rules('[data-ogsc] ')}"
        f"{rules('[data-ogsb] ')}"
    )


def dark_mode_head(colors: dict[str, str], *, include_icon_swap: bool = True) -> str:
    """Meta + style prefix prepended to compiled signature HTML."""
    css = build_dark_mode_css(colors, include_icon_swap=include_icon_swap)
    # Escape is defensive; the CSS grammar admits only hex and fixed keywords.
    safe_css = escape(css, quote=False)
    return (
        '<meta name="color-scheme" content="light dark">'
        '<meta name="supported-color-schemes" content="light dark">'
        f'<style type="text/css">{safe_css}</style>'
    )


def color_class(semantic: str) -> str:
    """Map a brand color key to a ``so-*`` class."""
    return {
        "ink": "so-ink",
        "muted": "so-muted",
        "primary": "so-primary",
        "accent": "so-accent",
    }.get(semantic, "so-ink")
