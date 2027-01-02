"""Schema-2 visual document parse (fail-closed)."""

from __future__ import annotations

from typing import Any

from app.visual_rules import FORBIDDEN_BLOCK_TYPES, VISUAL_MAX_BLOCKS, VisualValidationError
from app.visual_v2_fields import (
    BRAND_COLORS, CONTACT_FIELDS, LINK_TOKENS, _HEX, as_dict, as_str, audience_flag, check_fixed_href,
    check_href, check_src, choice, integer, invalid, parse_box, parse_spacing, parse_style,
    parse_visibility, ref_id, safe_id, text,
)

SCHEMA_VERSION = 2
SCHEMA2_MAX_DEPTH = 16
# One v1 identity block becomes up to four schema-2 blocks.
SCHEMA2_MAX_BLOCKS = VISUAL_MAX_BLOCKS * 4
ALLOWED_BLOCK_TYPES_V2 = frozenset({
    "logo", "photo", "text", "contact", "social", "banner", "legal", "divider", "spacer",
})
SOCIAL_LABELS = {
    "linkedin": "LinkedIn", "x": "X", "website": "Website", "github": "GitHub",
    "facebook": "Facebook", "instagram": "Instagram", "youtube": "YouTube", "tiktok": "TikTok",
    "threads": "Threads", "bluesky": "Bluesky", "mastodon": "Mastodon",
}
SOCIAL_NETWORKS = tuple(SOCIAL_LABELS)
# Networks without a profile field in SignOps need a fixed https link.
SOCIAL_TOKEN_FOR = {"linkedin": "linkedin_url", "x": "x_url", "website": "website_url"}
_SOURCES = ("brand", "person", "custom")
_ICON_STYLES = ("brand", "mono", "badge-circle", "badge-square")


def is_schema2(doc: Any) -> bool:
    return isinstance(doc, dict) and doc.get("schemaVersion") == SCHEMA_VERSION


def is_signops_v1(doc: Any) -> bool:
    return (
        isinstance(doc, dict)
        and doc.get("version") == 1
        and isinstance(doc.get("root"), list)
        and isinstance(doc.get("blocks"), dict)
        and doc.get("schemaVersion") != SCHEMA_VERSION
    )


def _social_link(value: Any, network: str) -> dict:
    token = SOCIAL_TOKEN_FOR.get(network)
    default = {"kind": "token", "token": token} if token else {"kind": "url", "url": ""}
    if value is None:
        return default
    raw = as_dict(value, "social link")
    kind = raw.get("kind")
    if kind == "url":
        return {"kind": "url", "url": check_fixed_href(raw.get("url"))}
    if kind == "token":
        chosen = raw.get("token")
        if not isinstance(chosen, str) or chosen not in LINK_TOKENS:
            raise VisualValidationError("bad_url", "social links need a link field or a fixed https URL")
        return {"kind": "token", "token": chosen}
    raise invalid("social link kind is invalid")


def _social_items(value: Any) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 12:
        raise invalid("social.networks must be a list of at most 12 items")
    items = []
    for i, entry in enumerate(value):
        raw = {"network": entry} if isinstance(entry, str) else as_dict(entry, "social item")
        network = raw.get("network")
        if not isinstance(network, str) or network not in SOCIAL_LABELS:
            raise VisualValidationError("unknown_block", f"Unknown social network {network!r}")
        items.append({
            "id": safe_id(raw.get("id"), f"soc_{i}"),
            "network": network,
            "link": _social_link(raw.get("link"), network),
        })
    return items


def _contact_fields(value: Any) -> list[str]:
    if value is None:
        return ["email", "phone"]
    if not isinstance(value, list) or len(value) > 10:
        raise invalid("contact.fields must be a list of at most 10 fields")
    for field in value:
        if not isinstance(field, str) or field not in CONTACT_FIELDS:
            raise invalid(f"Unknown contact field {field!r}")
    return list(value)


def _image(raw: dict, source: str, max_radius: int) -> dict:
    return {
        "href": check_href(raw.get("href")),
        "source": choice(raw.get("source"), _SOURCES, source),
        "src": check_src(raw.get("src")),
        "radius": integer(raw.get("radius"), 0, max_radius, 0),
        "alt": text(raw.get("alt")),
    }


def _block_fields(btype: str, raw: dict) -> dict:
    get = raw.get
    if btype == "logo":
        return {"width": integer(get("width"), 40, 240, 120), **_image(raw, "brand", 40)}
    if btype == "photo":
        return {"size": integer(get("size"), 32, 128, 64), **_image(raw, "person", 64)}
    if btype == "text":
        return {"content": text(get("content"))}
    if btype == "legal":
        # Placement only. The compiler injects the LegalNotice body.
        return {"content": ""}
    if btype == "contact":
        return {
            "fields": _contact_fields(get("fields")),
            "separator": text(get("separator"), " · ") or " · ",
            "layout": choice(get("layout"), ("stack",), "inline"),
            "icons": get("icons") is True,
            "labelStyle": choice(get("labelStyle"), ("short", "full"), "none"),
        }
    if btype == "social":
        return {
            "networks": _social_items(get("networks")),
            "iconStyle": choice(get("iconStyle"), _ICON_STYLES, "brand"),
            "size": integer(get("size"), 16, 36, 26),
            "color": choice(get("color"), BRAND_COLORS, "primary"),
            "iconGap": integer(get("iconGap"), 0, 16, 6),
        }
    if btype == "banner":
        return {
            "mode": choice(get("mode"), ("image",), "button"),
            "label": text(get("label"), "Learn more") or "Learn more",
            "href": check_href(get("href")),
            "imageUrl": check_src(get("imageUrl")),
            "background": choice(get("background"), BRAND_COLORS, "primary"),
            "color": choice(get("color"), BRAND_COLORS, "ink"),
            "padX": integer(get("padX"), 4, 24, 12),
            "padY": integer(get("padY"), 2, 20, 8),
        }
    if btype == "divider":
        return {
            "lineStyle": choice(get("lineStyle"), ("dashed", "dotted"), "solid"),
            "thickness": integer(get("thickness"), 1, 6, 2),
            "widthPercent": integer(get("widthPercent"), 20, 100, 100),
        }
    return {"height": integer(get("height"), 4, 48, 12)}


def _refs(raw: dict, keys: tuple[str, ...]) -> dict:
    return {k: ref_id(raw[k], k) for k in keys if raw.get(k) not in (None, "")}


def _parse_block(value: Any, fallback_id: str) -> dict:
    raw = as_dict(value, "block")
    btype = raw.get("type")
    if isinstance(btype, str) and btype in FORBIDDEN_BLOCK_TYPES:
        raise VisualValidationError("forbidden_block", "block-html and raw HTML blocks are forbidden")
    if not isinstance(btype, str) or btype not in ALLOWED_BLOCK_TYPES_V2:
        raise VisualValidationError("unknown_block", f"Unknown block type {btype!r}")
    style = parse_style(raw.get("style"))
    return {
        "id": safe_id(raw.get("id"), fallback_id),
        "type": btype,
        "style": style,
        "spacing": parse_spacing(raw.get("spacing"), style["paddingY"]),
        "visibility": parse_visibility(raw.get("visibility")),
        **audience_flag(raw),
        **_block_fields(btype, raw),
        **_refs(raw, ("brand_kit_id", "logo_asset_id")),
    }


def _parse_column(value: Any, fallback_id: str, counter: list[int]) -> dict:
    raw = as_dict(value, "column")
    blocks_in = raw.get("blocks")
    if blocks_in is None:
        blocks_in = []
    if not isinstance(blocks_in, list):
        raise invalid("column.blocks must be a list")
    counter[0] += len(blocks_in)
    if counter[0] > SCHEMA2_MAX_BLOCKS:
        raise VisualValidationError(
            "visual_json_too_many_blocks", f"at most {SCHEMA2_MAX_BLOCKS} blocks per layout",
        )
    return {
        "id": safe_id(raw.get("id"), fallback_id),
        "width": integer(raw.get("width"), 2, 100, 100),
        "blocks": [_parse_block(b, f"{fallback_id}_b{i}") for i, b in enumerate(blocks_in)],
        **parse_box(raw),
    }


def _parse_row(value: Any, fallback_id: str, counter: list[int]) -> dict:
    raw = as_dict(value, "row")
    cols_in = raw.get("columns")
    if not isinstance(cols_in, list) or len(cols_in) > 4:
        raise invalid("row.columns must be a list of at most 4 columns")
    columns = [_parse_column(c, f"{fallback_id}_c{i}", counter) for i, c in enumerate(cols_in or [{}])]
    return {
        "id": safe_id(raw.get("id"), fallback_id),
        "columns": columns,
        "gap": integer(raw.get("gap"), 0, 32, 12),
        **parse_box(raw),
        "visibility": parse_visibility(raw.get("visibility")),
        **audience_flag(raw),
    }


def _parse_rows(value: Any, label: str) -> list[dict]:
    if not isinstance(value, list):
        raise invalid(f"{label} must be an array")
    if len(value) > SCHEMA2_MAX_BLOCKS:
        raise VisualValidationError("visual_json_too_many_blocks", f"too many rows in {label}")
    counter = [0]
    rows = value or [{"id": f"{label}_empty", "columns": []}]
    return [_parse_row(row, f"{label}_{i}", counter) for i, row in enumerate(rows)]


def _hex_or_empty(value: Any) -> str:
    raw = as_str(value).strip()
    return raw.upper() if _HEX.fullmatch(raw) else ""


def parse_dark_mode(value: Any) -> dict:
    """Optional designer dark-mode color overrides. Empty strings mean auto-derive."""
    empty = {"text": "", "muted": "", "link": "", "icon": ""}
    if value is None:
        return empty
    if not isinstance(value, dict):
        return empty
    return {
        "text": _hex_or_empty(value.get("text")),
        "muted": _hex_or_empty(value.get("muted")),
        "link": _hex_or_empty(value.get("link")),
        "icon": _hex_or_empty(value.get("icon")),
    }


def parse_schema2(doc: dict) -> dict:
    """Validate a schema-2 document. Unknown types / unsafe URLs raise VisualValidationError."""
    raw = as_dict(doc, "document")
    if raw.get("schemaVersion") != SCHEMA_VERSION:
        raise VisualValidationError("visual_json_version", "schemaVersion must be 2")
    return {
        "schemaVersion": SCHEMA_VERSION,
        "id": safe_id(raw.get("id"), "sig"),
        "name": as_str(raw.get("name"))[:200] or "Signature",
        "brandKitId": as_str(raw.get("brandKitId"))[:80],
        "darkMode": parse_dark_mode(raw.get("darkMode")),
        "newMessage": _parse_rows(raw.get("newMessage"), "newMessage"),
        "reply": _parse_rows(raw.get("reply"), "reply"),
        "updatedAt": as_str(raw.get("updatedAt"))[:40],
        **({"width": integer(raw.get("width"), 320, 640, 480)} if "width" in raw else {}),
        **_refs(raw, ("brand_kit_id",)),
    }
