"""Compile single schema-2 blocks to tokenized, table-based HTML."""

from __future__ import annotations

from app.render import hidden_dedup_marker_html
from app.visual_rules import VisualValidationError
from app.dark_mode import color_class
from app.visual_v2_html import (
    COLORS, FONTS, ON_BRAND, Ctx, collapse, collapse_all, color_attrs, e, font_css, joined_text,
    joined_tokens, link, pure_token, separator, table,
)
from app.visual_v2_parse import SOCIAL_LABELS

# Brand social marks that are near-black and need a light variant in dark mode.
_DARK_BRANDS = frozenset({"x", "github", "tiktok", "threads", "website"})

SHORT_LABELS = {
    "email": "E", "phone": "T", "mobile": "M", "website_url": "W",
    "office": "Office", "company": "Company", "department": "Dept", "job_title": "Title",
}
FULL_LABELS = {
    "email": "Email", "phone": "Phone", "mobile": "Mobile", "website_url": "Web",
    "office": "Office", "company": "Company", "department": "Department", "job_title": "Title",
}


def _hosted(path: str, ctx: Ctx) -> str:
    if not ctx.base:
        raise VisualValidationError("bad_url", "PUBLIC_BASE_URL must be an https:// address to use uploaded images")
    return ctx.base + path


def _src(value: str, ctx: Ctx) -> str:
    return _hosted(value, ctx) if value.startswith("/") else value


def _img(
    src: str,
    alt: str,
    width: int,
    height: int | None,
    radius: int = 0,
    *,
    css_class: str = "",
    display: str = "block",
) -> str:
    size = f' width="{width}"' + (f' height="{height}"' if height else "")
    css = f"display:{display};border:0;width:{width}px;height:{f'{height}px' if height else 'auto'};"
    if radius:
        css += f"border-radius:{radius}px;"
    cls = f' class="{css_class}"' if css_class else ""
    return f'<img src="{e(src)}" alt="{e(alt)}"{size}{cls} style="{css}"/>'


def _logo_img(src: str, alt: str, width: int, radius: int = 0) -> str:
    """Logo on a plate that stays transparent in light mode and turns light in dark mode."""
    img = _img(src, alt, width, None, radius, css_class="so-logo")
    return table(
        f'<tr><td class="so-logo-plate" style="background:transparent;padding:0;">{img}</td></tr>',
    )


def _image(b: dict, ctx: Ctx, width: int) -> tuple[str, str]:
    if b["source"] == "custom":
        src = _src(b["src"], ctx)
    elif b["type"] == "logo" or b["source"] == "brand":
        src = "{{logo_url}}"
    else:
        src = "{{photo_url}}"
    if not src:
        return "", ""
    href = b["href"] or b["style"]["link"]
    if b["type"] == "logo":
        img = _logo_img(src, b["alt"] or "{{brand_name}}", min(b["width"], width), b["radius"])
    else:
        size = min(b["size"], width)
        img = _img(src, b["alt"] or "{{display_name}}", size, size, b["radius"])
    return link(href, img), pure_token(src)


def _contact(b: dict) -> str:
    labels = {"short": SHORT_LABELS, "full": FULL_LABELS}.get(b["labelStyle"], {})
    color = COLORS[b["style"]["color"]]
    link_class = "so-link"
    parts = []
    for field in b["fields"]:
        prefix = ("• " if b["icons"] else "") + (f"{labels[field]}: " if field in labels else "")
        value = e(prefix) + "{{" + field + "}}"
        if field == "website_url":
            value = (
                f'<a href="{{{{website_url}}}}" target="_blank" rel="noopener noreferrer" '
                f'class="{link_class}" style="color:{color};text-decoration:none;">{value}</a>'
            )
        parts.append(f"<span{collapse(field)}>{value}</span>")
    sep = '<span data-sep="1"><br/></span>' if b["layout"] == "stack" else separator(b["separator"])
    return sep.join(parts)


def _mono_dark_folder(color: str) -> str:
    if color == "ink":
        return "dark-ink"
    if color == "muted":
        return "dark-muted"
    return color


def _social_icon_pair(
    ctx: Ctx,
    network: str,
    label: str,
    icon: int,
    *,
    light_folder: str,
    dark_folder: str,
) -> str:
    """Light icon visible by default; dark variant hidden until prefers-color-scheme / data-ogsc.

    When both folders are the same (colorful brand marks), emit a single image — no swap needed.
    """
    if light_folder == dark_folder:
        return _img(f"{ctx.base}/static/designer/social/{light_folder}/{network}.png", label, icon, icon)
    light = _img(
        f"{ctx.base}/static/designer/social/{light_folder}/{network}.png",
        label, icon, icon, css_class="so-icon-light",
    )
    dark = _img(
        f"{ctx.base}/static/designer/social/{dark_folder}/{network}.png",
        label, icon, icon, css_class="so-icon-dark", display="none",
    )
    return light + dark


def _social(b: dict, ctx: Ctx) -> str:
    fill = COLORS[b["color"]]
    kind = b["iconStyle"]
    badge = kind.startswith("badge")
    size = b["size"]
    icon = max(10, round(size * 0.62)) if badge else size
    cells = []
    for item in b["networks"]:
        target = item["link"]
        token = target.get("token", "")
        href = "{{" + token + "}}" if token else target["url"]
        if not href:
            continue
        label = SOCIAL_LABELS[item["network"]]
        network = item["network"]
        if ctx.base:
            if badge:
                body = _img(
                    f"{ctx.base}/static/designer/social/white/{network}.png",
                    label, icon, icon,
                )
                radius = "border-radius:50%;" if kind == "badge-circle" else ""
                body = (
                    f'<table role="presentation" cellpadding="0" cellspacing="0"><tr><td class="so-badge" align="center" '
                    f'width="{size}" height="{size}" bgcolor="{fill}" style="background:{fill};{radius}">'
                    f'{body}</td></tr></table>'
                )
            elif kind == "mono":
                light_folder = f"mono/{b['color']}"
                dark_folder = f"mono/{_mono_dark_folder(b['color'])}"
                body = _social_icon_pair(
                    ctx, network, label, icon,
                    light_folder=light_folder, dark_folder=dark_folder,
                )
            else:
                # Brand icons: swap near-black marks to white; keep colorful brands as-is.
                dark_folder = "white" if network in _DARK_BRANDS else "brand"
                body = _social_icon_pair(
                    ctx, network, label, icon,
                    light_folder="brand", dark_folder=dark_folder,
                )
            body = link(href, body)
        else:
            # No https PUBLIC_BASE_URL to host icons from: fall back to text links.
            body = link(href, label, f"font-family:{FONTS['brand']};font-size:12px;color:{fill};")
        cells.append(f'<td{collapse(token)} style="padding:0 {b["iconGap"]}px 0 0;">{body}</td>')
    return table(f"<tr>{''.join(cells)}</tr>") if cells else ""


def _banner(b: dict, ctx: Ctx, width: int) -> tuple[str, str]:
    href = b["href"] or b["style"]["link"]
    if b["mode"] == "image" and b["imageUrl"]:
        src = _src(b["imageUrl"], ctx)
        return link(href, _img(src, b["label"], width, None)), pure_token(src)
    fill = COLORS[b["background"]]
    style = b["style"]
    cell = (
        f'<tr><td bgcolor="{fill}" style="background:{fill};padding:{b["padY"]}px {b["padX"]}px;'
        f'font-family:{FONTS[style["font"]]};font-size:{style["fontSize"]}px;font-weight:700;'
        f'color:{ON_BRAND};">'
        f'{link(href, e(b["label"]), f"color:{ON_BRAND};text-decoration:none;")}</td></tr>'
    )
    return table(cell), pure_token(b["label"])


def _divider(b: dict, width: int) -> str:
    px = max(8, round(width * b["widthPercent"] / 100))
    semantic = b["style"]["color"]
    line = f"{b['thickness']}px {b['lineStyle']} {COLORS[semantic]}"
    return table(
        f'<tr><td class="so-rule {color_class(semantic)}" style="border-top:{line};font-size:1px;line-height:1px;">&nbsp;</td></tr>',
        f' width="{px}"', f"width:{px}px;",
    )


def compile_block(b: dict, ctx: Ctx, width: int) -> str:
    """One ``<tr>`` for the block, or "" when it renders nothing."""
    kind, style = b["type"], b["style"]
    css, attrs, token, after = "", "", "", ""
    semantic = style["color"]
    if kind in ("logo", "photo"):
        body, token = _image(b, ctx, width)
    elif kind == "text":
        token = joined_tokens(b["content"])
        body = link(style["link"], joined_text(b["content"]).replace("\n", "<br/>"), f"color:{COLORS[semantic]};") if b["content"].strip() else ""
        css = font_css(style)
    elif kind == "contact":
        body, css, token = _contact(b), font_css(style), collapse_all(b["fields"])
    elif kind == "social":
        body = _social(b, ctx)
        token = collapse_all([
            n["link"].get("token", "") for n in b["networks"] if n["link"].get("token") or n["link"].get("url")
        ])
    elif kind == "banner":
        body, token = _banner(b, ctx, width)
    elif kind == "legal":
        body, css = ctx.legal_html, font_css(style)
        after = f"<tr><td>{hidden_dedup_marker_html(ctx.legal_marker)}</td></tr>"
    elif kind == "divider":
        body = _divider(b, width)
    else:
        h = b["height"]
        return f'<tr><td height="{h}" style="height:{h}px;font-size:1px;line-height:{h}px;">&nbsp;</td></tr>'
    if not body:
        return ""
    pad = b["spacing"]["padding"] + b["spacing"]["margin"]
    css += f"padding:{max(pad, 2)}px {pad}px;" if pad else "padding:2px 0;"
    if style["align"] != "left":
        attrs = f' align="{style["align"]}"'
        css += f"text-align:{style['align']};"
        if kind in ("logo", "photo", "banner"):
            body = body.replace('style="display:block;', 'style="display:inline-block;vertical-align:top;', 1)
    class_attr = color_attrs(semantic) if kind in ("text", "contact", "legal") else ""
    return f'<tr{collapse(token)}><td{attrs}{class_attr} style="{css}">{body}</td></tr>{after}'
