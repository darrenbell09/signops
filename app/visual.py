"""Phase 5 Visual Signature Designer: fail-closed visual_json validation, compile, and merge.

Canonical document (editor_mode=visual) is schema 2:
  {"schemaVersion": 2, "newMessage": [rows...], "reply": [rows...]}

SignOps v1 ({version, root, blocks}) is accepted on read and migrated to schema 2.
Allowlisted block types only. block-html / unknown types / unsafe URLs → 422.
Compiled HTML keeps {{tokens}}; merge escapes every substituted value.
"""

from __future__ import annotations

import json
import re
from html import escape

from app.config import get_settings
from app.links import https_link_or_empty
from app.visual_collapse import collapse_empty, expand_sole_columns
from app.visual_rules import (  # noqa: F401  (re-exported for callers of app.visual)
    _TOKEN_RE,
    ALLOWED_BLOCK_TYPES,
    FORBIDDEN_BLOCK_TYPES,
    MERGE_TOKENS,
    VISUAL_JSON_MAX_BYTES,
    VISUAL_MAX_BLOCKS,
    VISUAL_MAX_DEPTH,
    VisualValidationError,
    _check_tokens_in_string,
    _depth,
    _scheme,
    validate_visual_url,
)
from app.visual_v2_compile import compile_schema2, hosted_image_base
from app.visual_v2_migrate import migrate_signops_v1
from app.visual_v2_parse import SCHEMA2_MAX_DEPTH, is_schema2, is_signops_v1, parse_schema2


# Normalized schema 2 spells out every default, so the largest valid v1 design needs more room.
_STORED_MAX_BYTES = VISUAL_JSON_MAX_BYTES * 2


def parse_visual_json(raw: str | dict | None) -> dict:
    """Parse and structurally validate visual_json. Returns normalized document dict."""
    if raw is None or raw == "":
        raise VisualValidationError("visual_json_required", "visual_json is required for visual mode")
    try:
        if isinstance(raw, dict):
            doc = raw
            encoded = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
        elif isinstance(raw, str):
            encoded = raw
            doc = None
        else:
            raise VisualValidationError("visual_json_invalid", "visual_json must be a JSON object")
        size = len(encoded.encode("utf-8"))
        if size > _STORED_MAX_BYTES:
            raise VisualValidationError("visual_json_too_large", "visual_json exceeds 200 KB")
        if doc is None:
            doc = json.loads(raw)
            # Lone surrogates cannot be stored as UTF-8.
            json.dumps(doc, ensure_ascii=False).encode("utf-8")
    except VisualValidationError:
        raise
    except (TypeError, ValueError, RecursionError) as exc:
        raise VisualValidationError("visual_json_invalid", "visual_json must be valid JSON") from exc

    if not isinstance(doc, dict):
        raise VisualValidationError("visual_json_invalid", "visual_json must be a JSON object")

    if size > VISUAL_JSON_MAX_BYTES and not is_schema2(doc):
        raise VisualValidationError("visual_json_too_large", "visual_json exceeds 200 KB")
    if is_schema2(doc):
        if _depth(doc, SCHEMA2_MAX_DEPTH) > SCHEMA2_MAX_DEPTH:
            raise VisualValidationError(
                "visual_json_too_deep", f"visual_json nesting exceeds {SCHEMA2_MAX_DEPTH}",
            )
        parsed = parse_schema2(doc)
    else:
        if _depth(doc) > VISUAL_MAX_DEPTH:
            raise VisualValidationError("visual_json_too_deep", f"visual_json nesting exceeds {VISUAL_MAX_DEPTH}")
        if not (is_signops_v1(doc) or (doc.get("version", 1) == 1 and "root" in doc and "blocks" in doc)):
            raise VisualValidationError("visual_json_invalid", "visual_json must be schema 2 or SignOps v1")
        parsed = parse_schema2(migrate_signops_v1(_parse_signops_v1(doc)))
    # The stored form is parsed again on every render, so it has to fit too.
    if len(dumps_visual_json(parsed).encode("utf-8")) > _STORED_MAX_BYTES:
        raise VisualValidationError("visual_json_too_large", "visual design is too large")
    return parsed


def _parse_signops_v1(doc: dict) -> dict:
    """Validate a SignOps v1 visual document. Callers migrate the result to schema 2."""
    version = doc.get("version", 1)
    if version != 1:
        raise VisualValidationError("visual_json_version", "visual_json version must be 1")

    blocks = doc.get("blocks")
    root = doc.get("root")
    if not isinstance(blocks, dict):
        raise VisualValidationError("visual_json_invalid", "visual_json.blocks must be an object")
    if not isinstance(root, list) or not all(isinstance(x, str) and x for x in root):
        raise VisualValidationError("visual_json_invalid", "visual_json.root must be a list of block ids")
    if len(blocks) > VISUAL_MAX_BLOCKS:
        raise VisualValidationError("visual_json_too_many_blocks", f"at most {VISUAL_MAX_BLOCKS} blocks")

    for bid, block in blocks.items():
        if not isinstance(bid, str) or not bid:
            raise VisualValidationError("visual_json_invalid", "block ids must be non-empty strings")
        if not isinstance(block, dict):
            raise VisualValidationError("visual_json_invalid", f"block {bid!r} must be an object")
        btype = block.get("type")
        if not isinstance(btype, str):
            raise VisualValidationError("unknown_block", "block type must be a string")
        if btype in FORBIDDEN_BLOCK_TYPES or btype == "block-html":
            raise VisualValidationError("forbidden_block", "block-html and raw HTML blocks are forbidden")
        if btype not in ALLOWED_BLOCK_TYPES:
            raise VisualValidationError("unknown_block", f"Unknown block type {btype!r}")
        if block.get("external_only") not in (None, True, False):
            raise VisualValidationError("visual_json_invalid", "external_only must be a boolean")
        props = block.get("props") or {}
        if not isinstance(props, dict):
            raise VisualValidationError("visual_json_invalid", f"block {bid!r} props must be an object")
        _validate_block_props(btype, props, blocks, depth=1)

    for rid in root:
        if rid not in blocks:
            raise VisualValidationError("visual_json_invalid", f"root references unknown block {rid!r}")
        if blocks[rid]["type"] == "columns":
            # columns at root are fine; nested columns checked in props
            pass

    return {"version": 1, "root": list(root), "blocks": blocks}


def _validate_block_props(btype: str, props: dict, blocks: dict, *, depth: int) -> None:
    if depth > 2:
        raise VisualValidationError("columns_too_deep", "columns nesting exceeds 2 levels")
    if btype == "columns":
        cols = props.get("columns")
        if not isinstance(cols, list) or not (1 <= len(cols) <= 2):
            raise VisualValidationError("bad_columns", "columns must have 1 or 2 column entries")
        for col in cols:
            if not isinstance(col, dict):
                raise VisualValidationError("bad_columns", "each column must be an object")
            children = col.get("children") or []
            if not isinstance(children, list):
                raise VisualValidationError("bad_columns", "column children must be a list")
            for cid in children:
                if not isinstance(cid, str) or cid not in blocks:
                    raise VisualValidationError("bad_columns", f"unknown column child {cid!r}")
                child = blocks[cid]
                if not isinstance(child, dict):
                    raise VisualValidationError("visual_json_invalid", f"block {cid!r} must be an object")
                ctype = child.get("type")
                if ctype == "columns":
                    raise VisualValidationError("columns_too_deep", "nested columns are not allowed")
                if not isinstance(ctype, str) or ctype in FORBIDDEN_BLOCK_TYPES or ctype not in ALLOWED_BLOCK_TYPES:
                    raise VisualValidationError("unknown_block", f"Unknown block type {ctype!r}")
                child_props = child.get("props") or {}
                if not isinstance(child_props, dict):
                    raise VisualValidationError("visual_json_invalid", f"block {cid!r} props must be an object")
                _validate_block_props(ctype, child_props, blocks, depth=depth + 1)
        return
    if btype == "cta":
        for key in ("label", "url"):
            if key in props and isinstance(props[key], str):
                _check_tokens_in_string(props[key])
        if "url" in props and isinstance(props["url"], str) and props["url"].strip():
            validate_visual_url(props["url"])
        return
    if btype == "logo":
        for key in ("url", "href", "logo_url", "website_url"):
            if key in props and isinstance(props[key], str) and props[key].strip():
                validate_visual_url(props[key])
                _check_tokens_in_string(props[key])
        return
    if btype in ("identity", "contact", "social", "divider_legal"):
        for v in props.values():
            if isinstance(v, str):
                _check_tokens_in_string(v)
                if "{{" not in v and _scheme(v) in ("http", "javascript", "data", "vbscript", "file"):
                    raise VisualValidationError("bad_url", f"Unsafe URL scheme in {btype} props")
        return
    # Reject style / font / background image keys anywhere.
    for bad in ("style", "css", "backgroundImage", "background_image", "fontFamily", "font_family"):
        if bad in props:
            raise VisualValidationError("forbidden_props", f"{bad} is not allowed on visual blocks")


def dumps_visual_json(doc: dict) -> str:
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False, sort_keys=True)


def normalized_visual_json(raw: str | None) -> str | None:
    """Stored visual JSON as schema 2 for API readers. Unreadable rows pass through unchanged."""
    if not raw:
        return raw
    try:
        return dumps_visual_json(parse_visual_json(raw))
    except VisualValidationError:
        return raw


def compile_visual_html(
    doc: dict,
    *,
    audience: str = "external",
    include_legal_html: str = "",
    legal_marker: str = "SIGNOPS-LEGAL",
    compact: bool = False,
    public_base_url: str | None = None,
    primary_color: str = "#0B3D2E",
    accent_color: str = "#C45C26",
) -> str:
    """Compile validated visual_json to Outlook-safe table HTML with {{tokens}} preserved.

    ``audience=internal`` strips blocks with external_only=true.
    ``compact`` compiles the schema-2 reply tree.
    """
    if public_base_url is None:
        public_base_url = get_settings().public_base_url
    if is_signops_v1(doc) and not is_schema2(doc):
        doc = parse_visual_json(doc)
    if is_schema2(doc):
        return compile_schema2(
            doc,
            audience=audience,
            include_legal_html=include_legal_html,
            legal_marker=legal_marker,
            compact=compact,
            public_base_url=public_base_url,
            primary_color=primary_color,
            accent_color=accent_color,
        )
    raise VisualValidationError("visual_json_invalid", "visual_json must be schema 2 or SignOps v1")


def merge_tokens(
    html: str,
    values: dict[str, str],
    *,
    unknown: str = "empty",
) -> tuple[str, list[str]]:
    """Substitute {{tokens}} with html.escape(quote=True). Returns (html, missing_fields).

    Empty employee fields collapse their data-collapse wrappers and trailing separators.
    Unknown tokens: refuse ('refuse') or resolve to empty ('empty').
    """
    missing: list[str] = []

    def clean(name: str) -> str:
        raw = values.get(name, "")
        val = "" if raw is None else str(raw)
        if not val.strip():
            return ""
        # URLs in href/src are validated by the caller before putting into values;
        # still checked here and escaped for attribute safety.
        if name.endswith("_url"):
            try:
                return https_link_or_empty(val)
            except ValueError:
                return ""
        return val

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in MERGE_TOKENS:
            if unknown == "refuse":
                raise VisualValidationError("unknown_token", f"Unknown merge token {{{{{name}}}}}")
            return ""
        val = clean(name)
        if not val:
            if name not in ("primary_color", "accent_color", "font_stack", "brand_name"):
                missing.append(name)
            return ""
        return escape(val, quote=True)

    empty = {name for name in MERGE_TOKENS if not clean(name)}
    out = _TOKEN_RE.sub(repl, expand_sole_columns(collapse_empty(html or "", empty)))
    out = re.sub(r'<a\b[^>]*>\s*<img\b[^>]*\ssrc=""[^>]*/?>\s*</a>', "", out, flags=re.I)
    out = re.sub(r'<img\b[^>]*\ssrc=""[^>]*/?>', "", out, flags=re.I)
    # Empty hrefs
    out = re.sub(r'\shref=""', "", out)
    return out, sorted(set(missing))


def merge_values_from_context(ctx, *, cta_label: str = "", cta_url: str = "") -> dict[str, str]:
    """Build the merge map from a RenderContext-like object (exact DB/brand field names)."""
    display = " ".join(p for p in [ctx.first_name, ctx.last_name] if p).strip() or getattr(ctx, "email", "")
    values = {name: getattr(ctx, name, "") or "" for name in MERGE_TOKENS}
    values["display_name"] = display
    values["brand_name"] = getattr(ctx, "brand_name", "") or getattr(ctx, "org_name", "") or ""
    values["cta_label"] = cta_label or getattr(ctx, "cta_label", "") or ""
    values["cta_url"] = cta_url or getattr(ctx, "cta_url", "") or ""
    # Local trials store uploads under http://127.0.0.1; use the same https form as the compiler.
    base = (get_settings().public_base_url or "").rstrip("/")
    hosted = hosted_image_base(base)
    if hosted and hosted != base and values["logo_url"].startswith(f"{base}/assets/"):
        values["logo_url"] = hosted + values["logo_url"][len(base):]
    return values


def starter_layout(name: str) -> dict:
    """Return a validated visual_json document for a named starter (or blank visual)."""
    layouts = {
        "classic_logo_details": _starter_classic(),
        "headshot_brand_rail": _starter_headshot(),
        "compact_reply": _starter_compact(),
        "minimal_text": _starter_minimal(),
        "social_cta": _starter_social_cta(),
        "legal_heavy": _starter_legal(),
        "executive_multi_office": _starter_executive(),
    }
    key = (name or "classic_logo_details").strip().lower()
    doc = layouts.get(key) or _starter_classic()
    return parse_visual_json(doc)  # migrates v1 starters to schema 2


def _starter_classic() -> dict:
    return {
        "version": 1,
        "root": ["logo", "identity", "contact", "social", "legal"],
        "blocks": {
            "logo": {"type": "logo", "external_only": False, "props": {}},
            "identity": {"type": "identity", "external_only": False, "props": {"show_photo": False}},
            "contact": {"type": "contact", "external_only": False, "props": {"fields": ["email", "phone", "mobile"]}},
            "social": {"type": "social", "external_only": False, "props": {"linkedin": True, "x": False, "website": True}},
            "legal": {"type": "divider_legal", "external_only": False, "props": {}},
        },
    }


def _starter_headshot() -> dict:
    return {
        "version": 1,
        "root": ["cols"],
        "blocks": {
            "cols": {"type": "columns", "external_only": False, "props": {
                "columns": [{"children": ["identity"]}, {"children": ["logo", "contact", "social"]}],
            }},
            "identity": {"type": "identity", "external_only": False, "props": {"show_photo": True}},
            "logo": {"type": "logo", "external_only": False, "props": {}},
            "contact": {"type": "contact", "external_only": False, "props": {"fields": ["email", "phone"]}},
            "social": {"type": "social", "external_only": False, "props": {"linkedin": True, "website": True}},
        },
    }


def _starter_compact() -> dict:
    return {
        "version": 1,
        "root": ["identity", "contact"],
        "blocks": {
            "identity": {"type": "identity", "external_only": False, "props": {"show_photo": False}},
            "contact": {"type": "contact", "external_only": False, "props": {"fields": ["email", "phone"]}},
        },
    }


def _starter_minimal() -> dict:
    return {
        "version": 1,
        "root": ["identity", "contact"],
        "blocks": {
            "identity": {"type": "identity", "external_only": False, "props": {"show_photo": False}},
            "contact": {"type": "contact", "external_only": False, "props": {"fields": ["email"]}},
        },
    }


def _starter_social_cta() -> dict:
    return {
        "version": 1,
        "root": ["logo", "identity", "social", "cta", "legal"],
        "blocks": {
            "logo": {"type": "logo", "external_only": False, "props": {}},
            "identity": {"type": "identity", "external_only": False, "props": {}},
            "social": {"type": "social", "external_only": False, "props": {"linkedin": True, "x": True, "website": True}},
            "cta": {"type": "cta", "external_only": True, "props": {"label": "Learn more", "url": "{{website_url}}"}},
            "legal": {"type": "divider_legal", "external_only": False, "props": {}},
        },
    }


def _starter_legal() -> dict:
    return {
        "version": 1,
        "root": ["identity", "contact", "legal"],
        "blocks": {
            "identity": {"type": "identity", "external_only": False, "props": {}},
            "contact": {"type": "contact", "external_only": False, "props": {"fields": ["email", "phone", "mobile", "office"]}},
            "legal": {"type": "divider_legal", "external_only": False, "props": {}},
        },
    }


def _starter_executive() -> dict:
    return {
        "version": 1,
        "root": ["logo", "identity", "contact", "social", "legal"],
        "blocks": {
            "logo": {"type": "logo", "external_only": False, "props": {}},
            "identity": {"type": "identity", "external_only": False, "props": {"show_photo": True}},
            "contact": {"type": "contact", "external_only": False, "props": {"fields": ["email", "phone", "mobile", "office", "company"]}},
            "social": {"type": "social", "external_only": False, "props": {"linkedin": True, "website": True}},
            "legal": {"type": "divider_legal", "external_only": False, "props": {}},
        },
    }
