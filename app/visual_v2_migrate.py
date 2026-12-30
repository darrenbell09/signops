"""Map validated SignOps visual_json v1 documents onto schema 2."""

from __future__ import annotations

from app.visual_rules import _CONTACT_FIELDS, VisualValidationError
from app.visual_v2_fields import check_href
from app.visual_v2_parse import SCHEMA2_MAX_BLOCKS, SCHEMA_VERSION, SOCIAL_TOKEN_FOR, is_signops_v1

_REPLY_TYPES = ("identity", "contact", "divider_legal")


class _Ids:
    """Fresh ids: v1 ids may hold any characters and may repeat."""

    def __init__(self) -> None:
        self.n = 0

    def __call__(self, prefix: str = "b") -> str:
        self.n += 1
        if self.n > SCHEMA2_MAX_BLOCKS * 4:
            raise VisualValidationError("visual_json_too_many_blocks", "too many blocks to migrate")
        return f"{prefix}{self.n}"


def _style(size: int = 12, color: str = "ink", bold: bool = False) -> dict:
    return {"fontSize": size, "color": color, "bold": bold, "paddingY": 0}


def _link(value: object) -> str:
    """v1 also allowed mailto:, tel: and non-link fields; those links are left out."""
    try:
        return check_href(str(value or "{{website_url}}"))
    except VisualValidationError:
        return ""


def _refs(props: dict) -> dict:
    """Carry v1 kit and asset ids over for the same-org check, reading them as v1 did."""
    out = {}
    for key in ("brand_kit_id", "logo_asset_id"):
        if props.get(key) in (None, ""):
            continue
        try:
            out[key] = int(props[key])
        except (TypeError, ValueError, OverflowError) as exc:
            raise VisualValidationError("visual_json_invalid", f"invalid {key}") from exc
        if not 0 <= out[key] < 10**12:
            out[key] = 0  # matches no row, so saving still refuses it
    return out


def _blocks(block: dict, ids: _Ids, *, external: bool = False, photo: bool = True) -> list[dict]:
    props = block.get("props") or {}
    flag = {"external_only": True} if external or block.get("external_only") else {}

    def make(btype: str, style: dict | None = None, **fields) -> dict:
        return {"id": ids(), "type": btype, "style": style or _style(), **flag, **fields}

    btype = block["type"]
    if btype == "logo":
        refs = _refs(props)
        return [make("logo", width=120, href="{{website_url}}", source="brand", **refs)]
    if btype == "identity":
        out = []
        if photo and props.get("show_photo"):
            out.append(make("photo", size=72, source="person", radius=8))
        out.append(make("text", _style(16, "primary", True), content="{{display_name}}"))
        out.append(make("text", content="{{job_title}}"))
        out.append(make("text", content="{{department}}"))
        return out
    if btype == "contact":
        fields = props.get("fields") or list(_CONTACT_FIELDS)
        if not isinstance(fields, list):
            fields = []
        kept = [f for f in dict.fromkeys(f for f in fields if isinstance(f, str)) if f in _CONTACT_FIELDS]
        return [make("contact", fields=kept, separator=" | ", layout="inline", labelStyle="short")]
    if btype == "social":
        wanted = (("website", True), ("linkedin", True), ("x", False))
        return [make("social", size=20, iconGap=8, iconStyle="brand", networks=[
            {"id": ids("s"), "network": net, "link": {"kind": "token", "token": SOCIAL_TOKEN_FOR[net]}}
            for net, default in wanted if props.get(net, default)
        ])]
    if btype == "cta":
        return [make(
            "banner", mode="button", label=str(props.get("label") or "Learn more"),
            href=_link(props.get("url")), background="accent", padX=14, padY=8,
        )]
    if btype == "divider_legal":
        return [make("legal", _style(10, "muted"), content="")]
    return []


def _column(ids: _Ids, blocks: list[dict], width: int = 100) -> dict:
    return {"id": ids("c"), "width": width, "blocks": blocks}


def _row(ids: _Ids, *columns: dict) -> dict:
    return {"id": ids("r"), "columns": list(columns), "gap": 12}


def _children(block: dict) -> list[list[str]]:
    return [list(col.get("children") or []) for col in (block.get("props") or {}).get("columns") or []]


def _full(doc: dict, ids: _Ids) -> list[dict]:
    blocks = doc["blocks"]
    rows = []
    for bid in doc["root"]:
        block = blocks[bid]
        if block["type"] == "columns":
            cols = _children(block)
            rows.append(_row(ids, *(
                _column(ids, [
                    b for cid in col for b in _blocks(blocks[cid], ids, external=bool(block.get("external_only")))
                ], 100 // len(cols))
                for col in cols
            )))
            continue
        mapped = _blocks(block, ids)
        if len(mapped) > 1 and mapped[0]["type"] == "photo":
            rows.append(_row(ids, _column(ids, mapped[:1], 18), _column(ids, mapped[1:], 82)))
        else:
            rows.append(_row(ids, _column(ids, mapped)))
    return rows


def _reply(doc: dict, ids: _Ids) -> list[dict]:
    """Identity, contact and legal blocks, including those inside columns."""
    blocks = doc["blocks"]
    order = []
    for bid in doc["root"]:
        block = blocks[bid]
        if block["type"] == "columns":
            order += [(blocks[cid], bool(block.get("external_only"))) for col in _children(block) for cid in col]
        else:
            order.append((block, False))
    if not any(b["type"] in ("identity", "contact") for b, _ in order):
        return []  # an empty reply falls back to the full layout
    mapped = [
        m for b, external in order if b["type"] in _REPLY_TYPES
        for m in _blocks(b, ids, external=external, photo=False)
    ]
    return [_row(ids, _column(ids, mapped))]


def migrate_signops_v1(doc: dict) -> dict:
    """Map a validated SignOps v1 document onto schema 2. Does not merge person values."""
    if not is_signops_v1(doc):
        raise VisualValidationError("visual_json_invalid", "not a SignOps v1 visual document")
    ids = _Ids()
    return {
        "schemaVersion": SCHEMA_VERSION,
        "id": "migrated",
        "name": "Signature",
        "brandKitId": "",
        "darkMode": {"text": "", "muted": "", "link": "", "icon": ""},
        "newMessage": _full(doc, ids),
        "reply": _reply(doc, ids),
        "updatedAt": "",
    }
