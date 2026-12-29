"""Host header allowlist (DNS-rebinding protection).

Same idea as Starlette's TrustedHostMiddleware, but the allowlist is read from settings
on each request so it follows PUBLIC_BASE_URL / ALLOWED_HOSTS without re-creating the app.
Allowed: the host of PUBLIC_BASE_URL, localhost, 127.0.0.1, ::1, plus ALLOWED_HOSTS
(comma-separated, for a reverse-proxy hostname).
"""

from urllib.parse import urlparse

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import get_settings

ALWAYS_ALLOWED = {"localhost", "127.0.0.1", "::1"}


def allowed_hosts() -> set[str]:
    s = get_settings()
    hosts = set(ALWAYS_ALLOWED)
    base = urlparse(s.public_base_url).hostname
    if base:
        hosts.add(base.lower())
    hosts.update(h.strip().lower() for h in (s.allowed_hosts or "").split(",") if h.strip())
    return hosts


def _is_ip_host(hostname: str) -> bool:
    if not hostname:
        return False
    parts = hostname.split(".")
    if len(parts) == 4 and all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
        return True
    return ":" in hostname


def _hostname(header: str) -> str:
    header = header.strip().lower()
    if header.startswith("["):  # [::1]:8742
        return header[1 : header.find("]")] if "]" in header else ""
    return header.rsplit(":", 1)[0] if header.count(":") == 1 else header


class HostAllowlistMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        host = ""
        for key, value in scope.get("headers", []):
            if key == b"host":
                host = value.decode("latin-1")
                break
        hostname = _hostname(host)
        path = scope.get("path", "")
        if path == "/api/health" and _is_ip_host(hostname):
            await self.app(scope, receive, send)
            return
        if hostname not in allowed_hosts():
            response = PlainTextResponse("Invalid host header", status_code=400)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
