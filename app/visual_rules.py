"""Shared limits, merge tokens and URL rules for visual documents."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from app.links import https_link_or_empty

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
