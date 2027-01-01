"""Slice 2d: Outlook add-in (event-based signature insertion). Off by default.

The add-in (addin/outlook/src/launchevent.js) runs on OnNewMessageCompose,
OnMessageFromChanged and OnMessageRecipientsChanged, gets an access token for SignOps' own API
through nested app authentication, and fetches a rendered signature from
``GET /api/addin/outlook/signature``. This module serves that endpoint, the add-in files and the
XML manifest. It holds no Microsoft Graph permission and never reads mail or recipient PII.
Design and sources: docs/phase2d-outlook-addin.md.

Security:
- The access token is verified locally (RS256 against the configured tenant's JWKS, reusing the
  sign-in JWKS cache): issuer, audience and authorized party are the add-in app, tenant pinned,
  ``access_as_user`` scope, v2 tokens only, no app-only or guest tokens, exp/iat/nbf.
- The caller is derived only from the verified token (``oid``, then ``preferred_username``).
- Optional ``from_email`` may name another mailbox's signature only when IT has authorized it
  (explicit ``shared_mailbox_delegates`` row for a shared or user mailbox, or
  ``OUTLOOK_ADDIN_ALLOW_SHARED_MAILBOXES``). Unauthorized addresses stay fail-closed (403).
- Tokens are never logged or echoed; refusals log a short reason code.
"""

from __future__ import annotations

import hashlib
import json
import logging
import struct
import threading
import time
import uuid
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models, services, sso
from app.config import get_settings
from app.db import get_db

log = logging.getLogger("signops.outlook_addin")

router = APIRouter()

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "addin" / "outlook" / "launchevent.bundle.js"

SIGNATURE_PATH = "/api/addin/outlook/signature"
ADDIN_PREFIX = "/addin/outlook/"
MANIFEST_PATH = ADDIN_PREFIX + "manifest.xml"
COMMANDS_PATH = ADDIN_PREFIX + "commands.html"
SCRIPT_PATH = ADDIN_PREFIX + "launchevent.js"
WELL_KNOWN_PATH = "/.well-known/microsoft-officeaddins-allowed.json"
ICON_SIZES = (16, 32, 64, 80, 128)
ICON_PATHS = {f"{ADDIN_PREFIX}icon-{n}.png": n for n in ICON_SIZES}

# Reachable without the admin token or a console session (the endpoint checks its own token).
# The manifest is NOT here: it stays behind the console's admin gate.
PUBLIC_PATHS = frozenset({SIGNATURE_PATH, COMMANDS_PATH, SCRIPT_PATH, WELL_KNOWN_PATH, *ICON_PATHS})

SCOPE = "access_as_user"
OUTLOOK_SIGNATURE_MAX_CHARS = 30000  # Office.Body.setSignatureAsync limit
MAX_TOKEN_CHARS = 16384
CACHE_MAX_ENTRIES = 2000
MANIFEST_VERSION = "1.0.3.0"  # bump on every add-in release admins must pick up (they accept it again); keep stable otherwise
OFFICE_JS = "https://appsforoffice.microsoft.com/lib/1/hosted/office.js"
GUID_RE = sso.GUID_RE
ENTRA_BASE = sso.ENTRA_BASE

# Outlook hosts that frame the add-in runtime page (web and new Outlook on Windows). Other
# clients run it in a native web view, where frame-ancestors doesn't apply.
OUTLOOK_FRAME_ANCESTORS = (
    "https://outlook.office.com",
    "https://outlook.office365.com",
    "https://outlook.cloud.microsoft",
    "https://*.officeapps.live.com",
)

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization",
    "Access-Control-Max-Age": "600",
}


# ---- settings --------------------------------------------------------------------------------


@dataclass(frozen=True)
class AddinConfig:
    client_id: str
    tenant_id: str
    origin: str  # https://host[:port], no path

    @property
    def issuer(self) -> str:
        return f"{ENTRA_BASE}/{self.tenant_id}/v2.0"

    @property
    def jwks_url(self) -> str:
        return f"{ENTRA_BASE}/{self.tenant_id}/discovery/v2.0/keys"

    @property
    def member_idps(self) -> tuple[str, ...]:
        return (self.issuer, f"https://sts.windows.net/{self.tenant_id}/")


def _origin(url: str) -> str:
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return ""
    if parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/"):
        return ""
    if parts.query or parts.fragment or parts.username or parts.password:
        return ""
    return f"https://{parts.netloc.lower()}"


def config() -> AddinConfig | None:
    """The active configuration, or None when off or misconfigured."""
    s = get_settings()
    if not s.outlook_addin_enabled:
        return None
    client_id = (s.outlook_addin_client_id or "").strip().lower()
    tenant_id = (s.outlook_addin_tenant_id or "").strip().lower()
    origin = _origin(s.public_base_url)
    if not (GUID_RE.match(client_id) and GUID_RE.match(tenant_id) and origin):
        return None
    return AddinConfig(client_id=client_id, tenant_id=tenant_id, origin=origin)


def status() -> str:
    """For /api/health: "off", "on" or "misconfigured". Never IDs."""
    if not get_settings().outlook_addin_enabled:
        return "off"
    return "on" if config() else "misconfigured"


def cache_seconds() -> int:
    return max(0, min(3600, int(get_settings().outlook_addin_cache_seconds)))


def startup_check() -> None:
    if status() == "misconfigured":
        log.warning(
            "Outlook add-in is enabled but misconfigured (needs OUTLOOK_ADDIN_CLIENT_ID and "
            "OUTLOOK_ADDIN_TENANT_ID as GUIDs and an https PUBLIC_BASE_URL with no path); "
            "add-in routes stay off"
        )


def _not_found() -> Response:
    return Response("Not Found", status_code=404, media_type="text/plain")


def _head_or_get(request: Request, response: Response) -> Response:
    """GET returns ``response``. HEAD returns its status and headers with an empty body.

    FastAPI does not imply HEAD from GET, and ``Response`` would send the GET body for a
    HEAD request. Office's manifest validator requires both verbs on the add-in URLs.
    Content-Length stays the GET body's length.
    """
    if request.method != "HEAD":
        return response
    headers = {name.decode("latin-1"): value.decode("latin-1") for name, value in response.raw_headers}
    return Response(status_code=response.status_code, headers=headers)


# ---- access token ----------------------------------------------------------------------------


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def verify_access_token(cfg: AddinConfig, token: str, now: float | None = None) -> dict:
    """Verify an Entra v2 access token issued to the add-in for SignOps' own API.
    Raises sso.TokenError(reason) on any failure."""
    TokenError = sso.TokenError
    if not isinstance(token, str) or token.count(".") != 2 or len(token) > MAX_TOKEN_CHARS:
        raise TokenError("malformed_token")
    h64, p64, s64 = token.split(".")
    try:
        header = json.loads(sso._b64d(h64))
        claims = json.loads(sso._b64d(p64))
    except ValueError:
        raise TokenError("malformed_token") from None
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise TokenError("malformed_token")
    if header.get("alg") != "RS256" or "crit" in header:
        raise TokenError("bad_algorithm")
    if "nonce" in header:  # Graph-style tokens carry a header nonce; never ours
        raise TokenError("wrong_audience")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise TokenError("unknown_signing_key")
    sso._verify_rs256(sso.jwks_cache.key(cfg.jwks_url, kid), f"{h64}.{p64}".encode("ascii"), sso._b64d(s64))

    now = time.time() if now is None else now
    if claims.get("ver") != "2.0":
        raise TokenError("wrong_token_version")
    if claims.get("tid") != cfg.tenant_id:
        raise TokenError("wrong_tenant")
    if claims.get("iss") != cfg.issuer:
        raise TokenError("wrong_issuer")
    if claims.get("aud") != cfg.client_id:  # a single string; lists are never ours
        raise TokenError("wrong_audience")
    if claims.get("azp") != cfg.client_id:
        raise TokenError("wrong_client")
    for name in ("exp", "iat"):
        if not _num(claims.get(name)):
            raise TokenError("malformed_token")
    if claims["exp"] <= now - sso.CLOCK_SKEW_SECONDS:
        raise TokenError("token_expired")
    if claims["iat"] > now + sso.CLOCK_SKEW_SECONDS:
        raise TokenError("token_not_yet_valid")
    nbf = claims.get("nbf")
    if nbf is not None and (not _num(nbf) or nbf > now + sso.CLOCK_SKEW_SECONDS):
        raise TokenError("token_not_yet_valid")
    if claims.get("idtyp") == "app":
        raise TokenError("app_token")
    scp = claims.get("scp")
    if not isinstance(scp, str) or SCOPE not in scp.split(" "):
        raise TokenError("missing_scope")
    idp = claims.get("idp")
    if idp is not None and idp not in cfg.member_idps:
        raise TokenError("guest_account")
    if claims.get("acct") in (1, "1"):  # optional claim: 0 member, 1 guest
        raise TokenError("guest_account")
    oid = claims.get("oid")
    if not isinstance(oid, str) or not GUID_RE.match(oid):
        raise TokenError("missing_identity")
    return claims


def _bearer(request: Request) -> str:
    value = request.headers.get("authorization") or ""
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise sso.TokenError("missing_token")
    return token.strip()


# ---- lookup, render and cache ----------------------------------------------------------------


def _has_directory_identity(emp: models.Employee) -> bool:
    """A Microsoft 365 synced row is bound to one Entra object ID; only that ID may claim it."""
    return emp.source == "m365" and bool((emp.external_id or "").strip())


def find_employee(db: Session, org: models.Organization, claims: dict) -> models.Employee | None:
    """The token's own person: the Microsoft 365 synced row by object ID first; otherwise a
    unique active row by UPN, but only among rows with no directory identity (CSV, manual or
    Google rows). A row synced from Microsoft 365 is never matched by email, so a token whose
    object ID differs (a recreated account, a reassigned UPN) can't read someone else's
    signature. Inactive people get nothing."""
    oid = claims["oid"].lower()
    emp = (
        db.query(models.Employee)
        .filter(
            models.Employee.organization_id == org.id,
            models.Employee.source == "m365",
            func.lower(models.Employee.external_id) == oid,
        )
        .order_by(models.Employee.id)
        .first()
    )
    if emp is not None:
        return emp if emp.active else None
    upn = claims.get("preferred_username")
    if not isinstance(upn, str) or not sso.EMAIL_RE.match(upn.strip()):
        return None
    rows = (
        db.query(models.Employee)
        .filter(
            models.Employee.organization_id == org.id,
            models.Employee.active.is_(True),
            func.lower(models.Employee.email) == upn.strip().lower(),
        )
        .order_by(models.Employee.id)
        .limit(2)
        .all()
    )
    if len(rows) != 1:
        return None  # unknown or ambiguous
    if _has_directory_identity(rows[0]):
        # Reason code only: never the object IDs or the address.
        log.info("outlook add-in email match refused: linked_to_other_identity")
        return None
    return rows[0]


@dataclass(frozen=True)
class CachedSignature:
    expires: float
    html: str
    etag: str
    email: str
    variant: str = "full"
    # When set, the signature JSON includes these optional internal/external rule fields.
    # None means omit them entirely so the response stays byte-identical to pre-rule installs.
    internal_mode: str | None = None
    internal_domains: tuple[str, ...] | None = None
    internal_html: str | None = None


# Cache key: (employee_id, external_variant, internal_mode, domains_fp, sender_email)
# sender_email is included so preferred_username / From: domain brand kits cache separately.
CacheKey = tuple[int, str, str, str, str]


class _SignatureCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Keyed by employee + external variant + active internal settings fingerprint.
        self._items: OrderedDict[CacheKey, CachedSignature] = OrderedDict()

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def get(self, key: CacheKey) -> CachedSignature | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            if item.expires <= time.monotonic():
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return item

    def put(self, key: CacheKey, item: CachedSignature) -> None:
        with self._lock:
            self._items[key] = item
            self._items.move_to_end(key)
            while len(self._items) > CACHE_MAX_ENTRIES:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


signature_cache = _SignatureCache()


def parse_compose_type(raw: str | None) -> str:
    """Normalize compose_type; unknown or empty values fall back safely to ``new``."""
    value = (raw or "new").strip().lower()
    if value in ("new", "reply", "forward"):
        return value
    return "new"


def org_internal_rule(org: models.Organization) -> tuple[str, list[str]] | None:
    """Active internal rule for the Outlook add-in, or None when fields must be omitted.

    Active only when mode is ``compact`` or ``none`` AND the domain list is non-empty.
    ``same`` or an empty list keeps today's response shape (no optional fields).
    """
    from app.schemas import parse_stored_internal_domains

    mode = (getattr(org, "internal_signature_mode", None) or "same").strip().lower()
    domains = parse_stored_internal_domains(getattr(org, "internal_domains", None))
    if mode not in ("compact", "none") or not domains:
        return None
    return mode, domains


def render_for(
    db: Session,
    org: models.Organization,
    emp: models.Employee,
    *,
    variant: str = "full",
    sender_email: str | None = None,
    audience: str = "external",
) -> str | None:
    """Unified Outlook render via services.render_employee (classic / visual / raw_html)."""
    from app.signature_html import sanitize_signature

    kind = "compact" if (variant or "").strip().lower() == "compact" else "full"
    s = get_settings()
    try:
        rendered = services.render_employee(
            db, org, emp,
            include_legal=True,
            variant=kind,
            deploy=False,
            audience=audience,
            sender_email=sender_email,
        )
    except ValueError:
        # Missing default template (or other render misconfig): 404 render_failed, not HTTP 500.
        return None
    # Outlook hard limit (30k); render_employee already sanitized at Gmail default — re-check.
    result = sanitize_signature(
        rendered["html"],
        OUTLOOK_SIGNATURE_MAX_CHARS,
        block_http_links=s.gmail_block_http_links,
        hard_limit=OUTLOOK_SIGNATURE_MAX_CHARS,
    )
    return result.html if result.ok else None


def _etag(
    html: str,
    email: str,
    variant: str = "full",
    *,
    internal_mode: str | None = None,
    internal_domains: tuple[str, ...] | None = None,
    internal_html: str | None = None,
) -> str:
    # Default (no internal fields): same digest as before so 304 behaviour stays stable.
    base = f"{email}\n{variant}\n{html}"
    if internal_mode is not None and internal_domains is not None and internal_html is not None:
        base += f"\n{internal_mode}\n{','.join(internal_domains)}\n{internal_html}"
    return '"' + hashlib.sha256(base.encode()).hexdigest()[:32] + '"'


def _signature_for(
    db: Session,
    emp: models.Employee,
    *,
    compose_type: str = "new",
    sender_email: str | None = None,
) -> CachedSignature | None:
    org = db.get(models.Organization, emp.organization_id)
    if org is None:
        return None
    try:
        template = services.resolve_employee_template(db, org, emp)
    except ValueError:
        return None
    variant = services.signature_variant_for_compose(template, compose_type)
    rule = org_internal_rule(org)
    if rule is None:
        mode_key, domains_fp = "", ""
        active_mode: str | None = None
        active_domains: tuple[str, ...] | None = None
    else:
        active_mode, domain_list = rule
        mode_key = active_mode
        domains_fp = ",".join(domain_list)
        active_domains = tuple(domain_list)
    # Authorized from_email when provided (preferred_username / shared From:); else mailbox email.
    effective_sender = (sender_email or emp.email or "").strip().lower()
    ttl = cache_seconds()
    cache_key: CacheKey = (emp.id, variant, mode_key, domains_fp, effective_sender)
    hit = signature_cache.get(cache_key) if ttl else None
    if hit is not None and hit.email == emp.email.lower() and hit.variant == variant:
        return hit
    html = render_for(
        db, org, emp, variant=variant, sender_email=effective_sender, audience="external",
    )
    if html is None:
        return None
    internal_html: str | None = None
    if active_mode == "none":
        internal_html = ""
    elif active_mode == "compact":
        # Compact + audience=internal strips visual external_only blocks (S9).
        compact = render_for(
            db, org, emp, variant="compact", sender_email=effective_sender, audience="internal",
        )
        if compact is None:
            return None
        internal_html = compact
    email = emp.email.lower()
    item = CachedSignature(
        expires=time.monotonic() + ttl,
        html=html,
        etag=_etag(
            html,
            email,
            variant,
            internal_mode=active_mode,
            internal_domains=active_domains,
            internal_html=internal_html,
        ),
        email=email,
        variant=variant,
        internal_mode=active_mode,
        internal_domains=active_domains,
        internal_html=internal_html,
    )
    if ttl:
        signature_cache.put(cache_key, item)
    return item


# ---- routes ----------------------------------------------------------------------------------


def _error(status_code: int, code: str) -> JSONResponse:
    headers = {**CORS_HEADERS, "Cache-Control": "no-store", "Vary": "Authorization"}
    if status_code == 401:
        headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
    return JSONResponse({"error": code}, status_code=status_code, headers=headers)


@router.options(SIGNATURE_PATH, include_in_schema=False)
def signature_preflight() -> Response:
    if config() is None:
        return _not_found()
    return Response(status_code=204, headers=CORS_HEADERS)


def _own_emails(emp: models.Employee, claims: dict) -> set[str]:
    """Caller's SignOps email plus preferred_username when it is a valid email."""
    addresses = {emp.email.lower()}
    upn = claims.get("preferred_username")
    if isinstance(upn, str) and sso.EMAIL_RE.match(upn.strip()):
        addresses.add(upn.strip().lower())
    return addresses


def _parse_from_email(raw: str | None) -> str | None:
    """Normalized from_email, or None when omitted. Invalid values raise ValueError."""
    if raw is None:
        return None
    value = raw.strip().lower()
    if not value:
        return None
    if not sso.EMAIL_RE.match(value) or "." not in value.split("@", 1)[1]:
        raise ValueError("invalid_from_email")
    return value


def resolve_signature_employee(
    db: Session,
    org: models.Organization,
    caller: models.Employee,
    claims: dict,
    from_email: str | None,
) -> models.Employee | None:
    """The employee whose signature to serve, or None when the caller has no signature.

    Raises PermissionError when from_email names someone the caller must not see (403).
    Raises LookupError when from_email is authorized as shared but that mailbox has no
    active employee row (404 no_signature).
    """
    if from_email is None or from_email in _own_emails(caller, claims):
        return caller
    target = services.find_active_employee_by_email(db, org, from_email)
    if target is None:
        # Fail closed: do not reveal whether the address exists; never serve a personal
        # colleague's signature. Unknown / inactive / ambiguous / other-org all look the same.
        log.info("outlook add-in shared from_email refused: not_authorized")
        raise PermissionError("shared_mailbox_forbidden")
    if not services.caller_may_use_shared_mailbox(db, org, caller, target):
        log.info("outlook add-in shared from_email refused: not_authorized")
        raise PermissionError("shared_mailbox_forbidden")
    return target


@router.get(SIGNATURE_PATH, include_in_schema=False)
def signature(request: Request, db: Session = Depends(get_db)) -> Response:
    """Rendered signature for the signed-in caller, or an authorized shared mailbox From.

    Optional ``from_email`` and ``compose_type`` (``new``|``reply``|``forward``, default
    ``new``) query parameters. Bearer access token only. Personal mailboxes other than the
    caller's own are always refused (403). Unknown ``compose_type`` values fall back to
    ``new`` / full signature.
    """
    cfg = config()
    if cfg is None:
        return _not_found()
    try:
        claims = verify_access_token(cfg, _bearer(request))
    except sso.TokenError as exc:
        log.info("outlook add-in token refused: %s", exc.reason)
        return _error(503 if exc.reason == "jwks_unavailable" else 401, exc.reason)
    try:
        from_email = _parse_from_email(request.query_params.get("from_email"))
    except ValueError:
        return _error(400, "invalid_from_email")
    compose_type = parse_compose_type(request.query_params.get("compose_type"))
    org = services.get_or_bootstrap_org(db)
    caller = find_employee(db, org, claims)
    if caller is None:
        return _error(404, "no_signature")
    try:
        emp = resolve_signature_employee(db, org, caller, claims, from_email)
    except PermissionError as exc:
        return _error(403, str(exc) or "shared_mailbox_forbidden")
    if emp is None:
        return _error(404, "no_signature")
    # Brand-kit domain match uses authorized from_email when provided (preferred_username on
    # another domain, or shared/delegated mailbox From:), else the resolved employee's email.
    sig = _signature_for(db, emp, compose_type=compose_type, sender_email=from_email)
    if sig is None:
        log.info("outlook add-in signature not served: render_failed")
        return _error(404, "render_failed")
    # Own signature: list aliases so the client From check accepts preferred_username.
    # Shared mailbox: only that mailbox's address (never the caller's personal aliases).
    if emp.id == caller.id:
        addresses = sorted(_own_emails(caller, claims))
        # Keep primary SignOps email first for stable clients / older tests.
        addresses = [sig.email] + [a for a in addresses if a != sig.email]
    else:
        addresses = [sig.email]
    ttl = cache_seconds()
    headers = {
        **CORS_HEADERS,
        "ETag": sig.etag,
        "Cache-Control": f"private, max-age={ttl}" if ttl else "no-store",
        "Vary": "Authorization",
    }
    inm = request.headers.get("if-none-match") or ""
    if sig.etag in [t.strip() for t in inm.split(",")]:
        return Response(status_code=304, headers=headers)
    # Keep {email, addresses, html} unchanged. Optional internal_* fields only when the org
    # has an active compact/none rule with a non-empty domain list (byte-identical otherwise).
    body: dict = {"email": sig.email, "addresses": addresses, "html": sig.html}
    if (
        sig.internal_mode is not None
        and sig.internal_domains is not None
        and sig.internal_html is not None
    ):
        body["internal_mode"] = sig.internal_mode
        body["internal_domains"] = list(sig.internal_domains)
        body["internal_html"] = sig.internal_html
    return JSONResponse(body, headers=headers)


_bundle_lock = threading.Lock()
_bundle_cache: dict[str, str] = {}


def bundle_text() -> str:
    with _bundle_lock:
        if "js" not in _bundle_cache:
            try:
                _bundle_cache["js"] = BUNDLE.read_text(encoding="utf-8")
            except FileNotFoundError as exc:
                raise FileNotFoundError(
                    f"Outlook add-in bundle missing at {BUNDLE} "
                    "(rebuild with addin/outlook npm scripts so launchevent.bundle.js is present)"
                ) from exc
        return _bundle_cache["js"]


def script_config(cfg: AddinConfig) -> str:
    data = json.dumps({"apiBase": cfg.origin, "clientId": cfg.client_id, "tenantId": cfg.tenant_id},
                      separators=(",", ":"))
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f"var SIGNOPS_ADDIN_CONFIG = {data};\n"


@router.api_route(SCRIPT_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def launchevent_js(request: Request) -> Response:
    cfg = config()
    if cfg is None:
        return _head_or_get(request, _not_found())
    try:
        body = script_config(cfg) + bundle_text()
    except FileNotFoundError:
        log.error("Outlook add-in bundle missing at %s", BUNDLE)
        return _head_or_get(request, JSONResponse(
            {"detail": "Outlook add-in script is not packaged on this host"},
            status_code=503,
            headers={"Cache-Control": "no-store"},
        ))
    return _head_or_get(request, Response(
        body, media_type="text/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"}))


COMMANDS_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>SignOps signature</title>
<script src="{office_js}"></script>
<script src="launchevent.js"></script>
</head>
<body></body>
</html>
"""


@router.api_route(COMMANDS_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def commands_html(request: Request) -> Response:
    if config() is None:
        return _head_or_get(request, _not_found())
    return _head_or_get(request, Response(
        COMMANDS_HTML.format(office_js=OFFICE_JS), media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"}))


@router.api_route(WELL_KNOWN_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def well_known(request: Request) -> Response:
    cfg = config()
    if cfg is None:
        return _head_or_get(request, _not_found())
    return _head_or_get(request, JSONResponse(
        {"allowed": [cfg.origin + SCRIPT_PATH]}, headers={"Cache-Control": "no-cache"}))


# Logo A from static/logo.svg (32×32 viewBox): forest tile, terracotta left rail, three signature lines.
_FOREST = (0x0B, 0x3D, 0x2E)
_TERRACOTTA = (0xC4, 0x5C, 0x26)
_WHITE = (0xFF, 0xFF, 0xFF)
_SAGE = (0xB8, 0xCF, 0xC6)
_LOGO_SHAPES = (
    (7.0, 7.5, 3.5, 17.0, 1.75, _TERRACOTTA),
    (13.5, 8.0, 11.5, 3.5, 1.75, _WHITE),
    (13.5, 14.25, 8.0, 3.0, 1.5, _SAGE),
    (13.5, 20.0, 11.5, 3.0, 1.5, _WHITE),
)
_LOGO_RANK = {_TERRACOTTA: 4, _WHITE: 3, _SAGE: 2, _FOREST: 1}
_LOGO_SAMPLES = 4


def _in_round_rect(px: float, py: float, x: float, y: float, w: float, h: float, r: float) -> bool:
    r = min(r, w / 2.0, h / 2.0)
    if px < x or py < y or px > x + w or py > y + h:
        return False
    left, right = x + r, x + w - r
    top, bottom = y + r, y + h - r
    if left <= px <= right or top <= py <= bottom:
        return True
    cx = left if px < left else right
    cy = top if py < top else bottom
    dx, dy = px - cx, py - cy
    return dx * dx + dy * dy <= r * r


def _logo_sample(vx: float, vy: float) -> tuple[int, int, int] | None:
    if not _in_round_rect(vx, vy, 0.0, 0.0, 32.0, 32.0, 8.0):
        return None
    for sx, sy, sw, sh, sr, paint in _LOGO_SHAPES:
        if _in_round_rect(vx, vy, sx, sy, sw, sh, sr):
            return paint
    return _FOREST


def _logo_pixel(size: int, x: int, y: int) -> tuple[int, int, int, int]:
    """Nearest Logo A color for this pixel. Samples keep thin rails and lines at 16px."""
    best: tuple[int, int, int] | None = None
    rank = 0
    step = _LOGO_SAMPLES
    for sy in range(step):
        for sx in range(step):
            color = _logo_sample((x + (sx + 0.5) / step) * 32.0 / size, (y + (sy + 0.5) / step) * 32.0 / size)
            color_rank = 0 if color is None else _LOGO_RANK[color]
            if color_rank > rank:
                best, rank = color, color_rank
    if best is None:
        return (0, 0, 0, 0)
    return (*best, 255)


def _png(size: int) -> bytes:
    """Logo A at ``size``×``size``, RGBA PNG, no image libraries."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = bytearray()
    for y in range(size):
        raw.append(0)  # filter: None
        for x in range(size):
            raw.extend(_logo_pixel(size, x, y))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA, non-interlaced
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


_ICONS = {n: _png(n) for n in ICON_SIZES}


def _icon_route(size: int):
    def icon(request: Request) -> Response:
        if config() is None:
            response = _not_found()
        else:
            response = Response(_ICONS[size], media_type="image/png",
                                headers={"Cache-Control": "public, max-age=86400"})
        return _head_or_get(request, response)
    return icon


for _path, _size in ICON_PATHS.items():
    router.add_api_route(_path, _icon_route(_size), methods=["GET", "HEAD"], include_in_schema=False)


def manifest_id(cfg: AddinConfig) -> str:
    """Stable per install: the same host and client ID always give the same add-in ID."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"signops-outlook-addin:{cfg.origin}:{cfg.client_id}"))


def manifest_xml(cfg: AddinConfig, provider: str) -> str:
    def u(path: str) -> str:
        return quoteattr(cfg.origin + path)

    name = xml_escape(provider[:125]) or "SignOps"  # cut before escaping: never split an entity
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- SignOps Outlook add-in (Phase 2d). Generated by SignOps; upload in the Microsoft 365 admin
     center: Settings > Integrated apps > Upload custom apps > Office Add-in. -->
<OfficeApp xmlns="http://schemas.microsoft.com/office/appforoffice/1.1"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xmlns:bt="http://schemas.microsoft.com/office/officeappbasictypes/1.0"
  xmlns:mailappor="http://schemas.microsoft.com/office/mailappversionoverrides/1.0" xsi:type="MailApp">
  <Id>{manifest_id(cfg)}</Id>
  <Version>{MANIFEST_VERSION}</Version>
  <ProviderName>{name}</ProviderName>
  <DefaultLocale>en-US</DefaultLocale>
  <DisplayName DefaultValue="SignOps signature"/>
  <Description DefaultValue="Adds your company email signature, managed by IT, to new messages, replies and forwards."/>
  <IconUrl DefaultValue={u(ADDIN_PREFIX + "icon-64.png")}/>
  <HighResolutionIconUrl DefaultValue={u(ADDIN_PREFIX + "icon-128.png")}/>
  <SupportUrl DefaultValue={u("/")}/>
  <AppDomains>
    <AppDomain>{xml_escape(cfg.origin)}</AppDomain>
  </AppDomains>
  <Hosts>
    <Host Name="Mailbox"/>
  </Hosts>
  <Requirements>
    <Sets>
      <Set Name="Mailbox" MinVersion="1.1"/>
    </Sets>
  </Requirements>
  <FormSettings>
    <Form xsi:type="ItemRead">
      <DesktopSettings>
        <SourceLocation DefaultValue={u(COMMANDS_PATH)}/>
        <RequestedHeight>250</RequestedHeight>
      </DesktopSettings>
    </Form>
  </FormSettings>
  <Permissions>ReadWriteItem</Permissions>
  <Rule xsi:type="RuleCollection" Mode="Or">
    <Rule xsi:type="ItemIs" ItemType="Message" FormType="Read"/>
  </Rule>
  <DisableEntityHighlighting>true</DisableEntityHighlighting>
  <VersionOverrides xmlns="http://schemas.microsoft.com/office/mailappversionoverrides" xsi:type="VersionOverridesV1_0">
    <VersionOverrides xmlns="http://schemas.microsoft.com/office/mailappversionoverrides/1.1" xsi:type="VersionOverridesV1_1">
      <Requirements>
        <bt:Sets DefaultMinVersion="1.5">
          <bt:Set Name="Mailbox"/>
        </bt:Sets>
      </Requirements>
      <Hosts>
        <Host xsi:type="MailHost">
          <Runtimes>
            <Runtime resid="SignOps.Runtime.Url">
              <Override type="javascript" resid="SignOps.Script.Url"/>
            </Runtime>
          </Runtimes>
          <DesktopFormFactor>
            <SupportsSharedFolders>true</SupportsSharedFolders>
            <FunctionFile resid="SignOps.Runtime.Url"/>
            <ExtensionPoint xsi:type="LaunchEvent">
              <LaunchEvents>
                <LaunchEvent Type="OnNewMessageCompose" FunctionName="onNewMessageComposeHandler"/>
                <LaunchEvent Type="OnMessageFromChanged" FunctionName="onMessageFromChangedHandler"/>
                <LaunchEvent Type="OnMessageRecipientsChanged" FunctionName="onMessageRecipientsChangedHandler"/>
              </LaunchEvents>
              <SourceLocation resid="SignOps.Runtime.Url"/>
            </ExtensionPoint>
          </DesktopFormFactor>
          <MobileFormFactor>
            <FunctionFile resid="SignOps.Runtime.Url"/>
            <ExtensionPoint xsi:type="LaunchEvent">
              <LaunchEvents>
                <LaunchEvent Type="OnNewMessageCompose" FunctionName="onNewMessageComposeHandler"/>
                <LaunchEvent Type="OnMessageFromChanged" FunctionName="onMessageFromChangedHandler"/>
                <LaunchEvent Type="OnMessageRecipientsChanged" FunctionName="onMessageRecipientsChangedHandler"/>
              </LaunchEvents>
              <SourceLocation resid="SignOps.Runtime.Url"/>
            </ExtensionPoint>
          </MobileFormFactor>
        </Host>
      </Hosts>
      <Resources>
        <bt:Images>
          <bt:Image id="SignOps.Icon16" DefaultValue={u(ADDIN_PREFIX + "icon-16.png")}/>
          <bt:Image id="SignOps.Icon32" DefaultValue={u(ADDIN_PREFIX + "icon-32.png")}/>
          <bt:Image id="SignOps.Icon80" DefaultValue={u(ADDIN_PREFIX + "icon-80.png")}/>
        </bt:Images>
        <bt:Urls>
          <bt:Url id="SignOps.Runtime.Url" DefaultValue={u(COMMANDS_PATH)}/>
          <bt:Url id="SignOps.Script.Url" DefaultValue={u(SCRIPT_PATH)}/>
        </bt:Urls>
      </Resources>
    </VersionOverrides>
  </VersionOverrides>
</OfficeApp>
"""


@router.get(MANIFEST_PATH, include_in_schema=False)
def manifest(request: Request) -> Response:
    """Signed-in console admin only: IT downloads it once for Integrated apps."""
    from app.auth import require_session_admin_role

    cfg = config()
    if cfg is None:
        return _not_found()
    require_session_admin_role(request)
    return Response(manifest_xml(cfg, get_settings().app_name), media_type="application/xml; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="signops-outlook-manifest.xml"',
                             "Cache-Control": "no-store"})


