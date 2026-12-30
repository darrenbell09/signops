"""Compile single schema-2 blocks to tokenized, table-based HTML."""

from __future__ import annotations

from app.render import hidden_dedup_marker_html
from app.visual_rules import VisualValidationError
from app.visual_v2_html import (
    COLORS, FONTS, Ctx, collapse, collapse_all, e, font_css, joined_text, joined_tokens, link, pure_token, separator, table,
)
from app.visual_v2_parse import SOCIAL_LABELS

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


def _img(src: str, alt: str, width: int, height: int | None, radius: int = 0) -> str:
    size = f' width="{width}"' + (f' height="{height}"' if height else "")
    css = f"display:block;border:0;width:{width}px;height:{f'{height}px' if height else 'auto'};"
    if radius:
        css += f"border-radius:{radius}px;"
    return f'<img src="{e(src)}" alt="{e(alt)}"{size} style="{css}"/>'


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
        img = _img(src, b["alt"] or "{{brand_name}}", min(b["width"], width), None, b["radius"])
    else:
        size = min(b["size"], width)
        img = _img(src, b["alt"] or "{{display_name}}", size, size, b["radius"])
    return link(href, img), pure_token(src)


def _contact(b: dict) -> str:
    labels = {"short": SHORT_LABELS, "full": FULL_LABELS}.get(b["labelStyle"], {})
    color = COLORS[b["style"]["color"]]
    parts = []
    for field in b["fields"]:
        prefix = ("• " if b["icons"] else "") + (f"{labels[field]}: " if field in labels else "")
        value = e(prefix) + "{{" + field + "}}"
        if field == "website_url":
            value = link("{{website_url}}", value, f"color:{color};text-decoration:none;")
        parts.append(f"<span{collapse(field)}>{value}</span>")
    sep = '<span data-sep="1"><br/></span>' if b["layout"] == "stack" else separator(b["separator"])
    return sep.join(parts)


def _social(b: dict, ctx: Ctx) -> str:
    fill = COLORS[b["color"]]
    kind = b["iconStyle"]
    badge = kind.startswith("badge")
    folder = "white" if badge else f"mono/{b['color']}" if kind == "mono" else "brand"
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
        if ctx.base:
            body = _img(f"{ctx.base}/static/designer/social/{folder}/{item['network']}.png", label, icon, icon)
            if badge:
                radius = "border-radius:50%;" if kind == "badge-circle" else ""
                body = (
                    f'<table role="presentation" cellpadding="0" cellspacing="0"><tr><td align="center" '
                    f'width="{size}" height="{size}" bgcolor="{fill}" style="background:{fill};{radius}">'
                    f'{body}</td></tr></table>'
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
        f'font-family:{FONTS[style["font"]]};font-size:{style["fontSize"]}px;font-weight:700;color:#FFFFFF;">'
        f'{link(href, e(b["label"]), "color:#FFFFFF;text-decoration:none;")}</td></tr>'
    )
    return table(cell), pure_token(b["label"])


def _divider(b: dict, width: int) -> str:
    px = max(8, round(width * b["widthPercent"] / 100))
    line = f"{b['thickness']}px {b['lineStyle']} {COLORS[b['style']['color']]}"
    return table(
        f'<tr><td style="border-top:{line};font-size:1px;line-height:1px;">&nbsp;</td></tr>',
        f' width="{px}"', f"width:{px}px;",
    )


def compile_block(b: dict, ctx: Ctx, width: int) -> str:
    """One ``<tr>`` for the block, or "" when it renders nothing."""
    kind, style = b["type"], b["style"]
    css, attrs, token, after = "", "", "", ""
    if kind in ("logo", "photo"):
        body, token = _image(b, ctx, width)
    elif kind == "text":
        token = joined_tokens(b["content"])
        body = link(style["link"], joined_text(b["content"]).replace("\n", "<br/>"), f"color:{COLORS[style['color']]};") if b["content"].strip() else ""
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
    return f'<tr{collapse(token)}><td{attrs} style="{css}">{body}</td></tr>{after}'
