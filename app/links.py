"""The one link rule for org website, template CTA and person LinkedIn/X/photo links.

A link is empty (no link) or a plain https:// URL with a host name. The same rule is applied when
a link is saved (API, console, CSV import: anything else is refused) and when a signature is
rendered (app.render._https: anything else is left out). Rendering still matters for values saved
before the rule existed or before it was tightened.
"""

from __future__ import annotations

import unicodedata
from urllib.parse import urlsplit

MAX_LINK_LENGTH = 500  # the link columns are String(500)
LINK_ERROR = "must be an https:// link with a host name (for example https://www.example.com), or empty"

# Characters never accepted anywhere in a saved link: quotes and angle brackets (attribute and
# tag breakouts), backtick, and backslash (browsers treat it like "/", which hides the real host).
_FORBIDDEN = set("\"'<>`\\")


def _bad_char(ch: str) -> bool:
    # DEL and the C0/C1 control characters are category Cc; invisible format characters (zero-width
    # space and joiners, bidi overrides such as RLO, BOM, soft hyphen) are Cf and can disguise a
    # host (https://pay\u200bpal.com). isspace() covers Unicode spaces too.
    return ch in _FORBIDDEN or ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf")


def https_link_or_empty(value: str) -> str:
    """Return the value without surrounding spaces, tabs or line breaks (copy-paste), or raise
    ValueError(LINK_ERROR). Any other control or space character, anywhere, is refused."""
    value = (value or "").strip(" \t\r\n")
    if not value:
        return ""
    if len(value) > MAX_LINK_LENGTH:
        raise ValueError(f"must be at most {MAX_LINK_LENGTH} characters")
    if any(_bad_char(ch) for ch in value):
        raise ValueError(LINK_ERROR)
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port  # raises ValueError for a port that is not a number up to 65535
    except ValueError:
        raise ValueError(LINK_ERROR) from None
    if parts.scheme.lower() != "https" or not host or port == 0:  # ports are 1-65535
        raise ValueError(LINK_ERROR)
    if "@" in parts.netloc:  # userinfo (https://user@host, https://good.example@evil.example)
        raise ValueError(LINK_ERROR)
    return value


def is_valid_link(value: str) -> bool:
    try:
        https_link_or_empty(value)
    except ValueError:
        return False
    return True
