"""Auth port (Phase 6): IT sign-in sessions only for the admin console.

* Management API routes require a Microsoft or Google console session. There is no shared
  admin token and no first-admin password login.
* Any ``Authorization`` header on a management route is refused (the Outlook add-in
  signature endpoint is not behind this gate and keeps its own Entra token check).
* Without a valid IT sign-in configuration the gate fails closed (503).
* Public: login/setup shells, health, static/assets needed for mail and the add-in runtime.
"""

from fastapi import Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app import outlook_addin, sso

# Exact paths and prefixes that never need a console session.
# /docs, /redoc and /openapi.json are not public: when ENABLE_API_DOCS=true they still need a
# signed-in admin (see app/main.py); otherwise the gate fails closed like every other API route.
PUBLIC_PATHS = {
    "/setup",
    "/login",
    "/api/health",
    "/favicon.ico",
}
PUBLIC_PREFIXES = ("/static/", "/assets/", "/api/setup/")  # /assets/* are email images recipients must load
# Slice 2d: the Outlook add-in runtime files and its signature API (which checks its own Entra
# access token). The add-in manifest is deliberately not public: it stays behind this gate.
PUBLIC_PATHS |= outlook_addin.PUBLIC_PATHS
# /auth/* (sign-in flow, /auth/me, /auth/logout) authenticate themselves; see app/sso.py.
SSO_PREFIX = "/auth/"


def protected_mode(request: Request | None = None) -> bool:
    """True when the console must not be open without IT sign-in.

    Always True: every install requires IT sign-in before management routes work.
    The ``request`` argument is kept for call-site compatibility.
    """
    return True


def admin_required(request: Request | None = None) -> bool:
    return protected_mode(request)


def _signin_required() -> HTTPException:
    return HTTPException(
        401,
        {"code": "signin_required", "message": "Sign in with your administrator account."},
    )


def _token_removed() -> HTTPException:
    return HTTPException(
        401,
        {
            "code": "token_removed",
            "message": "This install uses Microsoft or Google sign-in only. "
            "The shared admin token is no longer accepted.",
        },
        headers={"WWW-Authenticate": "Bearer"},
    )


def _no_provider() -> HTTPException:
    return HTTPException(
        503,
        "Admin sign-in is required. Configure Microsoft or Google sign-in, or run the "
        "SignOps recovery command on the server.",
    )


def require_admin(request: Request, authorization: str | None = Header(default=None)) -> None:
    """Strict guard for directory sync and rules: a signed-in console session only."""
    if authorization:
        raise _token_removed()
    auth = getattr(request.state, "console_auth", None)
    if auth is not None and auth.kind == "session":
        return
    if not sso.sso_enabled() or sso.config_errors():
        raise _no_provider()
    raise _signin_required()


def require_session_admin_role(request: Request) -> None:
    """Refuse unless the caller is an authenticated admin session. Viewers and anonymous fail."""
    auth = getattr(request.state, "console_auth", None)
    if auth is None or auth.kind != "session" or auth.role != "admin":
        raise HTTPException(403, {"code": "read_only", "message": "Your role is read-only."})


def _authenticate(request: Request, authorization: str | None) -> "sso.ConsoleAuth":
    if authorization:
        raise _token_removed()
    if not sso.sso_enabled():
        raise _no_provider()
    return sso.authenticate_session(request)


async def admin_gate(request: Request, authorization: str | None = Header(default=None)) -> None:
    """App-wide guard. Management routes need an IT sign-in session.
    Blocking DB work runs in a worker thread; the acting person is recorded in
    sso.current_actor so audit events name them."""
    sso.current_actor.set(None)
    request.state.console_auth = None
    path = request.url.path
    if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES) or path.startswith(SSO_PREFIX):
        return
    # Unauthenticated HTML shells are handled by their routes (redirect to /login).
    if path in {"/", "/directory"} and request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return
    from app import setup_wizard

    if path.startswith("/api/connect/") and setup_wizard.wizard_active():
        return
    if authorization:
        raise _token_removed()
    if setup_wizard.wizard_blocks_console():
        raise HTTPException(503, "Finish setup first.")
    auth = await run_in_threadpool(_authenticate, request, authorization)
    request.state.console_auth = auth
    if auth.actor:
        sso.current_actor.set(auth.actor)
