"""Token-preserving Outlook-safe compiler for schema-2 visual documents."""

from __future__ import annotations

import re

from app.dark_mode import dark_mode_head, resolve_dark_colors
from app.visual_v2_blocks import compile_block
from app.visual_v2_html import Ctx, collapse, collapse_all, hosted_image_base, skipped, table

TABLE_WIDTH = 480
_FULL = ' width="100%"'
_ROW_COLLAPSE = re.compile(r'<tr data-collapse="([a-z0-9_,]+)">')

__all__ = ["TABLE_WIDTH", "compile_schema2", "hosted_image_base"]


def _inset(node: dict) -> int:
    return node["spacing"]["padding"] + node["spacing"]["margin"]


def _box(node: dict) -> tuple[str, str]:
    attrs, css = "", ""
    if _inset(node):
        css += f"padding:{_inset(node)}px;"
    if node["background"]:
        attrs = f' bgcolor="{node["background"]}"'
        css += f"background:{node['background']};"
    if node["borderWidth"]:
        css += f"border:{node['borderWidth']}px solid {node['borderColor'] or '#D0D5DD'};"
    return attrs, css


def _style(css: str) -> str:
    return f' style="{css}"' if css else ""


def _column(col: dict, ctx: Ctx, width: int) -> str:
    inner = max(16, width - 2 * _inset(col))
    return "".join(compile_block(b, ctx, inner) for b in col["blocks"] if not skipped(b, ctx))


def _column_fields(col: dict, ctx: Ctx, width: int) -> str:
    """Fields that must all be empty for the whole column to go, or "" if it always shows."""
    inner = max(16, width - 2 * _inset(col))
    fields: list[str] = []
    for b in col["blocks"]:
        row = "" if skipped(b, ctx) else compile_block(b, ctx, inner)
        if row:
            m = _ROW_COLLAPSE.match(row)
            fields.extend(m.group(1).split(",") if m else [""])
    return collapse_all(fields)


def _widths(cols: list[dict], usable: int) -> list[int]:
    total = sum(c["width"] for c in cols)
    widths = [max(16, round(usable * c["width"] / total)) for c in cols]
    widths[-1] = max(16, widths[-1] + usable - sum(widths))
    return widths


def _row(row: dict, ctx: Ctx, width: int = TABLE_WIDTH) -> str:
    if skipped(row, ctx):
        return ""
    cols = row["columns"]
    usable = width - 2 * _inset(row)
    attrs, css = _box(row)
    if len(cols) == 1:
        col = cols[0]
        body = _column(col, ctx, usable)
        if not body:
            return ""
        cattrs, ccss = _box(col)
        if not attrs and not css and not cattrs and not ccss:
            return body
        if cattrs or ccss:
            body = table(f"<tr><td{cattrs}{_style(ccss)}>{table(body)}</td></tr>", _FULL)
        return f"<tr><td{attrs}{_style(css)}>{table(body, _FULL)}</td></tr>"

    gap = row["gap"]
    widths = _widths(cols, usable - gap * (len(cols) - 1))
    cells = []
    for i, (col, px) in enumerate(zip(cols, widths)):
        body = _column(col, ctx, px)
        if not body:
            continue
        cattrs, ccss = _box(col)
        valign = col["valign"] if col["valign"] != "top" else row["valign"]
        if cells and gap:
            cells.append(f'<td data-sep="1" width="{gap}" style="width:{gap}px;font-size:1px;">&nbsp;</td>')
        cells.append(
            f'<td{collapse(_column_fields(col, ctx, px))} width="{px}" valign="{valign}"{cattrs} style="width:{px}px;{ccss}">'
            f'{table(body, _FULL)}</td>'
        )
    if not cells:
        return ""
    return f"<tr><td{attrs}{_style(css)}>{table('<tr>' + ''.join(cells) + '</tr>')}</td></tr>"


def _has_blocks(rows: list[dict]) -> bool:
    return any(col["blocks"] for row in rows for col in row["columns"])


def compile_schema2(
    doc: dict,
    *,
    audience: str = "external",
    include_legal_html: str = "",
    legal_marker: str = "SIGNOPS-LEGAL",
    compact: bool = False,
    public_base_url: str = "",
    primary_color: str = "#0B3D2E",
    accent_color: str = "#C45C26",
) -> str:
    """Compile a parsed schema-2 document. ``{{tokens}}`` stay unresolved.

    An empty reply layout falls back to the new-message layout.
    Light-mode colors stay inline; a small allowlisted ``<style>`` + ``color-scheme``
    meta block remaps text / links / icons for clients that honor dark mode.
    """
    dark = resolve_dark_colors(
        doc.get("darkMode"),
        primary=primary_color,
        accent=accent_color,
    )
    base = hosted_image_base(public_base_url)
    ctx = Ctx(audience, include_legal_html, legal_marker, compact, base, dark)
    tree = doc["reply"] if compact and _has_blocks(doc["reply"]) else doc["newMessage"]
    width = doc["width"] if isinstance(doc.get("width"), int) else TABLE_WIDTH
    body = "".join(_row(row, ctx, width) for row in tree)
    # Icon swap CSS only when we can host both light and dark PNG variants.
    head = dark_mode_head(dark, include_icon_swap=bool(base))
    root = table(
        body,
        f' class="so-root" width="{width}"',
        f"border-collapse:collapse;width:{width}px;",
    )
    return head + root
