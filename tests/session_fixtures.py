"""Signed-in console session helpers for Phase 6 (replaces shared admin-token AUTH)."""

from __future__ import annotations

import secrets
import time

from app import models, sso
from app.config import get_settings

ADMIN_EMAIL = "admin@example.org"
VIEWER_EMAIL = "viewer@example.org"
SESSION = sso.SESSION_COOKIE

# Minimal Google SSO env that passes config_errors() for https://testserver.
DEFAULT_SSO_ENV = {
    "PUBLIC_BASE_URL": "https://testserver",
    "SSO_PROVIDERS": "google",
    "SSO_GOOGLE_CLIENT_ID": "1234567890-abc.apps.googleusercontent.com",
    "SSO_GOOGLE_CLIENT_SECRET": "google-test-secret",
    "SSO_GOOGLE_HOSTED_DOMAINS": "example.org",
    "SSO_ADMIN_EMAILS": ADMIN_EMAIL,
}


def configure_sso(monkeypatch, **extra) -> None:
    values = dict(DEFAULT_SSO_ENV)
    values.update(extra)
    for key, value in values.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, str(value))
    get_settings.cache_clear()


def issue_session(
    client,
    *,
    email: str = ADMIN_EMAIL,
    role: str = "admin",
    provider: str = "google",
    subject: str | None = None,
) -> str:
    """Insert a ConsoleSession and attach the Secure session cookie to the test client."""
    import app.db as dbmod

    client.base_url = "https://testserver"
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    now = time.time()
    db = dbmod.SessionLocal()
    try:
        db.add(models.ConsoleSession(
            token_hash=sso._sha256(token),
            csrf_token=csrf,
            email=email.lower(),
            name=email.split("@", 1)[0],
            provider=provider,
            subject=subject or f"sub-{email}",
            idp_role=role,
            created_at=now,
            last_seen_at=now,
            expires_at=now + sso.max_seconds(),
        ))
        if role in {"admin", "viewer"} and email.lower() not in {
            e.lower() for e in (get_settings().sso_admin_emails or "").split(",") if e.strip()
        }:
            row = db.get(models.ConsoleUser, email.lower())
            if row is None:
                db.add(models.ConsoleUser(email=email.lower(), role=role, added_by="tests", updated_at=now))
            else:
                row.role = role
                row.updated_at = now
        db.commit()
    finally:
        db.close()
    client.cookies.set(SESSION, token)
    attach_csrf(client)
    return token


def csrf_headers(client) -> dict[str, str]:
    me = client.get("/auth/me")
    assert me.status_code == 200, me.text
    return {"X-CSRF-Token": me.json()["csrf_token"]}


def attach_csrf(client):
    """Add the session CSRF header on unsafe methods unless the caller already set one."""
    if getattr(client, "_signops_csrf_attached", False):
        return client
    original = client.request

    def request(method, url, **kwargs):
        if getattr(client, "_signops_csrf_attached", False) and str(method).upper() not in {"GET", "HEAD", "OPTIONS"}:
            headers = dict(kwargs.pop("headers", None) or {})
            if not any(key.lower() == "x-csrf-token" for key in headers):
                headers.update(csrf_headers(client))
            kwargs["headers"] = headers
        return original(method, url, **kwargs)

    client.request = request
    client._signops_csrf_attached = True
    return client


def enable_admin_session(client, monkeypatch, **extra) -> None:
    """Configure Google SSO, issue an admin session, and attach CSRF for writes."""
    from app import setup_wizard
    import app.db as dbmod

    configure_sso(monkeypatch, **extra)
    db = dbmod.SessionLocal()
    try:
        setup_wizard.migrate_phase6(db)
        db.commit()
    finally:
        db.close()
    issue_session(client)
