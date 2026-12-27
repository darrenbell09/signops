"""Phase 5 Visual Signature Designer: fail-closed visual_json validation, compile, and merge.

Canonical document (editor_mode=visual):
  {"version": 1, "root": ["id", ...], "blocks": {id: {type, props?, external_only?}}}

Allowlisted block types only. block-html / unknown types / unsafe URLs → 422.
Compiled HTML keeps {{tokens}}; merge escapes every substituted value.
"""

from __future__ import annotations

import json
import re
from html import escape
from typing import Any
from urllib.parse import urlparse

from app.links import https_link_or_empty
from app.render import LOGO_MAX_HEIGHT, LOGO_MAX_WIDTH, hidden_dedup_marker_html

# ---- limits (S2 / size) -------------------------------------------------------
VISUAL_JSON_MAX_BYTES = 200_000
VISUAL_MAX_DEPTH = 8
VISUAL_MAX_BLOCKS = 80
ALLOWED_BLOCK_TYPES = frozenset({
    "identity", "columns", "logo", "contact", "social", "cta", "divider_legal",
})
FORBIDDEN_BLOCK_TYPES = frozenset({
    "block-html", "Html", "html", "raw_html", "RawHtml", "style", "css",
})
URL_SCHEMES = frozenset({"https", "mailto", "tel"})
# Exact merge tokens (employee + brand). Unknown {{token}} refused on save / empty at render.
MERGE_TOKENS = frozenset({
    "first_name", "last_name", "display_name", "email", "job_title", "department",
    "phone", "mobile", "linkedin_url", "x_url", "photo_url", "office", "company",
    "brand_name", "website_url", "primary_color", "accent_color", "font_stack", "logo_url",
    "cta_label", "cta_url",
})
_TOKEN_RE = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
_CONTACT_FIELDS = ("email", "phone", "mobile", "office", "company", "department", "job_title")


class VisualValidationError(ValueError):
    """Raised for fail-closed visual_json / HTML field violations (maps to HTTP 422)."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _depth(obj: Any, limit: int = VISUAL_MAX_DEPTH, current: int = 0) -> int:
    if current > limit:
        return current
    if isinstance(obj, dict):
        return max((_depth(v, limit, current + 1) for v in obj.values()), default=current)
    if isinstance(obj, list):
        return max((_depth(v, limit, current + 1) for v in obj), default=current)
    return current


def _scheme(url: str) -> str:
    compact = re.sub(r"[\x00-\x20]", "", url or "")
    return urlparse(compact).scheme.lower()


def validate_visual_url(value: str, *, allow_empty: bool = True) -> str:
    """Allow https / mailto / tel only. Pure ``{{token}}`` or scheme-prefixed strings with tokens.

    Rejects ``javascript:{{…}}``, ``data:``, attribute breakouts (``<>\"'`` / whitespace), and
    any string that merely contains ``{{`` without an allowed scheme prefix.
    """
    raw = (value or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise VisualValidationError("bad_url", "URL is required")

    # (a) Pure single merge token — e.g. {{website_url}}
    pure = _TOKEN_RE.fullmatch(raw)
    if pure:
        if pure.group(1) not in MERGE_TOKENS:
            raise VisualValidationError("unknown_token", f"Unknown merge token {{{{{pure.group(1)}}}}}")
        return raw

    # Embedded tokens (if any) must be allowlisted.
    for m in _TOKEN_RE.finditer(raw):
        if m.group(1) not in MERGE_TOKENS:
            raise VisualValidationError("unknown_token", f"Unknown merge token {{{{{m.group(1)}}}}}")

    # Attribute / tag breakouts never allowed in URL fields.
    if any(ch in raw for ch in "<>\"'") or any(ch.isspace() for ch in raw):
        raise VisualValidationError("bad_url", "URL contains forbidden characters")
    if any(ord(ch) < 32 for ch in raw):
        raise VisualValidationError("bad_url", "URL contains forbidden characters")

    # (b) Must start with an allowed scheme — never accept javascript:/data:/vbscript: even with tokens.
    lower = raw.lower()
    if lower.startswith("https://"):
        try:
            return https_link_or_empty(raw)
        except ValueError as exc:
            raise VisualValidationError("bad_url", str(exc)) from exc
    if lower.startswith("mailto:") or lower.startswith("tel:"):
        if any(ch in raw for ch in "`\\"):
            raise VisualValidationError("bad_url", "URL contains forbidden characters")
        return raw

    raise VisualValidationError(
        "bad_url",
        "URLs must use https:, mailto:, or tel: (http:, data:, javascript: refused)",
    )


def _check_tokens_in_string(value: str) -> None:
    for m in _TOKEN_RE.finditer(value or ""):
        if m.group(1) not in MERGE_TOKENS:
            raise VisualValidationError("unknown_token", f"Unknown merge token {{{{{m.group(1)}}}}}")


def parse_visual_json(raw: str | dict | None) -> dict:
    """Parse and structurally validate visual_json. Returns normalized document dict."""
    if raw is None or raw == "":
        raise VisualValidationError("visual_json_required", "visual_json is required for visual mode")
    if isinstance(raw, dict):
        doc = raw
        encoded = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
    elif isinstance(raw, str):
        if len(raw.encode("utf-8")) > VISUAL_JSON_MAX_BYTES:
            raise VisualValidationError("visual_json_too_large", "visual_json exceeds 200 KB")
        try:
            doc = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise VisualValidationError("visual_json_invalid", "visual_json must be valid JSON") from exc
        encoded = raw
    else:
        raise VisualValidationError("visual_json_invalid", "visual_json must be a JSON object")

    if not isinstance(doc, dict):
        raise VisualValidationError("visual_json_invalid", "visual_json must be a JSON object")
    if len(encoded.encode("utf-8")) > VISUAL_JSON_MAX_BYTES:
        raise VisualValidationError("visual_json_too_large", "visual_json exceeds 200 KB")
    if _depth(doc) > VISUAL_MAX_DEPTH:
        raise VisualValidationError("visual_json_too_deep", f"visual_json nesting exceeds {VISUAL_MAX_DEPTH}")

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
                ctype = child.get("type")
                if ctype == "columns":
                    raise VisualValidationError("columns_too_deep", "nested columns are not allowed")
                if ctype in FORBIDDEN_BLOCK_TYPES or ctype not in ALLOWED_BLOCK_TYPES:
                    raise VisualValidationError("unknown_block", f"Unknown block type {ctype!r}")
                _validate_block_props(ctype, child.get("props") or {}, blocks, depth=depth + 1)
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


def _e(value: str) -> str:
    return escape(value or "", quote=True)


def compile_visual_html(
    doc: dict,
    *,
    audience: str = "external",
    include_legal_html: str = "",
    legal_marker: str = "SIGNOPS-LEGAL",
    compact: bool = False,
) -> str:
    """Compile validated visual_json to Outlook-safe table HTML with {{tokens}} preserved.

    ``audience=internal`` strips blocks with external_only=true.
    ``compact`` emits a minimal contact-focused layout when a compact_html is not stored.
    """
    blocks = doc["blocks"]
    root_ids = list(doc["root"])
    if audience == "internal":
        root_ids = [i for i in root_ids if not blocks[i].get("external_only")]

    if compact:
        # Prefer a stored compact_html at the caller; this is a fallback compiler.
        parts = [
            _compile_block(bid, blocks, audience=audience, legal_html=include_legal_html,
                           legal_marker=legal_marker, compact=True)
            for bid in root_ids
            if blocks[bid]["type"] in ("identity", "contact", "divider_legal")
        ]
        body = "".join(p for p in parts if p)
        return (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            f'style="border-collapse:collapse;max-width:560px;">'
            f'<tr><td style="padding:8px 0 0 0;border-top:1px solid #EAECF0;">{body}</td></tr></table>'
        )

    rows = []
    for bid in root_ids:
        html = _compile_block(
            bid, blocks, audience=audience, legal_html=include_legal_html,
            legal_marker=legal_marker, compact=False,
        )
        if html:
            rows.append(f'<tr><td style="padding:0 0 8px 0;">{html}</td></tr>')
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="border-collapse:collapse;max-width:560px;">{"".join(rows)}</table>'
    )


def _compile_block(
    bid: str,
    blocks: dict,
    *,
    audience: str,
    legal_html: str,
    legal_marker: str,
    compact: bool,
) -> str:
    block = blocks[bid]
    if audience == "internal" and block.get("external_only"):
        return ""
    btype = block["type"]
    props = block.get("props") or {}
    font = "{{font_stack}}"
    primary = "{{primary_color}}"
    accent = "{{accent_color}}"

    if btype == "logo":
        logo = "{{logo_url}}"
        name = "{{brand_name}}"
        site = "{{website_url}}"
        img = (
            f'<img src="{logo}" alt="{name}" height="{LOGO_MAX_HEIGHT}" '
            f'style="display:block;border:0;max-width:{LOGO_MAX_WIDTH}px;'
            f'max-height:{LOGO_MAX_HEIGHT}px;width:auto;height:auto;"/>'
        )
        return (
            f'<a href="{site}" target="_blank" rel="noopener noreferrer" '
            f'style="border:0;text-decoration:none;">{img}</a>'
        )

    if btype == "identity":
        name = "{{display_name}}"
        title = "{{job_title}}"
        dept = "{{department}}"
        photo = ""
        if props.get("show_photo"):
            photo = (
                f'<td style="vertical-align:top;padding:0 14px 0 0;">'
                f'<img src="{{{{photo_url}}}}" width="72" height="72" alt="" '
                f'style="display:block;border-radius:8px;border:0;"/></td>'
            )
        details = (
            f'<div style="font-family:{font};font-size:16px;font-weight:bold;'
            f'color:{primary};padding:0 0 2px 0;">{name}</div>'
            f'<div data-collapse="job_title" style="font-family:{font};font-size:12px;'
            f'color:#101828;padding:0 0 2px 0;">{title}</div>'
            f'<div data-collapse="department" style="font-family:{font};font-size:12px;'
            f'color:#101828;padding:0 0 2px 0;">{dept}</div>'
        )
        if compact:
            return details
        return f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>{photo}<td>{details}</td></tr></table>'

    if btype == "contact":
        fields = props.get("fields") or list(_CONTACT_FIELDS)
        lines = []
        labels = {
            "email": "E", "phone": "T", "mobile": "M", "office": "Office",
            "company": "Company", "department": "Dept", "job_title": "Title",
        }
        for field in fields:
            if field not in _CONTACT_FIELDS and field != "email":
                continue
            label = labels.get(field, field)
            token = f"{{{{{field}}}}}"
            # data-collapse lets merge drop the whole line when the value is empty.
            lines.append(
                f'<span data-collapse="{field}" style="font-family:{font};font-size:12px;color:#101828;">'
                f'<span style="color:#667085;">{_e(label)}:</span> {token}'
                f'<span data-sep="1" style="color:#D0D5DD;padding:0 6px;">|</span></span>'
            )
        return "".join(lines)

    if btype == "social":
        parts = []
        if props.get("website", True):
            parts.append(f'<a data-collapse="website_url" href="{{{{website_url}}}}" style="color:{accent};text-decoration:none;font-family:{font};font-size:12px;">Website</a>')
        if props.get("linkedin", True):
            parts.append(f'<a data-collapse="linkedin_url" href="{{{{linkedin_url}}}}" style="color:{accent};text-decoration:none;font-family:{font};font-size:12px;">LinkedIn</a>')
        if props.get("x", False):
            parts.append(f'<a data-collapse="x_url" href="{{{{x_url}}}}" style="color:{accent};text-decoration:none;font-family:{font};font-size:12px;">X</a>')
        sep = f'<span style="color:#D0D5DD;padding:0 6px;">|</span>'
        return sep.join(parts)

    if btype == "cta":
        label = str(props.get("label") or "Learn more")
        url = str(props.get("url") or "{{website_url}}")
        _check_tokens_in_string(label)
        _check_tokens_in_string(url)
        # Always escape: html.escape leaves {{tokens}} intact ({/} are not special).
        href = _e(url)
        text = _e(label)
        return (
            f'<a href="{href}" '
            f'style="background:{accent};color:#ffffff;font-family:{font};font-size:12px;'
            f'font-weight:bold;text-decoration:none;padding:8px 14px;border-radius:4px;'
            f'display:inline-block;">{text}</a>'
        )

    if btype == "divider_legal":
        # Legal HTML is injected from LegalNotice at render/compile (sanitized source of truth).
        # Placement only here; body comes from include_legal_html.
        if not legal_html:
            return ""
        # external_only on the block already filtered; props.external_only_legal is informational.
        return (
            f'<div style="padding:14px 0 0 0;border-top:1px solid #EAECF0;">'
            f'<div style="font-family:{font};font-size:10px;line-height:14px;color:#667085;">'
            f"{legal_html}</div>"
            f"{hidden_dedup_marker_html(legal_marker)}</div>"
        )

    if btype == "columns":
        cols = props.get("columns") or []
        cells = []
        for col in cols:
            inner = []
            for cid in col.get("children") or []:
                piece = _compile_block(
                    cid, blocks, audience=audience, legal_html=legal_html,
                    legal_marker=legal_marker, compact=compact,
                )
                if piece:
                    inner.append(piece)
            cells.append(
                f'<td style="vertical-align:top;padding:0 12px 0 0;">{"".join(inner)}</td>'
            )
        return (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            f'style="border-collapse:collapse;"><tr>{"".join(cells)}</tr></table>'
        )
    return ""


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
    used: set[str] = set()

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        used.add(name)
        if name not in MERGE_TOKENS:
            if unknown == "refuse":
                raise VisualValidationError("unknown_token", f"Unknown merge token {{{{{name}}}}}")
            return ""
        raw = values.get(name, "")
        if raw is None or str(raw).strip() == "":
            if name not in ("primary_color", "accent_color", "font_stack", "brand_name"):
                missing.append(name)
            return ""
        val = str(raw)
        # URLs in href/src are validated by the caller before putting into values;
        # still escape for attribute safety.
        if name.endswith("_url") or name in ("logo_url", "photo_url", "website_url", "cta_url"):
            try:
                if val.startswith("mailto:") or val.startswith("tel:"):
                    if any(ch in val for ch in "\"'<>`\\"):
                        missing.append(name)
                        return ""
                elif val:
                    val = https_link_or_empty(val)
            except ValueError:
                missing.append(name)
                return ""
        return escape(val, quote=True)

    out = _TOKEN_RE.sub(repl, html or "")
    # Collapse empty contact/social items: remove elements whose data-collapse field is empty.
    for field in list(MERGE_TOKENS):
        if values.get(field, "").strip():
            continue
        # Remove spans/anchors marked data-collapse="<field>" … </span|a>
        out = re.sub(
            rf'<([a-z]+)\b[^>]*\bdata-collapse="{re.escape(field)}"[^>]*>.*?</\1>',
            "",
            out,
            flags=re.I | re.S,
        )
        # Remove empty photo img when photo_url missing
        if field == "photo_url":
            out = re.sub(r'<img\b[^>]*\bsrc=""[^>]*/?>', "", out, flags=re.I)
        if field == "logo_url":
            out = re.sub(r'<a\b[^>]*>\s*<img\b[^>]*\bsrc=""[^>]*/?>\s*</a>', "", out, flags=re.I)
            out = re.sub(r'<img\b[^>]*\bsrc=""[^>]*/?>', "", out, flags=re.I)

    # Drop orphan separators left at ends / doubles
    out = re.sub(
        r'(?:<span data-sep="1"[^>]*>\|</span>\s*)+(?=</)|'
        r'(?<=^)\s*(?:<span data-sep="1"[^>]*>\|</span>\s*)+',
        "",
        out,
    )
    out = re.sub(r'(?:<span[^>]*>\|</span>\s*){2,}', '<span style="color:#D0D5DD;padding:0 6px;">|</span>', out)
    # Clean leading/trailing | separators still present
    out = re.sub(r'(>)(?:\s*<span[^>]*data-sep="1"[^>]*>\|</span>)+', r"\1", out)
    out = re.sub(r'(?:<span[^>]*data-sep="1"[^>]*>\|</span>\s*)+(</)', r"\1", out)
    # Empty hrefs
    out = re.sub(r'\shref=""', "", out)
    return out, sorted(set(missing))


def merge_values_from_context(ctx, *, cta_label: str = "", cta_url: str = "") -> dict[str, str]:
    """Build the merge map from a RenderContext-like object (exact DB/brand field names)."""
    display = " ".join(p for p in [ctx.first_name, ctx.last_name] if p).strip() or getattr(ctx, "email", "")
    return {
        "first_name": ctx.first_name or "",
        "last_name": ctx.last_name or "",
        "display_name": display,
        "email": ctx.email or "",
        "job_title": ctx.job_title or "",
        "department": ctx.department or "",
        "phone": ctx.phone or "",
        "mobile": ctx.mobile or "",
        "linkedin_url": ctx.linkedin_url or "",
        "x_url": ctx.x_url or "",
        "photo_url": ctx.photo_url or "",
        "office": getattr(ctx, "office", "") or "",
        "company": getattr(ctx, "company", "") or "",
        "brand_name": ctx.org_name or "",
        "website_url": ctx.website_url or "",
        "primary_color": ctx.primary_color or "",
        "accent_color": ctx.accent_color or "",
        "font_stack": ctx.font_stack or "",
        "logo_url": ctx.logo_url or "",
        "cta_label": cta_label or ctx.cta_label or "",
        "cta_url": cta_url or ctx.cta_url or "",
    }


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
    return parse_visual_json(doc)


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
