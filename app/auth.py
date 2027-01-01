"""Auth port, first slice: a static admin bearer token.

* Every management API route requires either ``Authorization: Bearer <SIGNOPS_ADMIN_TOKEN>``
  or an IT sign-in session (``SSO_PROVIDERS``). There is no open CSV-only console: without a
  token and without SSO the gate fails closed (503).
* Directory-sync endpoints also use ``require_admin``; if neither a strong token nor a
  signed-in console user can exist they stay disabled (503).
* Only the HTML shells, static files, public signature images (``/assets/...``) and
  ``/api/health`` stay public. A bearer header (not a cookie) also means cross-site
  requests cannot ride on it (CSRF).

Slice 2e adds IT sign-in (OIDC, app/sso.py), off unless ``SSO_PROVIDERS`` is set. With it on,
the console uses server-side sessions; the bearer token is refused unless
``SSO_ALLOW_ADMIN_TOKEN=true`` (break-glass and automation).
"""

import hmac

from fastapi import Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app import outlook_addin, sso
from app.config import get_settings

MIN_TOKEN_LENGTH = 24

# Exact paths and prefixes that never need the admin token.
# /docs, /redoc and /openapi.json are not public: when ENABLE_API_DOCS=true they still need a
# valid admin (see app/main.py); otherwise the gate fails closed like every other API route.
PUBLIC_PATHS = {"/", "/directory", "/setup", "/login", "/api/health", "/api/local-login", "/api/local-session", "/api/local-logout", "/favicon.ico"}
PUBLIC_PREFIXES = ("/static/", "/assets/", "/api/setup/")  # /assets/* are email images recipients must load
# Slice 2d: the Outlook add-in runtime files and its signature API (which checks its own Entra
# access token). The add-in manifest is deliberately not public: it stays behind this gate.
PUBLIC_PATHS |= outlook_addin.PUBLIC_PATHS
# /auth/* (sign-in flow, /auth/me, /auth/logout) authenticate themselves; see app/sso.py.
SSO_PREFIX = "/auth/"


def _raw_token() -> str:
    token = get_settings().signops_admin_token
    if token is not None and token.get_secret_value():
        return token.get_secret_value()
    from app.setup_wizard import load_persisted_admin_token

    return load_persisted_admin_token()


def configured_admin_token() -> str:
    value = _raw_token()
    if len(value) >= MIN_TOKEN_LENGTH:
        return value
    from app.setup_wizard import load_persisted_admin_token

    persisted = load_persisted_admin_token()
    return persisted if len(persisted) >= MIN_TOKEN_LENGTH else ""


def protected_mode(request: Request | None = None) -> bool:
    """True when the console must not be open.

    Always True: every install requires ``SIGNOPS_ADMIN_TOKEN`` or IT sign-in
    (``SSO_PROVIDERS``) before management routes work. Local CSV-only installs are not
    exempt. The ``request`` argument is kept for call-site compatibility.
    """
    return True


def admin_required(request: Request | None = None) -> bool:
    return protected_mode(request)


def _token_missing() -> HTTPException:
    return HTTPException(
        503,
        "SIGNOPS_ADMIN_TOKEN is required (or enable IT sign-in with SSO_PROVIDERS). "
        f"Set a token of at least {MIN_TOKEN_LENGTH} characters.",
    )


def _too_short() -> HTTPException:
    return HTTPException(
        503, f"SIGNOPS_ADMIN_TOKEN is too short: use at least {MIN_TOKEN_LENGTH} characters."
    )


def _check_bearer(authorization: str | None, expected: str) -> None:
    scheme, _, presented = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        presented.strip().encode(), expected.encode()
    ):
        raise HTTPException(401, "Admin token required", headers={"WWW-Authenticate": "Bearer"})


def _token_refused() -> HTTPException:
    return HTTPException(
        401,
        {"code": "token_refused", "message": "This install uses IT sign-in; the admin token is "
         "accepted only when SSO_ALLOW_ADMIN_TOKEN=true (break-glass)."},
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_admin(request: Request, authorization: str | None = Header(default=None)) -> None:
    """Strict guard for directory sync and rules: a signed-in console user (the app gate has
    already enforced role and CSRF) or a strong bearer token; disabled if neither can exist."""
    auth = getattr(request.state, "console_auth", None)
    if auth is not None and auth.kind == "session":
        return
    if not sso.token_accepted():
        raise _token_refused()
    if _raw_token() and not configured_admin_token():
        raise _too_short()
    expected = configured_admin_token()
    if not expected:
        if sso.sso_enabled():
            raise HTTPException(401, {"code": "signin_required", "message": "Sign in with your IT account."})
        raise HTTPException(
            503,
            f"Directory sync is disabled: set SIGNOPS_ADMIN_TOKEN (at least {MIN_TOKEN_LENGTH} characters).",
        )
    _check_bearer(authorization, expected)


def require_session_admin_role(request: Request) -> None:
    """Refuse viewer sessions on admin-only GETs. Bearer / token auth stays allowed."""
    auth = getattr(request.state, "console_auth", None)
    if auth is not None and auth.kind == "session" and auth.role != "admin":
        raise HTTPException(403, {"code": "read_only", "message": "Your role is read-only."})


def _authenticate(request: Request, authorization: str | None) -> "sso.ConsoleAuth":
    if not sso.sso_enabled():
        if not _raw_token():
            raise _token_missing()  # fail closed: no open console without a token or SSO
        expected = configured_admin_token()
        if not expected:
            raise _too_short()  # fail closed: a token was intended but is too weak
        _check_bearer(authorization, expected)
        return sso.ConsoleAuth(kind="token")
    if authorization:  # break-glass / automation; works even if the SSO config is broken
        if not sso.token_accepted():
            raise _token_refused()
        if _raw_token() and not configured_admin_token():
            raise _too_short()
        expected = configured_admin_token()
        if not expected:
            raise _token_refused()
        _check_bearer(authorization, expected)
        return sso.ConsoleAuth(kind="token", actor="admin-token")
    return sso.authenticate_session(request)


async def admin_gate(request: Request, authorization: str | None = Header(default=None)) -> None:
    """App-wide guard. Management routes always need a bearer token or an IT sign-in session.
    Blocking DB work runs in a worker thread; the acting person is recorded in
    sso.current_actor so audit events name them."""
    sso.current_actor.set(None)
    request.state.console_auth = None
    path = request.url.path
    if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES) or path.startswith(SSO_PREFIX):
        return
    from app import setup_wizard

    if path.startswith("/api/connect/") and setup_wizard.wizard_active():
        return
    if setup_wizard.wizard_blocks_console():
        raise HTTPException(503, "Finish setup first.")
    if not authorization:
        local = await run_in_threadpool(setup_wizard.authenticate_local_session, request)
        if local is not None:
            request.state.console_auth = local
            if local.actor:
                sso.current_actor.set(local.actor)
            return
    auth = await run_in_threadpool(_authenticate, request, authorization)
    request.state.console_auth = auth
    if auth.actor:
        sso.current_actor.set(auth.actor)
