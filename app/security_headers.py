"""Security response headers (CSP, nosniff, framing, referrer, HSTS) for every response except the
dev-only API docs."""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

HSTS = "max-age=31536000; includeSubDomains"

# Baseline policy plus img-src (signature previews show logos/photos hosted on email-safe HTTPS
# URLs) and form-action. The console loads no third-party scripts, styles or fonts.
# Signature, template and legal previews are srcdoc iframes with sandbox="" (no scripts, opaque
# origin); they inherit this policy, so even a hostile body cannot run script.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "frame-ancestors 'none'",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "img-src 'self' https: data:",
    "form-action 'self'",
])

# Swagger UI / ReDoc load their bundles from a CDN. They are served only when ENABLE_API_DOCS
# is on and the caller is authenticated (see main._api_docs_allowed), so they keep nosniff only.
CSP_EXEMPT = ("/docs", "/redoc")

# Public email images (/assets/*): nothing in them may load, run or navigate, even when one is
# opened directly in a browser tab.
ASSET_CSP = "default-src 'none'; sandbox"
ASSET_PREFIX = "/assets/"

# Slice 2d: the Outlook add-in runtime page. Office.js comes from Microsoft's CDN (the add-in
# can't work without it) and MSAL talks to Entra; Outlook on the web and new Outlook frame it.
# Outlook for Android's WebView also pulls platform sub-scripts from ajax.aspnetcdn.com /
# res.cdn.office.net and injects bridge scripts ('unsafe-inline'); without those, Office.onReady()
# never resolves and OnNewMessageCompose never fires. Keep this policy ONLY on commands.html —
# the admin console CSP above stays strict. Everything else the add-in serves (script, icons,
# JSON, manifest, signature API) gets nothing.
ADDIN_HTML_PATH = "/addin/outlook/commands.html"
ADDIN_HTML_CSP = "; ".join([
    "default-src 'none'",
    "script-src 'self' 'unsafe-inline' https://appsforoffice.microsoft.com "
    "https://ajax.aspnetcdn.com https://res.cdn.office.net",
    "connect-src 'self' https://login.microsoftonline.com "
    "https://appsforoffice.microsoft.com https://res.cdn.office.net https://ajax.aspnetcdn.com",
    "img-src 'self' https: data:",
    "style-src 'self' 'unsafe-inline'",
    "base-uri 'none'",
    "object-src 'none'",
    "form-action 'none'",
    "frame-ancestors https://outlook.office.com https://outlook.office365.com "
    "https://outlook.cloud.microsoft https://*.officeapps.live.com",
])
ADDIN_DATA_CSP = "default-src 'none'; frame-ancestors 'none'"
ADDIN_DATA_PATHS = ("/addin/", "/api/addin/", "/.well-known/microsoft-officeaddins-allowed.json")


def _csp_for(path: str) -> str | None:
    if path in CSP_EXEMPT:
        return None
    if path == ADDIN_HTML_PATH:
        return ADDIN_HTML_CSP
    if path.startswith(ADDIN_DATA_PATHS):
        return ADDIN_DATA_CSP
    return ASSET_CSP if path.startswith(ASSET_PREFIX) else CSP


def _deny_framing(path: str) -> bool:
    """X-Frame-Options: DENY everywhere except the Outlook add-in HTML page, which Outlook frames
    (CSP already allows those ancestors). Matches frame-ancestors 'none' on other paths."""
    return path != ADDIN_HTML_PATH


def want_hsts(*, scheme: str = "", public_base_url: str = "") -> bool:
    """Emit HSTS only when the install is HTTPS (local http:// installs must not get it)."""
    if (public_base_url or "").strip().lower().startswith("https://"):
        return True
    return (scheme or "").lower() == "https"


def header_pairs(path: str, *, https: bool = False) -> list[tuple[str, str]]:
    """The headers this module adds, for responses built outside the middleware (see main's
    unhandled-exception handler)."""
    pairs = [
        ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"),
    ]
    if _deny_framing(path):
        pairs.append(("X-Frame-Options", "DENY"))
    csp = _csp_for(path)
    if csp:
        pairs.append(("Content-Security-Policy", csp))
    if https:
        pairs.append(("Strict-Transport-Security", HSTS))
    return pairs


_STRIP_HEADERS = (
    b"content-security-policy",
    b"x-content-type-options",
    b"x-frame-options",
    b"referrer-policy",
    b"strict-transport-security",
)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        csp = _csp_for(path)
        deny_frame = _deny_framing(path)
        try:
            from app.config import get_settings

            public_base = get_settings().public_base_url
        except Exception:  # settings must never break header emission
            public_base = ""
        hsts = want_hsts(scheme=scope.get("scheme", ""), public_base_url=public_base)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", [])
                           if k.lower() not in _STRIP_HEADERS]
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"referrer-policy", b"no-referrer"))
                if deny_frame:
                    headers.append((b"x-frame-options", b"DENY"))
                if csp:
                    headers.append((b"content-security-policy", csp.encode("latin-1")))
                if hsts:
                    headers.append((b"strict-transport-security", HSTS.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)
