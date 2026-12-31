"""HTML helpers shared by the schema-2 compiler modules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape
from urllib.parse import urlsplit

from app.dark_mode import LIGHT_INK, LIGHT_MUTED, LIGHT_ON_BRAND, color_class
from app.links import https_link_or_empty
from app.visual_rules import _TOKEN_RE

# Mid-contrast light baseline (survives forced inversion better than pure #000 / #fff).
COLORS = {
    "primary": "{{primary_color}}",
    "accent": "{{accent_color}}",
    "ink": LIGHT_INK,
    "muted": LIGHT_MUTED,
}
FONTS = {"brand": "{{font_stack}}", "arial": "Arial, Helvetica, sans-serif", "georgia": "Georgia, Times, serif"}
ON_BRAND = LIGHT_ON_BRAND
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "testserver", "::1"})
_JOINED = re.compile(r"(\s*[·•|/,–—-]\s*)")


@dataclass(frozen=True)
class Ctx:
    audience: str
    legal_html: str
    legal_marker: str
    compact: bool
    base: str
    dark_colors: dict[str, str]


def e(value: str) -> str:
    return escape(value or "", quote=True)


def hosted_image_base(public_base_url: str) -> str:
    """https origin for images SignOps serves, or "" when PUBLIC_BASE_URL cannot provide one."""
    base = (public_base_url or "").strip().rstrip("/")
    try:
        parts = urlsplit(base)
        host = (parts.hostname or "").lower()
    except ValueError:
        return ""
    if parts.query or parts.fragment or not host:
        return ""
    if parts.scheme == "http" and host in _LOCAL_HOSTS:
        # Local trials only: sent images must be https. Previews map these back to this origin.
        base = "https://" + base[len("http://"):]
    try:
        return https_link_or_empty(base)
    except ValueError:
        return ""


def skipped(node: dict, ctx: Ctx) -> bool:
    if ctx.audience == "internal" and node.get("external_only") is True:
        return True
    return ctx.compact and node["visibility"]["hideOnReply"]


def pure_token(value: str) -> str:
    m = _TOKEN_RE.fullmatch((value or "").strip())
    return m.group(1) if m else ""


def collapse(token: str) -> str:
    return f' data-collapse="{token}"' if token else ""


def collapse_all(tokens: list[str]) -> str:
    """Collapse marker for a group: it goes only when every field in it is empty."""
    names = list(dict.fromkeys(tokens))
    return ",".join(names) if names and all(names) and len(names) <= 16 else ""


def joined_tokens(content: str) -> str:
    tokens = [pure_token(p) for p in _JOINED.split(content.strip())[::2]]
    return collapse_all(tokens)


def table(inner: str, attrs: str = "", css: str = "") -> str:
    style = f' style="{css}"' if css else ""
    return f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"{attrs}{style}>{inner}</table>'


def link(href: str, inner: str, css: str = "text-decoration:none;") -> str:
    if not href:
        return inner
    return f'<a href="{e(href)}" target="_blank" rel="noopener noreferrer" style="{css}">{inner}</a>'


def num(value: float) -> str:
    return f"{value:g}"


def resolve_color(semantic: str) -> str:
    """Brand kit key → token/hex, or a validated custom ``#RRGGBB`` as-is."""
    if semantic in COLORS:
        return COLORS[semantic]
    if len(semantic) == 7 and semantic[0] == "#" and all(
        c in "0123456789abcdefABCDEF" for c in semantic[1:]
    ):
        return semantic
    return COLORS["ink"]


def font_css(style: dict) -> str:
    """Text typography for both ``<td>`` and paste-safe inline wrappers."""
    css = (
        f"font-family:{FONTS[style['font']]};font-size:{style['fontSize']}px;"
        f"line-height:{round(style['fontSize'] * style['lineHeight'])}px;"
        f"color:{resolve_color(style['color'])};"
    )
    if style["fontWeight"] != 400:
        css += f"font-weight:{style['fontWeight']};"
    if style["letterSpacing"]:
        css += f"letter-spacing:{num(style['letterSpacing'])}px;"
    return css


def wrap_text(inner: str, style: dict, *, href: str = "") -> str:
    """Wrap text in a styled ``<span>`` (or ``<a>``) so OWA paste keeps typography.

    Clients that honour ``<td>`` styles still get them from the cell; paste into
    Outlook on the web often drops td-level text styles, so the inline wrapper
    carries the same font/size/color/weight/line-height.
    """
    if not inner:
        return ""
    css = font_css(style)
    if href:
        return link(href, inner, f"{css}text-decoration:none;")
    return f'<span style="{css}">{inner}</span>'


def color_attrs(semantic: str) -> str:
    """``class`` for dark-mode CSS targeting (inline color remains the light baseline)."""
    if semantic not in COLORS:
        return ""
    return f' class="{color_class(semantic)}"'


def separator(value: str) -> str:
    return f'<span data-sep="1">{e(value).replace(" ", "&nbsp;")}</span>'


def joined_text(content: str) -> str:
    """Escape text. In ``{{a}} · {{b}}`` each empty field takes its separator with it."""
    parts = _JOINED.split(content.strip())
    tokens = [pure_token(p) for p in parts[::2]]
    if len(tokens) < 2 or not all(tokens):
        return e(content)
    out = []
    for i, token in enumerate(tokens):
        if i:
            out.append(separator(parts[2 * i - 1]))
        out.append(f"<span{collapse(token)}>{{{{{token}}}}}</span>")
    return "".join(out)
