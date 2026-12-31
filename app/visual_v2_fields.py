"""Field-level rules for schema-2 visual documents."""

from __future__ import annotations

import math
import re
from typing import Any
from urllib.parse import urlsplit

from app.links import https_link_or_empty
from app.visual_rules import _TOKEN_RE, VisualValidationError, _check_tokens_in_string

LINK_TOKENS = frozenset({"website_url", "linkedin_url", "x_url", "cta_url"})
IMAGE_TOKENS = frozenset({"logo_url", "photo_url"})
BRAND_COLORS = frozenset({"primary", "accent", "ink", "muted"})
CONTACT_FIELDS = (
    "email", "phone", "mobile", "website_url", "office", "company", "department", "job_title",
)
ASSET_PATH = re.compile(r"/assets/([0-9]{1,12})/([A-Za-z0-9_][A-Za-z0-9._-]{0,250})")
_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_HEX = re.compile(r"#[0-9A-Fa-f]{6}")


def invalid(message: str) -> VisualValidationError:
    return VisualValidationError("visual_json_invalid", message)


def as_dict(value: Any, label: str) -> dict:
    if not isinstance(value, dict):
        raise invalid(f"{label} must be an object")
    return value


def as_str(value: Any, fallback: str = "") -> str:
    return value if isinstance(value, str) else fallback


def choice(value: Any, allowed, default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def number(value: Any, lo: float, hi: float, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    return max(lo, min(hi, value))


def integer(value: Any, lo: int, hi: int, default: int) -> int:
    return int(math.floor(number(value, lo, hi, default) + 0.5))


def hex_or_empty(value: Any) -> str:
    return value if isinstance(value, str) and _HEX.fullmatch(value) else ""


def safe_id(value: Any, fallback: str) -> str:
    raw = as_str(value).strip() or fallback
    if not _ID.fullmatch(raw):
        raise invalid("block ids must be short safe strings")
    return raw


def text(value: Any, fallback: str = "") -> str:
    out = as_str(value, fallback)
    _check_tokens_in_string(out)
    return out


def ref_id(value: Any, label: str) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}", value):
        return int(value)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 10**12:
        raise invalid(f"invalid {label}")
    return value


def _https(raw: str, tokens: frozenset[str]) -> str:
    """An https URL with a fixed host, or one whole ``{{token}}`` from ``tokens``."""
    pure = _TOKEN_RE.fullmatch(raw)
    if pure:
        _check_tokens_in_string(raw)
        if pure.group(1) not in tokens:
            raise VisualValidationError("bad_url", f"{raw} is not a link field")
        return "{{" + pure.group(1) + "}}"
    _check_tokens_in_string(raw)
    try:
        url = https_link_or_empty(raw)
    except ValueError as exc:
        raise VisualValidationError("bad_url", f"Link {exc}") from exc
    if not url.lower().startswith("https://"):
        raise VisualValidationError("bad_url", "Links must start with https://")
    host = urlsplit(url).netloc
    if "{" in host or "}" in host:
        raise VisualValidationError("bad_url", "Merge fields are not allowed in a link's host name")
    if "%" in host or "\\" in host:
        raise VisualValidationError("bad_url", "Link host name contains forbidden characters")
    return url


def check_href(value: Any) -> str:
    raw = as_str(value).strip()
    return _https(raw, LINK_TOKENS) if raw else ""


def check_fixed_href(value: Any) -> str:
    raw = as_str(value).strip()
    if raw and "{{" in raw:
        raise VisualValidationError("bad_url", "A fixed social link must be a plain https:// URL")
    return _https(raw, frozenset()) if raw else ""


def check_src(value: Any) -> str:
    raw = as_str(value).strip()
    if not raw:
        return ""
    if raw.startswith("/"):
        if not ASSET_PATH.fullmatch(raw) or ".." in raw:
            raise VisualValidationError("bad_url", "Image path must be an uploaded /assets/ file")
        return raw
    url = _https(raw, IMAGE_TOKENS)
    if "{{" in url and not _TOKEN_RE.fullmatch(url):
        raise VisualValidationError("bad_url", "Merge fields are not allowed inside an image URL")
    return url


def default_style() -> dict:
    return {
        "color": "ink", "font": "brand", "fontSize": 13, "fontWeight": 400,
        "lineHeight": 1.4, "letterSpacing": 0, "align": "left", "bold": False,
        "paddingY": 2, "link": "",
    }


def brand_or_hex_color(value: Any, default: str = "ink") -> str:
    """Brand kit key, or a validated custom ``#RRGGBB`` (designer custom colour picker)."""
    if isinstance(value, str) and value in BRAND_COLORS:
        return value
    custom = hex_or_empty(value)
    return custom if custom else default


def parse_style(value: Any) -> dict:
    if value is None:
        return default_style()
    raw = as_dict(value, "style")
    weight = integer(raw.get("fontWeight"), 400, 700, 700 if raw.get("bold") is True else 400)
    return {
        "color": brand_or_hex_color(raw.get("color"), "ink"),
        "font": choice(raw.get("font"), ("brand", "arial", "georgia"), "brand"),
        "fontSize": integer(raw.get("fontSize"), 10, 28, 13),
        "fontWeight": weight,
        "lineHeight": round(number(raw.get("lineHeight"), 1.0, 2.0, 1.4), 2),
        "letterSpacing": round(number(raw.get("letterSpacing"), -1.0, 4.0, 0), 2),
        "align": choice(raw.get("align"), ("left", "center", "right"), "left"),
        "bold": weight >= 600,
        "paddingY": integer(raw.get("paddingY"), 0, 24, 2),
        "link": check_href(raw.get("link")),
    }


def parse_spacing(value: Any, padding: int = 0) -> dict:
    raw = {} if value is None else as_dict(value, "spacing")
    return {
        "padding": integer(raw.get("padding"), 0, 32, padding),
        "margin": integer(raw.get("margin"), 0, 32, 0),
    }


def parse_visibility(value: Any) -> dict:
    raw = {} if value is None else as_dict(value, "visibility")
    return {
        "hideOnReply": raw.get("hideOnReply") is True,
        "hideOnMobile": raw.get("hideOnMobile") is True,
    }


def audience_flag(raw: dict) -> dict:
    flag = raw.get("external_only")
    if flag is None or flag is False:
        return {}
    if flag is not True:
        raise invalid("external_only must be a boolean")
    return {"external_only": True}


def parse_box(raw: dict) -> dict:
    return {
        "valign": choice(raw.get("valign"), ("top", "middle", "bottom"), "top"),
        "spacing": parse_spacing(raw.get("spacing")),
        "background": hex_or_empty(raw.get("background")),
        "borderWidth": integer(raw.get("borderWidth"), 0, 4, 0),
        "borderColor": hex_or_empty(raw.get("borderColor")),
    }
