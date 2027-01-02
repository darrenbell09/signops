"""Slice 2e: IT sign-in for the admin console with OpenID Connect (Entra ID, Google Workspace).

Off unless ``SSO_PROVIDERS`` is set. Authorization-code flow with PKCE (S256), ``state``
(single use, 10 minutes, bound to the browser by a ``__Host-`` cookie) and ``nonce``. Scopes are
``openid email profile`` only. ID tokens are verified here with ``cryptography`` (RS256 against
the IdP's JWKS, plus iss/aud/exp/nbf/iat/nonce and the tenant or hosted-domain rules); there is
no JWT library and no discovery fetch: the endpoints are pinned below.

Sessions are server-side (only a SHA-256 of the cookie value is stored), with idle and absolute
timeouts, a per-session CSRF token for unsafe methods, and audit of sign-in, sign-out and
role changes. See docs/phase2-it-signin.md.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import threading
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import event, func, text
from sqlalchemy.orm import Session

from app import install_key, models, services, setup_wizard
from app.config import get_settings
from app.db import begin_immediate, get_db

# Serialize pending-login cap checks across Postgres instances (SQLite uses BEGIN IMMEDIATE).
_PENDING_LOGIN_LOCK_KEY = 0x516E0B05

log = logging.getLogger("signops.sso")

PROVIDERS = ("entra", "google")
PROVIDER_LABELS = {"entra": "Microsoft", "google": "Google"}
# Exactly what each IdP needs to say who signed in, nothing more. Entra puts preferred_username
# (the identity SignOps uses) and name in the ID token with "profile"; its "email" claim is
# ignored, so Entra isn't asked for it. Google needs "email" for the email and email_verified.
SCOPES = {"entra": "openid profile", "google": "openid email profile"}
SESSION_COOKIE = "__Host-signops_session"
LOGIN_COOKIE = "__Host-signops_login"
LOGIN_TTL_SECONDS = 600
MAX_PENDING_LOGINS = 500
CLOCK_SKEW_SECONDS = 120
JWKS_TTL_SECONDS = 3600
JWKS_REFETCH_MIN_SECONDS = 60
LAST_SEEN_RESOLUTION_SECONDS = 60
UNBOUND_FAILURE_AUDITS_PER_MINUTE = 20
# /auth/login per client IP (an IPv6 client counts per /64, see _client_ip): a flood from one address can't push real users' pending logins out
# of the MAX_PENDING_LOGINS cap. The window equals the login lifetime, so this is also the most
# pending logins one IP can hold at once.
LOGIN_STARTS_PER_IP = 30
# IPv6 clients also share a second, wider quota per /56 (see _rate_buckets), so rotating through
# the 256 /64s of one /56 doesn't multiply the per-/64 quota.
LOGIN_STARTS_PER_IPV6_WIDE = 2 * LOGIN_STARTS_PER_IP
# ...and a third per /48 at 4x the /56 quota, so rotating through the 256 /56s of one /48 doesn't
# multiply that one either. 240 keeps a whole /48 under half of MAX_PENDING_LOGINS.
LOGIN_STARTS_PER_IPV6_SITE = 4 * LOGIN_STARTS_PER_IPV6_WIDE
LOGIN_RATE_WINDOW_SECONDS = LOGIN_TTL_SECONDS
# Rate-limit buckets tracked in memory. When full, expired buckets go first, then the least
# recently used ones (see _make_tracking_room); new addresses are never refused for it.
LOGIN_RATE_MAX_TRACKED_IPS = 10_000
HTTP_TIMEOUT_SECONDS = 10.0
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
ROLES = ("admin", "viewer")

ENTRA_BASE = "https://login.microsoftonline.com"
GOOGLE_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")

GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,253}$")
ERROR_CODE_RE = re.compile(r"^[a-z0-9_]{1,40}$")

# Who is acting in this request: the signed-in email. Read by the AuditEvent listener below;
# unset means the legacy "it-admin".
current_actor: ContextVar[str | None] = ContextVar("signops_actor", default=None)

# Test seam: the HTTP client used for the token and JWKS endpoints (tests pass a MockTransport).
http_client_factory: Callable[[], httpx.Client] = lambda: httpx.Client(  # noqa: E731
    timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False
)


# ---- configuration ---------------------------------------------------------------------------


def _csv(value: str | None) -> list[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def enabled_providers() -> list[str]:
    seen: list[str] = []
    for name in _csv(get_settings().sso_providers):
        name = name.lower()
        if name not in seen:
            seen.append(name)
    return seen


def sso_enabled() -> bool:
    return bool(enabled_providers())


def env_admins() -> set[str]:
    return {e.lower() for e in _csv(get_settings().sso_admin_emails)}


def hosted_domains() -> set[str]:
    return {d.lower() for d in _csv(get_settings().sso_google_hosted_domains)}


def public_origin() -> str:
    parts = urlsplit(get_settings().public_base_url.strip())
    return f"{parts.scheme}://{parts.netloc}".lower()


def idle_seconds() -> int:
    return min(max(int(get_settings().sso_session_idle_minutes), 5), 480) * 60


def max_seconds() -> int:
    return min(max(int(get_settings().sso_session_max_hours), 1), 24) * 3600


def _secret(value) -> str:
    return value.get_secret_value() if value is not None else ""


def config_errors() -> list[str]:
    """Problems with the SSO configuration. Names variables, never their values."""
    s = get_settings()
    errors: list[str] = []
    names = enabled_providers()
    for name in names:
        if name not in PROVIDERS:
            errors.append("SSO_PROVIDERS has an unknown provider (use entra and/or google)")
            break
    base = urlsplit(s.public_base_url.strip())
    local = base.scheme == "http" and (base.hostname or "") in {"localhost", "127.0.0.1"}
    if not (base.scheme == "https" or local) or not base.hostname:
        errors.append("PUBLIC_BASE_URL must be an https:// URL for sign-in (http only for localhost)")
    if base.path not in ("", "/") or base.query or base.fragment:
        errors.append("PUBLIC_BASE_URL must be an origin only (no path)")
    if "entra" in names:
        if not GUID_RE.match(s.sso_entra_tenant_id.strip()):
            errors.append("SSO_ENTRA_TENANT_ID must be your tenant ID (a GUID)")
        if not GUID_RE.match(s.sso_entra_client_id.strip()):
            errors.append("SSO_ENTRA_CLIENT_ID must be the app registration's client ID (a GUID)")
        if not (s.sso_entra_client_cert_path or _secret(s.sso_entra_client_secret)):
            errors.append("SSO_ENTRA_CLIENT_CERT_PATH (recommended) or SSO_ENTRA_CLIENT_SECRET is required")
    if "google" in names:
        if not s.sso_google_client_id.strip().endswith(".apps.googleusercontent.com"):
            errors.append("SSO_GOOGLE_CLIENT_ID must be an OAuth web client ID (...apps.googleusercontent.com)")
        if not _secret(s.sso_google_client_secret):
            errors.append("SSO_GOOGLE_CLIENT_SECRET is required")
        domains = hosted_domains()
        if not domains or not all(DOMAIN_RE.match(d) for d in domains):
            errors.append("SSO_GOOGLE_HOSTED_DOMAINS must list your Workspace domain(s)")
    return errors


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    client_id: str
    authorize_url: str
    token_url: str
    jwks_url: str
    issuers: tuple[str, ...]


def provider_config(name: str) -> ProviderConfig:
    s = get_settings()
    if name == "entra":
        tenant = quote(s.sso_entra_tenant_id.strip().lower(), safe="")
        return ProviderConfig(
            name="entra",
            client_id=s.sso_entra_client_id.strip(),
            authorize_url=f"{ENTRA_BASE}/{tenant}/oauth2/v2.0/authorize",
            token_url=f"{ENTRA_BASE}/{tenant}/oauth2/v2.0/token",
            jwks_url=f"{ENTRA_BASE}/{tenant}/discovery/v2.0/keys",
            issuers=(f"{ENTRA_BASE}/{tenant}/v2.0",),
        )
    if name == "google":
        return ProviderConfig(
            name="google",
            client_id=s.sso_google_client_id.strip(),
            authorize_url=GOOGLE_AUTHORIZE,
            token_url=GOOGLE_TOKEN,
            jwks_url=GOOGLE_JWKS,
            issuers=GOOGLE_ISSUERS,
        )
    raise ValueError(name)


def redirect_uri(name: str) -> str:
    return f"{public_origin()}/auth/callback/{name}"


def startup_check() -> None:
    """Log (never raise) so a bad SSO config is visible; requests fail closed with 503."""
    if not sso_enabled():
        return
    errors = config_errors()
    if errors:
        log.warning("IT sign-in is misconfigured; the console is closed until fixed: %s", "; ".join(errors))
    else:
        log.info("IT sign-in enabled: %s", ", ".join(enabled_providers()))


# ---- small helpers ---------------------------------------------------------------------------


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class TokenError(Exception):
    """A sign-in step failed. ``reason`` is a short code safe to audit and show."""

    def __init__(self, reason: str, email: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.email = email


def _b64d(part: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]*", part):
        raise TokenError("malformed_token")
    try:
        return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    except (ValueError, TypeError):
        raise TokenError("malformed_token") from None


def _safe_error(res: httpx.Response) -> str:
    try:
        code = res.json().get("error", "")
    except (ValueError, AttributeError):
        code = ""
    return code if isinstance(code, str) and ERROR_CODE_RE.match(code) else f"http_{res.status_code}"


# ---- JWKS and ID token validation ------------------------------------------------------------


class _JwksCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: dict[str, dict[str, dict]] = {}
        self._fetched: dict[str, float] = {}

    def clear(self) -> None:
        with self._lock:
            self._keys.clear()
            self._fetched.clear()

    def _fetch(self, url: str) -> None:
        try:
            with http_client_factory() as client:
                res = client.get(url, headers={"Accept": "application/json"})
            body = res.json() if res.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            body = None
        self._fetched[url] = time.time()
        if not isinstance(body, dict) or not isinstance(body.get("keys"), list):
            raise TokenError("jwks_unavailable")
        keys: dict[str, dict] = {}
        for jwk in body["keys"]:
            if (
                isinstance(jwk, dict)
                and jwk.get("kty") == "RSA"
                and isinstance(jwk.get("kid"), str)
                and isinstance(jwk.get("n"), str)
                and isinstance(jwk.get("e"), str)
                and jwk.get("use", "sig") == "sig"
                and jwk.get("alg", "RS256") == "RS256"
            ):
                keys[jwk["kid"]] = jwk
        self._keys[url] = keys

    def key(self, url: str, kid: str) -> dict:
        with self._lock:
            now = time.time()
            fetched = self._fetched.get(url)
            if fetched is None or now - fetched > JWKS_TTL_SECONDS or url not in self._keys:
                self._fetch(url)
            elif kid not in self._keys[url] and now - fetched > JWKS_REFETCH_MIN_SECONDS:
                self._fetch(url)  # key rotation; rate-limited so junk kids can't hammer the IdP
            jwk = self._keys.get(url, {}).get(kid)
            if jwk is None:
                raise TokenError("unknown_signing_key")
            return jwk


jwks_cache = _JwksCache()


def _verify_rs256(jwk: dict, signing_input: bytes, signature: bytes) -> None:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    try:
        n = int.from_bytes(_b64d(jwk["n"]), "big")
        e = int.from_bytes(_b64d(jwk["e"]), "big")
        key = rsa.RSAPublicNumbers(e, n).public_key()
    except (TokenError, ValueError):
        raise TokenError("bad_signing_key") from None
    if key.key_size < 2048:
        raise TokenError("bad_signing_key")
    try:
        key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise TokenError("bad_signature") from None


def verify_id_token(cfg: ProviderConfig, token: str, nonce: str, now: float | None = None) -> dict:
    """Signature and standard claims. Provider rules (tenant, hd, ...) are in identity_from_claims."""
    if not isinstance(token, str) or token.count(".") != 2 or len(token) > 16384:
        raise TokenError("malformed_token")
    h64, p64, s64 = token.split(".")
    try:
        header = json.loads(_b64d(h64))
        claims = json.loads(_b64d(p64))
    except ValueError:
        raise TokenError("malformed_token") from None
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise TokenError("malformed_token")
    if header.get("alg") != "RS256" or "crit" in header:
        raise TokenError("bad_algorithm")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise TokenError("unknown_signing_key")
    _verify_rs256(jwks_cache.key(cfg.jwks_url, kid), f"{h64}.{p64}".encode("ascii"), _b64d(s64))

    now = time.time() if now is None else now
    if claims.get("iss") not in cfg.issuers:
        raise TokenError("wrong_issuer")
    aud = claims.get("aud")
    if isinstance(aud, list):
        if cfg.client_id not in aud or (len(aud) > 1 and claims.get("azp") != cfg.client_id):
            raise TokenError("wrong_audience")
    elif aud != cfg.client_id:
        raise TokenError("wrong_audience")
    for name in ("exp", "iat"):
        if not isinstance(claims.get(name), (int, float)) or isinstance(claims.get(name), bool):
            raise TokenError("malformed_token")
    if claims["exp"] <= now - CLOCK_SKEW_SECONDS:
        raise TokenError("token_expired")
    if claims["iat"] > now + CLOCK_SKEW_SECONDS:
        raise TokenError("token_not_yet_valid")
    nbf = claims.get("nbf")
    if nbf is not None:
        if not isinstance(nbf, (int, float)) or isinstance(nbf, bool):
            raise TokenError("malformed_token")
        if nbf > now + CLOCK_SKEW_SECONDS:
            raise TokenError("token_not_yet_valid")
    got = claims.get("nonce")
    if not isinstance(got, str) or not hmac.compare_digest(got.encode(), nonce.encode()):
        raise TokenError("nonce_mismatch")
    return claims


@dataclass(frozen=True)
class Identity:
    provider: str
    subject: str
    email: str
    name: str
    idp_role: str  # "admin" | "viewer" | "" (Entra app roles)


def identity_from_claims(provider: str, claims: dict) -> Identity:
    s = get_settings()
    name = claims.get("name") if isinstance(claims.get("name"), str) else ""
    if provider == "entra":
        if claims.get("tid") != s.sso_entra_tenant_id.strip().lower():
            raise TokenError("wrong_tenant")
        if claims.get("ver") != "2.0":
            raise TokenError("wrong_token_version")
        idp = claims.get("idp")
        if idp is not None and idp not in provider_config("entra").issuers:
            raise TokenError("guest_account")
        if claims.get("acct") in (1, "1"):  # optional claim: 0 member, 1 guest
            raise TokenError("guest_account")
        subject = claims.get("oid")
        # The UPN; the "email" claim is user-editable and unverified in Entra, so it is ignored.
        email = claims.get("preferred_username")
        if not isinstance(subject, str) or not subject:
            raise TokenError("missing_subject")
        if not isinstance(email, str) or not EMAIL_RE.match(email.strip()):
            raise TokenError("missing_email")
        roles = claims.get("roles") if isinstance(claims.get("roles"), list) else []
        idp_role = ""
        if s.sso_entra_viewer_role and s.sso_entra_viewer_role in roles:
            idp_role = "viewer"
        if s.sso_entra_admin_role and s.sso_entra_admin_role in roles:
            idp_role = "admin"
        return Identity("entra", subject, email.strip().lower(), name, idp_role)
    if provider == "google":
        hd = claims.get("hd")
        if not isinstance(hd, str) or hd.lower() not in hosted_domains():
            raise TokenError("wrong_hosted_domain")
        email = claims.get("email")
        if not isinstance(email, str) or not EMAIL_RE.match(email.strip()):
            raise TokenError("missing_email")
        verified = claims.get("email_verified")
        if not (verified is True or verified == "true"):  # not 1, "1" or "True"
            raise TokenError("email_not_verified", email.strip().lower())
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject:
            raise TokenError("missing_subject")
        return Identity("google", subject, email.strip().lower(), name, "")
    raise TokenError("unknown_provider")


# ---- token endpoint --------------------------------------------------------------------------


def _entra_client_assertion(token_url: str) -> str:
    """private_key_jwt (PS256, x5t#S256), same as directory sync but with the sign-in app."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    s = get_settings()
    try:
        pem = Path(s.sso_entra_client_cert_path or "").read_bytes()
        password = _secret(s.sso_entra_client_cert_password).encode() or None
        key = serialization.load_pem_private_key(pem, password=password)
        cert = x509.load_pem_x509_certificate(pem)
    except (OSError, ValueError, TypeError):
        raise TokenError("client_credential_unusable") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise TokenError("client_credential_unusable")
    thumb = _b64url(hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).digest())
    now = int(time.time())
    client_id = s.sso_entra_client_id.strip()
    claims = {"aud": token_url, "iss": client_id, "sub": client_id, "jti": str(uuid.uuid4()),
              "nbf": now, "iat": now, "exp": now + 300}
    header = {"alg": "PS256", "typ": "JWT", "x5t#S256": thumb}
    signing_input = (_b64url(json.dumps(header, separators=(",", ":")).encode()) + "."
                     + _b64url(json.dumps(claims, separators=(",", ":")).encode()))
    sig = key.sign(signing_input.encode("ascii"),
                   padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=hashes.SHA256().digest_size),
                   hashes.SHA256())
    return signing_input + "." + _b64url(sig)


def exchange_code(cfg: ProviderConfig, code: str, verifier: str) -> str:
    s = get_settings()
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(cfg.name),
        "client_id": cfg.client_id,
        "code_verifier": verifier,
    }
    if cfg.name == "entra":
        form["scope"] = SCOPES["entra"]
        if s.sso_entra_client_cert_path:
            form["client_assertion_type"] = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
            form["client_assertion"] = _entra_client_assertion(cfg.token_url)
        else:
            form["client_secret"] = _secret(s.sso_entra_client_secret)
    else:
        form["client_secret"] = _secret(s.sso_google_client_secret)
    try:
        with http_client_factory() as client:
            res = client.post(cfg.token_url, data=form, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        raise TokenError("token_endpoint_unreachable") from None
    if res.status_code != 200:
        raise TokenError(f"token_exchange_failed:{_safe_error(res)}")
    try:
        id_token = res.json().get("id_token")
    except (ValueError, AttributeError):
        id_token = None
    # The access token in the same response is never read, stored or logged.
    if not isinstance(id_token, str):
        raise TokenError("no_id_token")
    return id_token


# ---- roles and identity pins -----------------------------------------------------------------


def resolve_role(db: Session, email: str, idp_role: str = "") -> str | None:
    if email in env_admins():
        return "admin"
    row = db.get(models.ConsoleUser, email)
    found = {row.role if row else "", idp_role or ""}
    if "admin" in found:
        return "admin"
    if "viewer" in found:
        return "viewer"
    return None


def _check_pin(db: Session, ident: Identity) -> None:
    pin = db.get(models.SsoIdentity, (ident.provider, ident.email))
    if pin is None:
        db.add(models.SsoIdentity(provider=ident.provider, email=ident.email, subject=ident.subject,
                                  created_at=time.time()))
        return
    if not hmac.compare_digest(pin.subject.encode(), ident.subject.encode()):
        raise TokenError("identity_changed", ident.email)


# ---- audit -----------------------------------------------------------------------------------


def _audit(db: Session, action: str, detail: str, actor: str) -> None:
    org = services.get_or_bootstrap_org(db)
    db.add(models.AuditEvent(organization_id=org.id, actor=actor[:200], action=action, detail=detail[:2000]))


_unbound_failures: deque[float] = deque()
_unbound_lock = threading.Lock()


def _unbound_audit_allowed() -> bool:
    now = time.time()
    with _unbound_lock:
        while _unbound_failures and now - _unbound_failures[0] > 60:
            _unbound_failures.popleft()
        if len(_unbound_failures) >= UNBOUND_FAILURE_AUDITS_PER_MINUTE:
            return False
        _unbound_failures.append(now)
        return True


@event.listens_for(models.AuditEvent, "before_insert")
def _named_actor(_mapper, _connection, target: models.AuditEvent) -> None:
    """Every audit event written during a signed-in request names the person."""
    actor = current_actor.get()
    if actor and target.actor in (None, "", "it-admin"):
        target.actor = actor[:200]


# ---- login flow ------------------------------------------------------------------------------


# The session cookie is Strict: no cross-site request (link, image, form) ever carries it, so
# even a GET with a side effect (/api/export/all writes an audit row) can't be triggered from
# another site. The login-binding cookie must stay Lax: the IdP's redirect back to
# /auth/callback is a cross-site top-level GET and has to carry it. The callback sets the
# Strict session cookie on its own response, which browsers accept; the page it redirects to
# then calls /auth/me same-origin, which carries it.
COOKIE_SAMESITE = {SESSION_COOKIE: "strict", LOGIN_COOKIE: "lax"}


def _cookie(response: Response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(name, value, max_age=max_age, path="/", secure=True, httponly=True,
                        samesite=COOKIE_SAMESITE[name])


def _clear_cookie(response: Response, name: str) -> None:
    response.delete_cookie(name, path="/", secure=True, httponly=True, samesite=COOKIE_SAMESITE[name])


# bucket -> start times in the window, least recently used first (an allowed start moves its
# buckets to the end), so the front is what to drop when LOGIN_RATE_MAX_TRACKED_IPS is reached.
_login_starts: OrderedDict[str, deque] = OrderedDict()
_login_lock = threading.Lock()


IPV6_BUCKET_PREFIX = 64
# Why /56 for the wider bucket: it is the most common delegation to one customer site (RIPE-690
# recommends /56 or /48 per end site; many ISPs and cloud providers hand out a /56), so a
# client that owns a /56 can mint 256 /64s and would otherwise get 256 per-/64 quotas. A /48
# would also catch that, but at ISPs that delegate /56 it would lump up to 256 unrelated
# customers into one quota and lock real admins out. /56 caps one site at
# LOGIN_STARTS_PER_IPV6_WIDE pending logins without that collateral damage.
IPV6_WIDE_BUCKET_PREFIX = 56
# Why also /48: it is the other common end-site size (RIPE-690), and a client holding a /48 could
# otherwise rotate through 256 /56s, each with its own quota (9 /56s x 2 /64s got 540 starts
# through and evicted a real user's pending login). The /48 quota is larger than the /56 one
# (LOGIN_STARTS_PER_IPV6_SITE), so customers of an ISP that hands out /56s from a shared /48
# still have room; the pending-login partitioning in start_login protects them if it's exhausted.
IPV6_SITE_BUCKET_PREFIX = 48


def _strip_port(host: str) -> str:
    """'a.b.c.d:port' -> 'a.b.c.d', '[v6]:port' or '[v6]' -> 'v6'. A bare IPv6 address (two or
    more colons) is left alone. Proxy-supplied client addresses can carry either form."""
    host = host.strip()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 0 else host
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


def _client_ip(request: Request) -> str:
    """The rate-limit bucket for the client address.

    request.client is the direct peer. Behind a reverse proxy, run uvicorn with
    --proxy-headers --forwarded-allow-ips=<proxy IP> (never *) so this is the real client
    (setup guide 6.5).
    IPv6 clients are bucketed by /64: one site or host normally gets a whole /64 and can rotate
    through its addresses for free, so per-address limits would let one client multiply its quota
    and push real users' pending logins out of the MAX_PENDING_LOGINS cap. IPv4-mapped IPv6 counts
    as the IPv4 address. Brackets and a :port are stripped first ('a.b.c.d:port', '[::1]:port'),
    so the port never splits one client into many buckets. Anything that doesn't parse is used
    as-is."""
    host = (request.client.host if request.client else "") or "unknown"
    # Real requests carry headers. Behind a configured proxy, use the browser address
    # from app.proxy instead of the proxy's own address. Test doubles without headers
    # keep the direct peer, including a port, so the parsing below still applies.
    if getattr(request, "headers", None) is not None:
        from app.proxy import client_ip

        host = client_ip(request) or host
    try:
        addr = ipaddress.ip_address(_strip_port(host).split("%", 1)[0])
    except ValueError:
        return host
    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, IPV6_BUCKET_PREFIX), strict=False))
    return str(addr)


def _rate_buckets(ip: str) -> list[tuple[str, int]]:
    """(bucket, limit) pairs one login start counts against, narrowest first: the _client_ip
    bucket, plus the enclosing /56 and /48 for an IPv6 client. A start is allowed only if every
    bucket has room. The last (widest) bucket is also the pending-login partition."""
    buckets = [(ip, LOGIN_STARTS_PER_IP)]
    try:
        net = ipaddress.ip_network(ip, strict=False)
    except ValueError:
        return buckets
    if net.version == 6:
        for prefix, limit in ((IPV6_WIDE_BUCKET_PREFIX, LOGIN_STARTS_PER_IPV6_WIDE),
                              (IPV6_SITE_BUCKET_PREFIX, LOGIN_STARTS_PER_IPV6_SITE)):
            if net.prefixlen > prefix:
                buckets.append((str(net.supernet(new_prefix=prefix)), limit))
    return buckets


PENDING_PARTITION_KEY_PURPOSE = "sso/pending-partition"


def _pending_partition(ip: str) -> str:
    """The pending-login partition for a client: HMAC-SHA256 of its widest rate-limit bucket (the
    IPv4 address, or the IPv6 /48) under a key derived from the per-install secret
    (app/install_key.py), so the table never stores a raw address.

    Why keyed, not a plain SHA-256: there are only 2^32 IPv4 addresses, so an unsalted hash in a
    copied database reverses to the address in minutes. Without the key file the value is a
    pseudonym that can't be tested against candidate addresses. Rows written before this change
    held the plain hash; they expire within LOGIN_TTL_SECONDS (10 minutes) and just form their
    own partitions until then, so there is no migration."""
    key = install_key.derive_key(PENDING_PARTITION_KEY_PURPOSE)
    return hmac.new(key, _rate_buckets(ip)[-1][0].encode(), hashlib.sha256).hexdigest()


def _over_tracking_cap(new: int) -> bool:
    """Would adding `new` buckets take _login_starts past its cap? (Caller holds _login_lock.)"""
    return len(_login_starts) + new > LOGIN_RATE_MAX_TRACKED_IPS


def _make_tracking_room(new: int, own: set[str], now: float) -> None:
    """Pop entries off the front of _login_starts until `new` more fit, and keep popping while
    the front entry is stale. (Caller holds _login_lock.)

    Why the front: only an allowed start adds or touches an entry, and it stamps it with `now`
    and moves it to the end, so the table is ordered by last start. The front is therefore the
    stalest entry, and expired entries all sit before live ones: popping from the front drops
    expired ones first and then the least recently used. Each entry is popped at most once per
    insertion, so this is O(1) amortized and never copies or scans the table under the global
    lock (it used to build two full lists of up to 10,000 keys per call).

    Never the requester's own buckets (at most 3): they are set aside and put back at the
    front, so a client can't reset its own count by forcing evictions. Forgetting someone
    else's bucket only resets that bucket's count; the pending-login partitioning in start_login
    still keeps a flood from evicting real users' logins."""
    aside: list[tuple[str, deque]] = []
    try:
        while _login_starts:
            key = next(iter(_login_starts))
            q = _login_starts[key]
            stale = not q or now - q[-1] > LOGIN_RATE_WINDOW_SECONDS
            if not stale and not _over_tracking_cap(new + len(aside)):
                break
            del _login_starts[key]
            if key in own:
                aside.append((key, q))
    finally:
        for key, q in reversed(aside):
            _login_starts[key] = q
            _login_starts.move_to_end(key, last=False)


def _login_start_allowed(ip: str) -> bool:
    now = time.time()
    buckets = _rate_buckets(ip)
    with _login_lock:
        # Check every bucket before touching the table: a refused start adds no entry and evicts
        # nothing, so the table stays ordered by last allowed start (see _make_tracking_room).
        for key, limit in buckets:
            q = _login_starts.get(key)
            if q is None:
                continue
            while q and now - q[0] > LOGIN_RATE_WINDOW_SECONDS:
                q.popleft()
            if len(q) >= limit:
                return False  # nothing is counted unless every bucket has room
        new = sum(1 for key, _ in buckets if key not in _login_starts)
        if new and _over_tracking_cap(new):
            # Full (a wide flood): drop expired, then least recently used entries rather than
            # refuse every new address for the whole window, which used to lock real admins out.
            _make_tracking_room(new, {key for key, _ in buckets}, now)
        for key, _ in buckets:
            q = _login_starts.get(key)
            if q is None:
                q = _login_starts[key] = deque()
            q.append(now)
            _login_starts.move_to_end(key)
        return True


def _evict_pending_login(db: Session, partition: str) -> None:
    """Make room for one pending login from `partition` by deleting the oldest pending login of
    the partition holding the most (counting the new one, so ties go against the requester).

    Why partitioned eviction, not plain oldest-first or refusing new starts when full:
    - Oldest-first lets any 17 IPv4 addresses (17 x 30 starts > 500) push every real user's
      in-flight sign-in out.
    - Refusing new starts while full turns the same 17 addresses into a 10-minute sign-in outage
      for everyone.
    - Evicting from the largest partition keeps sign-in open and makes a flood evict its own
      logins first. A real user's pending login (its partition holds one or two) only goes
      once no partition holds more, so an attacker needs about MAX_PENDING_LOGINS distinct IPv4
      addresses or IPv6 /48s, each starting about one login, instead of 17.
    """
    S = models.SsoLoginState
    counts = dict(db.query(S.client_bucket, func.count()).group_by(S.client_bucket).all())
    counts[partition] = counts.get(partition, 0) + 1
    top = max(counts.values())
    if counts[partition] == top and counts[partition] > 1:
        targets = [partition]
    else:
        targets = [b for b, n in counts.items() if n == top and b != partition]
    oldest = (db.query(S.state_hash).filter(S.client_bucket.in_(targets))
              .order_by(S.created_at, S.state_hash).limit(1).scalar())
    if oldest is not None:
        db.query(S).filter(S.state_hash == oldest).delete(synchronize_session=False)


RETURN_TO_ALLOWLIST = {
    "/",
    "/#sync",
    "/#connect",
    "/#gmailPush",
    "/#serverRule",
    "/#serverRuleGoogle",
}


def normalize_return_to(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw or raw not in RETURN_TO_ALLOWLIST:
        return "/"
    return raw


def start_login(
    db: Session,
    provider: str,
    partition: str = "",
    *,
    return_to: str = "/",
    setup_test: bool = False,
    setup_session_hash: str = "",
) -> tuple[str, str]:
    """Create a pending login. Returns (IdP authorize URL, browser-binding cookie value).
    `partition` is _pending_partition(client) and decides whose login goes when the cap is full."""
    cfg = provider_config(provider)
    # Count, evict and insert in ONE write transaction, taken before the count, so concurrent
    # workers serialize here and can't both see 499 and insert two rows past the cap.
    # (The DELETE below would also take the write lock, but only as a side effect that an
    # innocent "commit after the cleanup" would undo; this states it.)
    conn = db.connection()
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:
        begin_immediate(conn)  # (if the caller is mid-write, it already holds the write lock)
    elif conn.dialect.name == "postgresql":
        # Transaction-scoped advisory lock so concurrent instances can't overshoot MAX_PENDING_LOGINS.
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _PENDING_LOGIN_LOCK_KEY})
    now = time.time()
    db.query(models.SsoLoginState).filter(models.SsoLoginState.expires_at < now).delete(synchronize_session=False)
    pending = db.query(models.SsoLoginState).count()
    for _ in range(pending - MAX_PENDING_LOGINS + 1):  # normally once, only when the cap is full
        _evict_pending_login(db, partition)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    browser = secrets.token_urlsafe(32)
    session_hash = setup_session_hash if setup_test else ""
    db.add(models.SsoLoginState(
        state_hash=_sha256(state), provider=provider, nonce=nonce,
        code_verifier=verifier, browser_hash=_sha256(browser),
        created_at=now, expires_at=now + LOGIN_TTL_SECONDS, client_bucket=partition,
        return_to=normalize_return_to(return_to),
        setup_test="1" if setup_test else "",
        setup_session_hash=session_hash,
    ))
    db.commit()
    params = {
        "client_id": cfg.client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri(provider),
        "scope": SCOPES[provider],
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64url(hashlib.sha256(verifier.encode("ascii")).digest()),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    if provider == "entra":
        params["response_mode"] = "query"
    else:
        domains = sorted(hosted_domains())
        if len(domains) == 1:
            params["hd"] = domains[0]  # a hint only; the hd claim is what is enforced
    return f"{cfg.authorize_url}?{urlencode(params)}", browser


def _consume_state(db: Session, provider: str, state: str, browser: str) -> models.SsoLoginState:
    if not state or len(state) > 200:
        raise TokenError("state_missing")
    key = _sha256(state)
    row = db.get(models.SsoLoginState, key)
    if row is None:
        raise TokenError("state_unknown")
    snapshot = models.SsoLoginState(
        state_hash=row.state_hash, provider=row.provider, nonce=row.nonce,
        code_verifier=row.code_verifier, browser_hash=row.browser_hash,
        created_at=row.created_at, expires_at=row.expires_at,
        return_to=getattr(row, "return_to", "") or "",
        setup_test=getattr(row, "setup_test", "") or "",
        setup_session_hash=getattr(row, "setup_session_hash", "") or "",
    )
    # Single use: whoever deletes the row owns the attempt (a racing replay gets rowcount 0).
    deleted = db.query(models.SsoLoginState).filter(models.SsoLoginState.state_hash == key).delete(
        synchronize_session=False)
    db.commit()
    if deleted != 1:
        raise TokenError("state_unknown")
    if not browser or not hmac.compare_digest(snapshot.browser_hash, _sha256(browser)):
        raise TokenError("state_not_bound_to_browser")
    if snapshot.provider != provider:
        raise TokenError("state_provider_mismatch")
    if snapshot.expires_at < time.time():
        raise TokenError("state_expired")
    return snapshot


def create_session(db: Session, ident: Identity) -> str:
    now = time.time()
    db.query(models.ConsoleSession).filter(
        (models.ConsoleSession.expires_at < now)
        | (models.ConsoleSession.last_seen_at < now - idle_seconds())
    ).delete(synchronize_session=False)
    token = secrets.token_urlsafe(32)
    db.add(models.ConsoleSession(
        token_hash=_sha256(token), csrf_token=secrets.token_urlsafe(32), email=ident.email,
        name=ident.name[:200], provider=ident.provider, subject=ident.subject, idp_role=ident.idp_role,
        created_at=now, last_seen_at=now, expires_at=now + max_seconds(),
    ))
    return token


@dataclass
class ConsoleAuth:
    kind: str  # "session" | "open"
    role: str = "admin"
    email: str = ""
    actor: str | None = None
    csrf_token: str = ""


def _signin_error(code: str, message: str, status: int = 401) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def load_session(db: Session, request: Request) -> tuple[models.ConsoleSession, str]:
    """The request's live session and current role, or 401. Expired/removed sessions are deleted."""
    raw = request.cookies.get(SESSION_COOKIE, "")
    if not raw or len(raw) > 200:
        raise _signin_error("signin_required", "Sign in with your administrator account.")
    if not _fetch_site_ok(request):
        raise HTTPException(403, {"code": "cross_site", "message": "Request refused: it came from another site."})
    row = db.get(models.ConsoleSession, _sha256(raw))
    if row is None:
        raise _signin_error("signin_required", "Sign in with your administrator account.")
    # A first-admin session is accepted only from its own cookie, and only while IT sign-in is off.
    if row.provider == "local":
        raise _signin_error("signin_required", "Sign in with your administrator account.")
    now = time.time()
    if now >= row.expires_at or now - row.last_seen_at >= idle_seconds():
        db.delete(row)
        db.commit()
        raise _signin_error("session_expired", "Your session expired. Sign in again.")
    role = resolve_role(db, row.email, row.idp_role)
    if role is None:
        email = row.email
        db.delete(row)
        _audit(db, "signout", f"{email}: session ended, access removed", email)
        db.commit()
        raise _signin_error("access_removed", "Your access to this console was removed.")
    if now - row.last_seen_at >= LAST_SEEN_RESOLUTION_SECONDS:
        row.last_seen_at = now
        db.commit()
    return row, role


def _fetch_site_ok(request: Request) -> bool:
    """The console only ever calls the API from its own origin (or a typed/bookmarked URL), so a
    cookie request a browser marks as coming from another site, including a sibling subdomain,
    is refused for every method. Clients that don't send the header (older browsers, scripts)
    still rely on SameSite=Strict, the CSRF token and Origin."""
    return request.headers.get("sec-fetch-site", "").lower() not in ("cross-site", "same-site")


def csrf_ok(request: Request, session: models.ConsoleSession) -> bool:
    sent = request.headers.get("x-csrf-token", "")
    if not sent or not hmac.compare_digest(sent.encode(), session.csrf_token.encode()):
        return False
    origin = request.headers.get("origin")
    if origin is not None and origin.lower() != public_origin():
        return False
    return _fetch_site_ok(request)


def authenticate_session(request: Request) -> ConsoleAuth:
    """Gate path for an SSO install without a bearer header (called in a worker thread)."""
    errors = config_errors()
    if errors:
        raise HTTPException(503, "Admin sign-in is misconfigured: " + "; ".join(errors))
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        row, role = load_session(db, request)
        if request.method.upper() not in SAFE_METHODS:
            if role != "admin":
                raise HTTPException(403, {"code": "read_only", "message": "Your role is read-only."})
            if not csrf_ok(request, row):
                raise HTTPException(403, {"code": "csrf", "message": "Request refused (CSRF check). Reload the page."})
        return ConsoleAuth(kind="session", role=role, email=row.email, actor=row.email, csrf_token=row.csrf_token)
    finally:
        db.close()


# ---- routes ----------------------------------------------------------------------------------

router = APIRouter()


def _login_response(state: str, *, account: str = "", status: int = 200, wait_seconds: int | None = None) -> HTMLResponse:
    from app.config import get_settings
    from app.login_page import render_login

    settings = get_settings()
    response = render_login(
        state=state,
        providers=[p for p in enabled_providers() if p in PROVIDERS],
        account=account,
        admin_role=settings.sso_entra_admin_role or "SignOps.Admin",
        viewer_role=settings.sso_entra_viewer_role or "SignOps.Viewer",
        wait_seconds=wait_seconds,
    )
    if status != 200:
        response.status_code = status
    return response


def _require_provider(provider: str) -> None:
    if provider not in PROVIDERS or provider not in enabled_providers():
        raise HTTPException(404, "Not found")


@router.get("/auth/config")
def auth_config() -> dict:
    enabled = sso_enabled()
    errors = config_errors() if enabled else []
    return {
        "enabled": enabled,
        "ready": enabled and not errors,
        "providers": [{"id": p, "label": PROVIDER_LABELS[p]} for p in enabled_providers() if p in PROVIDERS],
    }


@router.get("/auth/login/{provider}")
def login(provider: str, request: Request, db: Session = Depends(get_db)) -> Response:
    _require_provider(provider)
    if config_errors():
        return _login_response("misconfigured", status=503)
    client = _client_ip(request)
    try:
        # Before the rate limit, so a start that can't proceed (bad key file) isn't counted.
        partition = _pending_partition(client)
    except install_key.InstallKeyError as exc:
        # Path only, never key material; throttled, as every attempt re-reads the broken file.
        install_key.log_throttled(log, logging.ERROR, exc.path, "sign-in unavailable: %s", exc)
        return _login_response("misconfigured", status=503)
    if not _login_start_allowed(client):
        log.warning("sign-in start rate-limited")
        response = _login_response("rate_limited", status=429, wait_seconds=LOGIN_RATE_WINDOW_SECONDS)
        response.headers["Retry-After"] = str(LOGIN_RATE_WINDOW_SECONDS)
        return response
    old = request.cookies.get(SESSION_COOKIE, "")
    if old and len(old) <= 200 and _fetch_site_ok(request):
        # Starting a new sign-in ends this browser's current session (no session fixation). The
        # Strict session cookie isn't sent on the IdP's cross-site redirect to the callback, so
        # this is where the old session is still visible.
        db.query(models.ConsoleSession).filter(models.ConsoleSession.token_hash == _sha256(old)).delete(
            synchronize_session=False)
        db.commit()
    return_to = normalize_return_to(request.query_params.get("return_to"))
    # Ignore setup_test query (T4). Only a live setup session can start a bound test sign-in.
    setup_test = False
    setup_session_hash = ""
    if setup_wizard.wizard_active() and setup_wizard._setup_session_ok(request):
        setup_session_hash = setup_wizard.setup_session_hash_from_request(request)
        if setup_session_hash:
            setup_test = True
    url, browser = start_login(
        db,
        provider,
        partition,
        return_to=return_to,
        setup_test=setup_test,
        setup_session_hash=setup_session_hash,
    )
    response = RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})
    _cookie(response, LOGIN_COOKIE, browser, LOGIN_TTL_SECONDS)
    return response


def _fail(db: Session, provider: str, reason: str, email: str, bound: bool) -> HTMLResponse:
    detail = f"{provider}: {reason}" + (f" ({email})" if email else "")
    log.warning("sign-in failed: %s", detail)
    if bound or _unbound_audit_allowed():
        try:
            _audit(db, "signin_failure", detail, email or "anonymous")
            db.commit()
        except Exception:  # pragma: no cover - auditing must not mask the refusal
            db.rollback()
            log.exception("could not audit a sign-in failure")
    state = "provider_error_entra" if provider == "entra" else "provider_error_google"
    if reason == "not_authorized":
        state = "not_authorized_google" if provider == "google" else "not_authorized_entra"
    elif reason == "identity_changed":
        state = "identity_changed"
    elif reason in {"state_expired", "signin_expired"}:
        state = "signin_expired"
    elif reason.startswith("idp_error"):
        state = "provider_error_google" if provider == "google" else "provider_error_entra"
    response = _login_response(state, account=email, status=403 if bound else 400)
    if bound:  # an unbound (forged or stale) callback must not cancel a real pending login
        _clear_cookie(response, LOGIN_COOKIE)
    return response


@router.get("/auth/callback/{provider}")
def callback(provider: str, request: Request, db: Session = Depends(get_db)) -> Response:
    _require_provider(provider)
    if config_errors():
        return _login_response("misconfigured", status=503)
    q = request.query_params
    try:
        pending = _consume_state(db, provider, q.get("state", ""), request.cookies.get(LOGIN_COOKIE, ""))
    except TokenError as exc:
        return _fail(db, provider, exc.reason, "", bound=False)
    try:
        err = q.get("error")
        if err:
            raise TokenError("idp_error:" + (err if ERROR_CODE_RE.match(err) else "other"))
        code = q.get("code", "")
        if not code or len(code) > 4096:
            raise TokenError("code_missing")
        cfg = provider_config(provider)
        id_token = exchange_code(cfg, code, pending.code_verifier)
        claims = verify_id_token(cfg, id_token, pending.nonce)
        ident = identity_from_claims(provider, claims)
        role = resolve_role(db, ident.email, ident.idp_role)
        if role is None:
            raise TokenError("not_authorized", ident.email)
        _check_pin(db, ident)
        if getattr(pending, "setup_test", "") == "1":
            if role != "admin":
                raise TokenError("not_authorized", ident.email)
            session_hash = getattr(pending, "setup_session_hash", "") or ""
            if not setup_wizard.setup_session_hash_valid(db, session_hash):
                raise TokenError("signin_expired")
            if setup_wizard.setup_status(db) == setup_wizard.STATUS_COMPLETE and not setup_wizard.recovery_open(db):
                raise TokenError("signin_expired")
            if not setup_wizard.setup_mutations_allowed(db):
                raise TokenError("signin_expired")
            setup_wizard.mark_signin_verified(db, ident.email, provider)
            _audit(db, "setup_signin_verified", f"{provider}: {ident.email}", ident.email)
            db.commit()
            response = RedirectResponse("/setup", status_code=303, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
            _clear_cookie(response, LOGIN_COOKIE)
            return response
        old = request.cookies.get(SESSION_COOKIE)
        if old and len(old) <= 200:  # no session fixation: an old session in this browser ends
            db.query(models.ConsoleSession).filter(models.ConsoleSession.token_hash == _sha256(old)).delete(
                synchronize_session=False)
        token = create_session(db, ident)
        _audit(db, "signin_success", f"{provider}: {ident.email}", ident.email)
        db.commit()
    except TokenError as exc:
        db.rollback()
        return _fail(db, provider, exc.reason, exc.email, bound=True)
    dest = normalize_return_to(getattr(pending, "return_to", "/") or "/")
    response = RedirectResponse(dest, status_code=303, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    _clear_cookie(response, LOGIN_COOKIE)
    _cookie(response, SESSION_COOKIE, token, max_seconds())
    return response


@router.get("/auth/me")
def me(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    if not sso_enabled():
        raise HTTPException(404, "Admin sign-in is not enabled on this install")
    if config_errors():
        raise HTTPException(503, "Admin sign-in is misconfigured")
    row, role = load_session(db, request)
    return JSONResponse(
        {"email": row.email, "name": row.name, "provider": row.provider, "role": role,
         "csrf_token": row.csrf_token, "expires_at": row.expires_at, "idle_minutes": idle_seconds() // 60},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/auth/logout")
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    raw = request.cookies.get(SESSION_COOKIE, "")
    row = db.get(models.ConsoleSession, _sha256(raw)) if raw and len(raw) <= 200 else None
    response = Response(status_code=204)
    if row is not None:
        if not csrf_ok(request, row):
            raise HTTPException(403, {"code": "csrf", "message": "Request refused (CSRF check). Reload the page."})
        email = row.email
        db.delete(row)
        _audit(db, "signout", f"{row.provider}: {email}", email)
        db.commit()
    _clear_cookie(response, SESSION_COOKIE)
    return response


# ---- console users (role management) ---------------------------------------------------------


class RoleIn(BaseModel):
    role: str


def require_console_admin(request: Request) -> ConsoleAuth:
    auth = getattr(request.state, "console_auth", None)
    if auth is None or auth.kind != "session":
        raise HTTPException(403, {"code": "admin_required",
                                  "message": "Managing console users needs a signed-in admin."})
    if auth.role != "admin":
        raise HTTPException(403, {"code": "read_only", "message": "Only admins can manage console users."})
    return auth


def _norm_email(email: str) -> str:
    value = email.strip().lower()
    if len(value) > 320 or not EMAIL_RE.match(value) or "." not in value.split("@", 1)[1]:
        raise HTTPException(422, "Enter a valid email address")
    return value


def _guard_last_admin(db: Session, email: str, row: models.ConsoleUser | None) -> None:
    if env_admins() or row is None or row.role != "admin":
        return
    admins = db.query(models.ConsoleUser).filter(models.ConsoleUser.role == "admin").count()
    if admins <= 1:
        raise HTTPException(409, {"code": "last_admin", "message":
                                  "That's the last console admin. Add another admin first (or set SSO_ADMIN_EMAILS)."})


def _user_out(row: models.ConsoleUser) -> dict:
    return {"email": row.email, "role": row.role, "added_by": row.added_by, "updated_at": row.updated_at}


@router.get("/api/admins")
def list_console_users(db: Session = Depends(get_db), _auth: ConsoleAuth = Depends(require_console_admin)) -> dict:
    s = get_settings()
    rows = db.query(models.ConsoleUser).order_by(models.ConsoleUser.email).all()
    return {
        "sso_enabled": sso_enabled(),
        "env_admins": sorted(env_admins()),
        "users": [_user_out(r) for r in rows],
        "entra_roles": ({"admin": s.sso_entra_admin_role, "viewer": s.sso_entra_viewer_role}
                        if "entra" in enabled_providers() else None),
    }


@router.put("/api/admins/{email}")
def set_console_user(email: str, body: RoleIn, db: Session = Depends(get_db),
                     auth: ConsoleAuth = Depends(require_console_admin)) -> dict:
    email = _norm_email(email)
    if body.role not in ROLES:
        raise HTTPException(422, "role must be admin or viewer")
    if email in env_admins():
        raise HTTPException(409, {"code": "env_admin", "message": "This admin is set in SSO_ADMIN_EMAILS; change it there."})
    row = db.get(models.ConsoleUser, email)
    old = row.role if row else "none"
    if row is not None and body.role != "admin":
        _guard_last_admin(db, email, row)
    actor = auth.email or "unknown"
    if row is None:
        row = models.ConsoleUser(email=email, role=body.role, added_by=actor, updated_at=time.time())
        db.add(row)
    else:
        row.role = body.role
        row.updated_at = time.time()
    if old != body.role:
        services.audit(db, services.get_or_bootstrap_org(db).id, "console_user_set", f"{email}: {old} -> {body.role}")
    db.commit()
    return _user_out(row)


@router.delete("/api/admins/{email}")
def remove_console_user(email: str, db: Session = Depends(get_db),
                        _auth: ConsoleAuth = Depends(require_console_admin)) -> dict:
    email = _norm_email(email)
    if email in env_admins():
        raise HTTPException(409, {"code": "env_admin", "message": "This admin is set in SSO_ADMIN_EMAILS; remove it there."})
    row = db.get(models.ConsoleUser, email)
    _guard_last_admin(db, email, row)
    old = row.role if row else "none"
    if row is not None:
        db.delete(row)
    sessions = db.query(models.ConsoleSession).filter(models.ConsoleSession.email == email).delete(
        synchronize_session=False)
    pins = db.query(models.SsoIdentity).filter(models.SsoIdentity.email == email).delete(synchronize_session=False)
    services.audit(db, services.get_or_bootstrap_org(db).id, "console_user_removed",
                   f"{email} (was {old}); sessions revoked: {sessions}; identity pins cleared: {pins}")
    db.commit()
    return {"email": email, "removed": row is not None, "sessions_revoked": sessions}


@router.delete("/api/admins/{email}/pin")
def reset_identity_pin(email: str, db: Session = Depends(get_db),
                       _auth: ConsoleAuth = Depends(require_console_admin)) -> dict:
    email = _norm_email(email)
    pins = db.query(models.SsoIdentity).filter(models.SsoIdentity.email == email).delete(synchronize_session=False)
    if not pins:
        raise HTTPException(404, "No identity pin for that email")
    services.audit(db, services.get_or_bootstrap_org(db).id, "console_user_pin_reset", f"{email}: {pins} pin(s) cleared")
    db.commit()
    return {"email": email, "pins_cleared": pins}
