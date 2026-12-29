"""Advisory deliverability checks for signature HTML (Phase 5).

Purely local and deterministic: zero outbound network calls. Never blocks save —
preview endpoints attach ``deliverability_warnings`` for IT to review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlsplit

from app.links import https_link_or_empty
from app.logo_darkmode import png_dark_on_transparent

GMAIL_SIGNATURE_WARN_BYTES = 10_000
MAX_HTTPS_LINKS_WARN = 5

URL_SHORTENERS = frozenset({
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "goo.gl",
    "ow.ly",
    "rebrand.ly",
    "shorturl.at",
    "cutt.ly",
    "is.gd",
})

# Visible text that looks like a host or URL (phishing-filter bait).
_LOOKS_LIKE_URL = re.compile(
    r"(?i)^\s*(?:https?://)?(?:www\.)?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\s*/?\s*$"
)


@dataclass(frozen=True)
class DeliverabilityWarning:
    code: str
    severity: str  # "warn" only for now (advisory)
    message: str

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "message": self.message}


def _host(url: str) -> str | None:
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    return host or None


def _registrable_base(host: str | None) -> str | None:
    """Best-effort eTLD+1 approximation (last two labels). Enough for advisory checks."""
    if not host:
        return None
    labels = [p for p in host.lower().split(".") if p]
    if len(labels) < 2:
        return host.lower()
    return ".".join(labels[-2:])


def _org_allowed_bases(website_url: str | None, internal_domains: list[str] | None) -> set[str]:
    bases: set[str] = set()
    if website_url:
        try:
            host = _host(https_link_or_empty(website_url))
        except ValueError:
            host = _host(website_url or "")
        base = _registrable_base(host)
        if base:
            bases.add(base)
    for domain in internal_domains or []:
        d = (domain or "").strip().lower().rstrip(".")
        if not d:
            continue
        base = _registrable_base(d)
        if base:
            bases.add(base)
        bases.add(d)
    return bases


class _HtmlScan(HTMLParser):
    """Collect https links, img hosts, and visible-text vs href mismatches."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.https_hrefs: list[str] = []
        self.img_srcs: list[str] = []
        self._a_stack: list[tuple[str | None, list[str]]] = []  # (href, text parts)
        self.mismatches: list[tuple[str, str]] = []  # (visible, href)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attrs_d = {((n or "").lower()): (v or "") for n, v in attrs}
        if tag == "a":
            href = (attrs_d.get("href") or "").strip()
            self._a_stack.append((href, []))
            scheme = urlsplit(href).scheme.lower() if href else ""
            if scheme == "https":
                self.https_hrefs.append(href)
        elif tag == "img":
            src = (attrs_d.get("src") or "").strip()
            if src:
                self.img_srcs.append(src)

    def handle_endtag(self, tag):
        if tag.lower() != "a" or not self._a_stack:
            return
        href, parts = self._a_stack.pop()
        visible = " ".join("".join(parts).split()).strip()
        if not href or not visible:
            return
        if not _LOOKS_LIKE_URL.match(visible):
            return
        # Normalize visible to a host.
        vis = visible.strip()
        if "://" not in vis:
            vis = "https://" + vis.lstrip("/")
        vis_host = _host(vis)
        href_host = _host(href)
        if vis_host and href_host and vis_host != href_host:
            self.mismatches.append((visible, href))

    def handle_data(self, data):
        if self._a_stack:
            self._a_stack[-1][1].append(data)


def html_img_srcs(html: str) -> list[str]:
    """``img src`` values from signature HTML. Empty on parse failure."""
    scanner = _HtmlScan()
    try:
        scanner.feed(html if isinstance(html, str) else "")
        scanner.close()
    except Exception:
        return []
    return list(scanner.img_srcs)


def _dark_logo_warning(local_images: dict[str, bytes] | None, img_srcs: list[str]) -> DeliverabilityWarning | None:
    """Warn when a locally stored PNG is dark ink on a transparent canvas.

    ``local_images`` maps an ``img src`` already present in the HTML to bytes
    SignOps read from disk. Remote URLs are ignored here and never fetched.
    """
    if not local_images:
        return None
    for src in img_srcs:
        blob = local_images.get(src)
        if not blob:
            continue
        try:
            flagged = png_dark_on_transparent(blob)
        except Exception:
            continue
        if flagged:
            return DeliverabilityWarning(
                code="dark_logo_dark_mode",
                severity="warn",
                message=(
                    "A locally stored image is dark on a transparent background and may "
                    "disappear when mail clients render in dark mode. Add a thin light "
                    "or white outline, or place the image on a solid light background."
                ),
            )
    return None


def check_deliverability(
    html: str,
    *,
    website_url: str | None = None,
    internal_domains: list[str] | None = None,
    compact_reply_enabled: bool = False,
    local_images: dict[str, bytes] | None = None,
) -> list[dict]:
    """Return advisory warnings for compiled/merged signature HTML. Never raises for content."""
    warnings: list[DeliverabilityWarning] = []
    text = html if isinstance(html, str) else ""

    # 1. HTML size (Gmail 10k / spam bloat)
    size = len(text.encode("utf-8"))
    if size > GMAIL_SIGNATURE_WARN_BYTES:
        warnings.append(DeliverabilityWarning(
            code="html_too_large",
            severity="warn",
            message=(
                f"Compiled signature is {size:,} bytes (over the {GMAIL_SIGNATURE_WARN_BYTES:,}-byte "
                "Gmail signature limit). Large HTML can hurt deliverability and may be truncated."
            ),
        ))

    scanner = _HtmlScan()
    try:
        scanner.feed(text)
        scanner.close()
    except Exception:
        # Malformed HTML still yields size/other checks; skip structural ones.
        return [w.as_dict() for w in warnings]

    # 2. Link count (https only; mailto/tel excluded)
    https_count = len(scanner.https_hrefs)
    if https_count > MAX_HTTPS_LINKS_WARN:
        warnings.append(DeliverabilityWarning(
            code="too_many_links",
            severity="warn",
            message=(
                f"Template has {https_count} https links (advisory limit is "
                f"{MAX_HTTPS_LINKS_WARN}). Many links can look spammy to filters."
            ),
        ))

    # 3. URL shorteners
    shortener_hits: list[str] = []
    for href in scanner.https_hrefs:
        host = _host(href)
        if host and (host in URL_SHORTENERS or any(host.endswith("." + s) for s in URL_SHORTENERS)):
            shortener_hits.append(host)
    if shortener_hits:
        unique = ", ".join(sorted(set(shortener_hits)))
        warnings.append(DeliverabilityWarning(
            code="url_shortener",
            severity="warn",
            message=(
                f"Link host looks like a URL shortener ({unique}). Shorteners are a common "
                "spam and phishing signal — prefer full https links on your own domain."
            ),
        ))

    # 4. Visible URL mismatch
    if scanner.mismatches:
        sample = scanner.mismatches[0]
        warnings.append(DeliverabilityWarning(
            code="visible_url_mismatch",
            severity="warn",
            message=(
                f"An anchor's visible text looks like a URL ({sample[0]!r}) but the href host "
                "differs. Filters treat this as a phishing pattern — match the label to the real link."
            ),
        ))

    # 5. Off-domain image hosting
    allowed = _org_allowed_bases(website_url, internal_domains)
    off_hosts: set[str] = set()
    for src in scanner.img_srcs:
        if not src.lower().startswith("https://"):
            continue
        host = _host(src)
        if not host:
            continue
        base = _registrable_base(host)
        if allowed and base and base not in allowed and host not in allowed:
            # Also allow exact subdomain of an allowed base
            if not any(host == b or host.endswith("." + b) for b in allowed):
                off_hosts.add(host)
    if off_hosts:
        hosts = ", ".join(sorted(off_hosts)[:5])
        warnings.append(DeliverabilityWarning(
            code="off_domain_image",
            severity="warn",
            message=(
                f"Image host(s) {hosts} do not match your organization website or internal "
                "domains. Prefer hosting signature assets on a subdomain of your sending domain "
                "(for example sig.example.com)."
            ),
        ))

    # 6. Image-heavy replies without compact
    if scanner.img_srcs and not compact_reply_enabled:
        warnings.append(DeliverabilityWarning(
            code="images_without_compact",
            severity="warn",
            message=(
                "This template includes images but compact reply/forward signatures are off. "
                "Enable compact replies so reply threads stay small and image-light."
            ),
        ))

    # 7. Dark logo on transparency (local PNG bytes only; never fetches remote URLs)
    dark = _dark_logo_warning(local_images, scanner.img_srcs)
    if dark is not None:
        warnings.append(dark)

    return [w.as_dict() for w in warnings]
