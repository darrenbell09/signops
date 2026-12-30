"""Sanitize and validate rendered signature HTML before it is pushed to a mailbox.

Allowlist-based: only simple email-safe tags and attributes survive, scripts/styles/
embeds are dropped with their content, links must be https/mailto/tel (http links are
rejected by default, or kept and flagged when GMAIL_BLOCK_HTTP_LINKS=false), and images must load over https. The output is deterministic, so it
can be hashed and compared for idempotent pushes.

Errors block the push for that user; warnings are shown in the preview only.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlparse

from app.dark_mode import filter_so_classes, meta_is_color_scheme, sanitize_dark_mode_css

GMAIL_SIGNATURE_MAX_CHARS = 10_000  # Gmail Help: "up to 10,000 characters"

ALLOWED_TAGS = {
    "a", "b", "br", "div", "em", "font", "hr", "i", "img", "meta", "p", "small", "span",
    "strong", "style", "table", "tbody", "td", "th", "thead", "tr", "u",
}
VOID_TAGS = {"br", "hr", "img", "meta"}
DROP_WITH_CONTENT = {
    "script", "iframe", "object", "embed", "noscript", "template", "svg", "math",
    "head", "title", "textarea", "select", "form", "button", "input", "frame", "frameset",
    "applet", "base", "link",
}
GLOBAL_ATTRS = {
    "style", "title", "align", "valign", "width", "height", "border", "cellpadding",
    "cellspacing", "role", "colspan", "rowspan", "bgcolor", "dir", "hidden", "class",
}
TAG_ATTRS = {
    "a": {"href", "target", "rel"},
    "img": {"src", "alt"},
    "font": {"color", "face", "size"},
    "meta": {"name", "content"},
    "style": {"type"},
}
# Template bodies only: merge_tokens uses these to drop empty fields. Sent HTML never has them.
_MERGE_ATTRS = {"data-collapse", "data-sep"}
_MERGE_TAGS = {"a", "span", "table", "tr", "td"}
_SAFE_A_TARGETS = {"_blank", "_self"}
_SAFE_A_REL = {"noopener", "noreferrer", "nofollow"}
LINK_SCHEMES = {"https", "mailto", "tel"}
# Anything that can load a resource, run script, hide text from the filter (CSS escapes,
# comments) or overlay the message is rejected; the whole style attribute is dropped.
UNSAFE_STYLE = re.compile(
    r"\\|/\*|expression|url\s*\(|image-set|image\s*\(|cross-fade|javascript:|vbscript:"
    r"|@import|behavior|-moz-binding|position\s*:\s*(fixed|absolute|sticky)|[<>]",
    re.I,
)


@dataclass
class SanitizeResult:
    html: str
    errors: list[str] = field(default_factory=list)  # block the push for this user
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class _Sanitizer(HTMLParser):
    def __init__(self, block_http_links: bool = False, keep_merge_attrs: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.keep_merge_attrs = keep_merge_attrs
        self.block_http_links = block_http_links
        self.out: list[str] = []
        self.stack: list[str] = []
        self.drop_depth = 0
        self.drop_tag = ""
        self.errors: set[str] = set()
        self.warnings: set[str] = set()
        self._style_buf: list[str] | None = None

    # -- tags -----------------------------------------------------------
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self._style_buf is not None:
            # Nested tags inside <style> are refused; keep collecting text only.
            return
        if self.drop_depth:
            if tag == self.drop_tag:
                self.drop_depth += 1
            return
        if tag in DROP_WITH_CONTENT:
            self.warnings.add(f"removed_{tag}")
            # Void / self-closing-ish drop tags must not open a drop_depth region: there is no
            # matching end tag, and a later </script> would otherwise clear an unrelated drop.
            if tag not in VOID_TAGS and tag not in {"base", "link", "input", "embed", "frame"}:
                self.drop_tag, self.drop_depth = tag, 1
            return
        if tag == "style":
            # Capture the body; only an allowlisted dark-mode CSS block is re-emitted on </style>.
            type_ok = True
            for name, value in attrs:
                if name.lower() == "type" and (value or "").strip().lower() not in ("", "text/css"):
                    type_ok = False
                    break
            if not type_ok:
                self.warnings.add("removed_style")
                self.drop_tag, self.drop_depth = "style", 1
                return
            self._style_buf = []
            return
        if tag == "meta":
            name = content = ""
            for attr_name, value in attrs:
                key = attr_name.lower()
                if key == "name":
                    name = (value or "").strip()
                elif key == "content":
                    content = (value or "").strip()
            if meta_is_color_scheme(name, content):
                self.out.append(
                    f'<meta name="{escape(name.lower(), quote=True)}" '
                    f'content="{escape(content.lower(), quote=True)}">'
                )
            else:
                self.warnings.add("removed_meta")
            return
        if tag not in ALLOWED_TAGS:
            self.warnings.add(f"removed_tag_{tag}"[:64])
            return  # unwrap: keep the text content
        parts = [tag]
        seen: set[str] = set()
        for name, value in attrs:
            name = name.lower()
            if name in seen:
                continue  # keep only the first of duplicate attributes (stable output/hash)
            seen.add(name)
            clean = self._attr(tag, name, value)
            if clean is not None:
                parts.append(f'{clean[0]}="{escape(clean[1], quote=True)}"')
        self.out.append("<" + " ".join(parts) + ">")
        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        # Self-closing form of a DROP_WITH_CONTENT tag (e.g. <script/>) must not leave drop_depth
        # stuck open, or trailing signature HTML is discarded.
        tag_l = tag.lower()
        was_dropping = self.drop_depth
        drop_tag = self.drop_tag
        self.handle_starttag(tag, attrs)
        if self.drop_depth > was_dropping and self.drop_tag == tag_l:
            self.drop_depth = was_dropping
            if was_dropping == 0:
                self.drop_tag = ""
            else:
                self.drop_tag = drop_tag
            return
        if tag_l not in VOID_TAGS and self.stack and self.stack[-1] == tag_l and not self.drop_depth:
            self.handle_endtag(tag_l)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self._style_buf is not None and tag == "style":
            css = sanitize_dark_mode_css("".join(self._style_buf))
            self._style_buf = None
            if css:
                self.out.append(f'<style type="text/css">{css}</style>')
            else:
                self.warnings.add("removed_style")
            return
        if self._style_buf is not None:
            return
        if self.drop_depth:
            if tag == self.drop_tag:
                self.drop_depth -= 1
            return
        if tag not in ALLOWED_TAGS or tag in VOID_TAGS or tag not in self.stack:
            return
        while self.stack:
            open_tag = self.stack.pop()
            self.out.append(f"</{open_tag}>")
            if open_tag == tag:
                break

    def handle_data(self, data):
        if self._style_buf is not None:
            self._style_buf.append(data)
            return
        if not self.drop_depth:
            self.out.append(escape(data, quote=False))

    def handle_comment(self, data):
        pass  # comments dropped (conditional comments can carry markup)

    def handle_decl(self, decl):
        pass

    def handle_pi(self, data):
        pass

    def unknown_decl(self, data):
        pass

    # -- attributes ------------------------------------------------------
    def _attr(self, tag: str, name: str, value: str | None) -> tuple[str, str] | None:
        if name.startswith("on"):
            self.warnings.add("removed_event_handler")
            return None
        merge_attr = self.keep_merge_attrs and name in _MERGE_ATTRS and tag in _MERGE_TAGS
        if not merge_attr and name not in GLOBAL_ATTRS and name not in TAG_ATTRS.get(tag, set()):
            return None
        value = (value or "").strip()
        if name == "hidden":
            return name, "hidden"
        if name == "class":
            cleaned = filter_so_classes(value)
            if cleaned is None:
                self.warnings.add("removed_unsafe_attr")
                return None
            return name, cleaned
        if name == "style" and UNSAFE_STYLE.search(value):
            self.warnings.add("removed_unsafe_style")
            return None
        if name == "target":
            lowered = value.lower()
            if lowered not in _SAFE_A_TARGETS:
                self.warnings.add("removed_unsafe_link")
                return None
            return name, lowered
        if name == "rel":
            tokens = {t.lower() for t in value.split() if t}
            if not tokens or not tokens <= _SAFE_A_REL:
                self.warnings.add("removed_unsafe_link")
                return None
            return name, " ".join(sorted(tokens))
        if name == "data-collapse":
            # Merge-token field names only (e.g. linkedin_url or phone,mobile); refuse anything else.
            if not re.fullmatch(r"[a-z_][a-z0-9_]{0,63}(?:,[a-z_][a-z0-9_]{0,63}){0,15}", value):
                self.warnings.add("removed_unsafe_attr")
                return None
            return name, value
        if name == "data-sep":
            if value != "1":
                self.warnings.add("removed_unsafe_attr")
                return None
            return name, value
        if name == "href":
            scheme = _scheme(value)
            if scheme == "http":
                if self.block_http_links:
                    # Drop the href so Copy HTML / export / push never emit http:// links.
                    self.errors.add("http_link_not_allowed")
                    return None
                self.warnings.add("http_link")
                return name, value
            if scheme not in LINK_SCHEMES:
                self.warnings.add("removed_unsafe_link")
                return None
        if name == "src":
            if _scheme(value) != "https" or not urlparse(value).hostname:
                self.errors.add("image_not_https")
                return None
        return name, value

    def result(self) -> str:
        if self._style_buf is not None:
            # Unclosed <style>: drop it (never emit partial CSS).
            self._style_buf = None
            self.warnings.add("removed_style")
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def _scheme(url: str) -> str:
    # Browsers ignore control characters and whitespace inside a scheme.
    compact = re.sub(r"[\x00-\x20]", "", url)
    return urlparse(compact).scheme.lower()


# Phase 5: template bodies store {{merge_tokens}} in href/src before employee merge.
_MERGE_TOKEN_ATTR = re.compile(r"^\{\{\s*[a-z_][a-z0-9_]*\s*\}\}$")
_MERGE_TOKEN_ANY = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
# Safe placeholders used only during sanitization of tokenized template HTML.
_TOKEN_HTTPS = "https://signops.invalid/merge-token"
_TOKEN_MAILTO = "mailto:merge-token@signops.invalid"


def _protect_merge_tokens(html: str) -> tuple[str, list[str]]:
    """Replace {{token}} attribute values with safe https/mailto placeholders for sanitization."""
    saved: list[str] = []

    def repl_href_src(match: re.Match[str]) -> str:
        attr, quote, value = match.group(1), match.group(2), match.group(3)
        if not _MERGE_TOKEN_ANY.search(value):
            return match.group(0)
        # Pure token or token-only value → placeholder by scheme intent.
        token_name = ""
        m = _MERGE_TOKEN_ATTR.match(value.strip())
        if m:
            token_name = value.strip()
        else:
            # Mixed text with tokens: still protect whole value.
            token_name = value
        idx = len(saved)
        saved.append(value)
        placeholder = _TOKEN_MAILTO if "email" in token_name else _TOKEN_HTTPS
        return f"{attr}={quote}{placeholder}#t{idx}{quote}"

    protected = re.sub(
        r'\b(href|src)=(["\'])(.*?)\2',
        repl_href_src,
        html or "",
        flags=re.I | re.S,
    )
    return protected, saved


def _restore_merge_tokens(html: str, saved: list[str]) -> str:
    out = html or ""
    for idx, original in enumerate(saved):
        out = out.replace(f"{_TOKEN_HTTPS}#t{idx}", original)
        out = out.replace(f"{_TOKEN_MAILTO}#t{idx}", original)
    return out


def sanitize_signature(
    html: str,
    max_chars: int = GMAIL_SIGNATURE_MAX_CHARS,
    *,
    block_http_links: bool = True,
    hard_limit: int = GMAIL_SIGNATURE_MAX_CHARS,
    allow_merge_tokens: bool = False,
) -> SanitizeResult:
    """``hard_limit`` is the client's own ceiling (Gmail 10,000 by default; the Outlook add-in
    passes 30,000); ``max_chars`` can only make it stricter.

    ``allow_merge_tokens``: when True, ``{{token}}`` values in href/src are preserved through
    sanitization (Phase 5 template html_body / compact_html). After employee merge, call again
    with allow_merge_tokens=False.
    """
    saved: list[str] = []
    source = html or ""
    if allow_merge_tokens:
        source, saved = _protect_merge_tokens(source)
    parser = _Sanitizer(block_http_links=block_http_links, keep_merge_attrs=allow_merge_tokens)
    parser.feed(source)
    parser.close()
    clean = parser.result().strip()
    if saved:
        clean = _restore_merge_tokens(clean, saved)
    errors = set(parser.errors)
    limit = min(max_chars, hard_limit)
    if not clean:
        errors.add("empty_signature")
    if len(clean) > limit:
        errors.add("signature_too_large")
    return SanitizeResult(html=clean, errors=sorted(errors), warnings=sorted(parser.warnings))


def normalize_for_compare(html: str) -> str:
    """Canonical form used to decide 'unchanged': sanitized, whitespace between tags collapsed."""
    parser = _Sanitizer()
    parser.feed(html or "")
    parser.close()
    text = parser.result()
    text = re.sub(r">\s+<", "><", text)
    return re.sub(r"\s+", " ", text).strip()


def content_hash(html: str) -> str:
    return hashlib.sha256((html or "").encode("utf-8")).hexdigest()


def signature_diff(current: str, desired: str, max_lines: int = 300) -> list[str]:
    """Unified diff with one tag per line, for the admin preview only (never logged)."""

    def lines(html: str) -> list[str]:
        return [ln for ln in re.sub(r">", ">\n", html or "").split("\n") if ln.strip()]

    diff = list(
        difflib.unified_diff(lines(current), lines(desired), "current", "new", n=1, lineterm="")
    )
    if len(diff) > max_lines:
        diff = diff[:max_lines] + [f"... ({len(diff) - max_lines} more lines)"]
    return diff
