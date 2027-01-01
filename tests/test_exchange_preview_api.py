"""GET /api/directory/exchange/preview and grant-script for Review delegates UI."""

import pytest

from app import models, services
from app.config import get_settings
from app.providers import exchange_m365_readonly as exo


ADMIN = "admin-token-for-tests-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {ADMIN}"}


@pytest.fixture()
def admin_env(monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", ADMIN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _payload(mailboxes):
    return {"ok": True, "errors": [], "skipped_unknown_delegates": 0, "mailboxes": mailboxes}


def test_exchange_grant_script_endpoint(client, admin_env):
    res = client.get("/api/connect/m365/exchange-grant-script", headers=AUTH)
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert "grant-m365-exchange-read.ps1" in body["path"]
    assert "Connect-ExchangeOnline" in body["script"] or "Exchange" in body["script"]
    assert "PRIVATE KEY" not in body["script"]
    assert "BEGIN RSA" not in body["script"]


def test_exchange_preview_requires_admin(client, admin_env):
    res = client.get("/api/directory/exchange/preview")
    assert res.status_code in (401, 403)


def test_exchange_preview_disabled_returns_400(client, admin_env, monkeypatch):
    monkeypatch.delenv("M365_EXCHANGE_DELEGATE_SYNC", raising=False)
    get_settings.cache_clear()
    res = client.get("/api/directory/exchange/preview", headers=AUTH)
    assert res.status_code == 400
    assert "disabled" in res.json()["detail"].lower()


def test_exchange_preview_lists_adds_and_confirm_gate(client, admin_env, monkeypatch):
    import app.db as dbmod

    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()

    def fetch():
        return _payload(
            [
                {
                    "smtp": "board@example.com",
                    "external_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "recipient_type": "SharedMailbox",
                    "delegates": ["alice@example.com"],
                }
            ]
        )

    monkeypatch.setattr(exo, "fetch_delegates", fetch)
    monkeypatch.setattr(exo.leases, "assert_held_in", lambda *a, **k: None)
    monkeypatch.setattr(
        exo,
        "status",
        lambda **k: exo.ExchangeStatus(
            state="preview",
            enabled=True,
            configured=True,
            missing=(),
            reason="",
            organization="example.onmicrosoft.com",
        ),
    )

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            source="m365",
            external_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        )
        alice = models.Employee(
            organization_id=org.id,
            email="alice@example.com",
            active=True,
            source="m365",
            external_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        )
        db.add_all([board, alice])
        db.commit()
        for key in (
            exo.EXCHANGE_DELEGATES_CONFIRMED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEWED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY,
        ):
            row = db.get(models.AppMeta, key)
            if row:
                db.delete(row)
        db.commit()

        # Seed a stored preview fingerprint via the normal step (no confirm).
        status, _skipped, _err = exo.run_exchange_delegate_step(
            db, org, lease=type("L", (), {})(), lease_ttl=300
        )
        db.commit()
        assert status == "preview"

        res = client.get("/api/directory/exchange/preview", headers=AUTH)
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["state"] == "preview"
        assert body["confirm_available"] is True
        assert body["fingerprint_matches_stored_preview"] is True
        assert body["preview_fingerprint"]
        assert body["preview_fingerprint"] == body.get("fingerprint", body["preview_fingerprint"])
        assert body["preview_fingerprint"]
        assert body["preview_fingerprint"] == exo._meta_value(
            db, exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY
        )
        assert body["preview"]["delegate_adds"] >= 1
        add = next(a for a in body["adds"] if a["delegate_email"] == "alice@example.com")
        assert add["mailbox_email"] == "board@example.com"
        assert add["permission"] == "Send As"
        # Preview must not apply delegates.
        assert services.list_shared_mailbox_delegates(db, org, board) == []
    finally:
        db.close()
        get_settings.cache_clear()


def test_exchange_preview_permission_pill_prefers_send_as(client, admin_env, monkeypatch):
    import app.db as dbmod

    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()

    def fetch():
        return {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "recipient_type": "SharedMailbox",
                    "delegates": ["alice@example.com"],
                    "permissions": [
                        {"email": "alice@example.com", "permission": "Send on Behalf"},
                        {"email": "alice@example.com", "permission": "Send As"},
                    ],
                }
            ],
        }

    monkeypatch.setattr(exo, "fetch_delegates", fetch)
    monkeypatch.setattr(exo.leases, "assert_held_in", lambda *a, **k: None)
    monkeypatch.setattr(
        exo,
        "status",
        lambda **k: exo.ExchangeStatus(
            state="preview",
            enabled=True,
            configured=True,
            missing=(),
            reason="",
            organization="example.onmicrosoft.com",
        ),
    )
    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        db.add_all(
            [
                models.Employee(
                    organization_id=org.id,
                    email="board@example.com",
                    active=True,
                    is_shared_mailbox=True,
                    source="m365",
                    external_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                ),
                models.Employee(
                    organization_id=org.id,
                    email="alice@example.com",
                    active=True,
                    source="m365",
                    external_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                ),
            ]
        )
        db.commit()
        for key in (
            exo.EXCHANGE_DELEGATES_CONFIRMED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEWED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY,
        ):
            row = db.get(models.AppMeta, key)
            if row:
                db.delete(row)
        db.commit()
        assert exo.run_exchange_delegate_step(db, org, lease=type("L", (), {})(), lease_ttl=300)[0] == "preview"
        db.commit()
        body = client.get("/api/directory/exchange/preview", headers=AUTH).json()
        add = body["adds"][0]
        assert add["permission"] == "Send As"
    finally:
        db.close()
        get_settings.cache_clear()


def test_exchange_preview_includes_user_mailbox_delegates(client, admin_env, monkeypatch):
    import app.db as dbmod

    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()

    def fetch():
        return _payload(
            [
                {
                    "smtp": "ceo@example.com",
                    "external_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
                    "recipient_type": "UserMailbox",
                    "delegates": ["alice@example.com"],
                    "permissions": [{"email": "alice@example.com", "permission": "Send on Behalf"}],
                }
            ]
        )

    monkeypatch.setattr(exo, "fetch_delegates", fetch)
    monkeypatch.setattr(exo.leases, "assert_held_in", lambda *a, **k: None)
    monkeypatch.setattr(
        exo,
        "status",
        lambda **k: exo.ExchangeStatus(
            state="preview",
            enabled=True,
            configured=True,
            missing=(),
            reason="",
            organization="example.onmicrosoft.com",
        ),
    )
    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        db.add_all(
            [
                models.Employee(
                    organization_id=org.id,
                    email="ceo@example.com",
                    active=True,
                    is_shared_mailbox=False,
                    source="m365",
                    external_id="cccccccc-cccc-cccc-cccc-cccccccccccc",
                ),
                models.Employee(
                    organization_id=org.id,
                    email="alice@example.com",
                    active=True,
                    source="m365",
                    external_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                ),
            ]
        )
        db.commit()
        for key in (
            exo.EXCHANGE_DELEGATES_CONFIRMED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEWED_KEY,
            exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY,
        ):
            row = db.get(models.AppMeta, key)
            if row:
                db.delete(row)
        db.commit()
        assert exo.run_exchange_delegate_step(db, org, lease=type("L", (), {})(), lease_ttl=300)[0] == "preview"
        db.commit()
        body = client.get("/api/directory/exchange/preview", headers=AUTH).json()
        add = next(a for a in body["adds"] if a["delegate_email"] == "alice@example.com")
        assert add["mailbox_email"] == "ceo@example.com"
        assert add["permission"] == "Send on Behalf"
        ceo = db.query(models.Employee).filter_by(email="ceo@example.com").one()
        assert ceo.is_shared_mailbox is False
        assert services.list_shared_mailbox_delegates(db, org, ceo) == []
    finally:
        db.close()
        get_settings.cache_clear()
