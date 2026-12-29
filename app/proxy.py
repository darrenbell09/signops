"""Trust forwarded client address and scheme only from a configured proxy.

SIGNOPS_TRUSTED_PROXIES is a comma-separated list of proxy addresses or CIDRs.
Empty means forwarded headers are ignored. A client that is not the proxy cannot
choose its own rate-limit address or mark a plain HTTP request as HTTPS.
"""

from __future__ import annotations

import ipaddress

from fastapi import Request

from app.config import get_settings


def _entries() -> list[str]:
    raw = get_settings().signops_trusted_proxies or ""
    return [part.strip() for part in raw.split(",") if part.strip()]


def _peer(request: Request) -> str:
    return request.client.host if request.client else ""


def _matches(host: str, entry: str) -> bool:
    if host == entry:
        return True
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    try:
        network = ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return False
    return address in network


def peer_is_trusted(request: Request) -> bool:
    host = _peer(request)
    return bool(host) and any(_matches(host, entry) for entry in _entries())


def _clean_ip(value: str) -> str:
    host = value.strip()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 0 else host
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


def _trusted_hops() -> int:
    try:
        hops = int(get_settings().signops_trusted_proxy_hops)
    except (TypeError, ValueError):
        return 1
    return hops if hops >= 1 else 1


def client_ip(request: Request) -> str:
    """Rate-limit address. Forwarded only when the direct peer is a trusted proxy."""
    peer = _peer(request) or "unknown"
    if not peer_is_trusted(request):
        return peer
    forwarded = request.headers.get("x-forwarded-for", "")
    hops = [_clean_ip(part) for part in forwarded.split(",") if part.strip()]
    if not hops:
        return peer
    needed = _trusted_hops()
    if needed > 1:
        if len(hops) >= needed:
            return hops[-needed]
        return hops[-1]
    for hop in reversed(hops):
        if not any(_matches(hop, entry) for entry in _entries()):
            return hop
    return peer


def external_scheme(request: Request) -> str:
    """https or http as the browser used it. X-Forwarded-Proto counts only from a trusted proxy."""
    if peer_is_trusted(request):
        proto = request.headers.get("x-forwarded-proto", "").split(",")[-1].strip().lower()
        if proto in {"http", "https"}:
            return proto
    scheme = (request.url.scheme or "http").lower()
    return scheme if scheme in {"http", "https"} else "http"


def cookie_secure(request: Request) -> bool:
    if external_scheme(request) == "https":
        return True
    # TLS often ends at the platform proxy, so the app itself sees HTTP.
    # An https public address still means the browser used HTTPS.
    return get_settings().public_base_url.strip().lower().startswith("https://")
