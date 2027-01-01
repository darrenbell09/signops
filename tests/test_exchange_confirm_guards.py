"""Regression tests for Exchange confirm, wipe, fingerprint, lease, and link guards."""

import pytest
from sqlalchemy import text

from app import leases, models, services
from app.config import get_settings
from app.providers import exchange_m365_readonly as exo


@pytest.fixture()
def admin_env(monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", "admin-token-for-tests-0123456789abcdef")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _enable_exchange(monkeypatch, payload_fn):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()
    monkeypatch.setattr(exo, "fetch_delegates", payload_fn)
    monkeypatch.setattr(exo.leases, "assert_held_in", lambda *a, **k: None)
    monkeypatch.setattr(
        exo,
        "status",
        lambda **k: exo.ExchangeStatus(
            state="unavailable",
            enabled=True,
            configured=True,
            missing=(),
            reason="",
            organization="example.onmicrosoft.com",
        ),
    )


def _clear_exchange_meta(db):
    for key in (
        exo.EXCHANGE_DELEGATES_CONFIRMED_KEY,
        exo.EXCHANGE_DELEGATES_PREVIEWED_KEY,
        exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY,
    ):
        row = db.get(models.AppMeta, key)
        if row:
            db.delete(row)
    db.commit()


def _step(db, org, **kwargs):
    status, skipped, err = exo.run_exchange_delegate_step(
        db, org, lease=type("L", (), {})(), lease_ttl=300, **kwargs
    )
    db.commit()
    return status, skipped, err


def _confirm(db, org, **kwargs):
    """Confirm with the stored preview fingerprint unless a reviewed one is supplied."""
    if kwargs.get("confirm_exchange_delegates") and "exchange_preview_fingerprint" not in kwargs:
        kwargs["exchange_preview_fingerprint"] = exo.stored_preview_fingerprint(db)
    return _step(db, org, **kwargs)


def _mailbox(email, ext, delegates, rtype="SharedMailbox"):
    return {
        "smtp": email,
        "external_id": ext,
        "recipient_type": rtype,
        "delegates": delegates,
    }


def _payload(mailboxes):
    return {
        "ok": True,
        "errors": [],
        "skipped_unknown_delegates": 0,
        "mailboxes": mailboxes,
    }


def test_blocked_confirm_does_not_mark_org_confirmed(monkeypatch, client, admin_env):
    import app.db as dbmod

    boxes = {
        "mailboxes": [
            _mailbox("board@example.com", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", []),
        ]
    }

    def fetch():
        return _payload(boxes["mailboxes"])

    _enable_exchange(monkeypatch, fetch)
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
        info = models.Employee(
            organization_id=org.id,
            email="info@example.com",
            active=True,
            is_shared_mailbox=True,
            source="m365",
            external_id="cccccccc-cccc-cccc-cccc-cccccccccccc",
        )
        delegates = []
        for i in range(6):
            emp = models.Employee(
                organization_id=org.id,
                email=f"d{i}@example.com",
                active=True,
                source="m365",
                external_id=f"{i:08d}-0000-0000-0000-00000000000{i}",
            )
            delegates.append(emp)
        db.add_all([board, info, *delegates])
        db.commit()
        services.replace_shared_mailbox_delegates(db, org, board, [d.id for d in delegates])
        db.commit()
        _clear_exchange_meta(db)
        assert _step(db, org)[0] == "preview"
        status, _s, err = _confirm(db, org, confirm_exchange_delegates=True)
        assert status == "error"
        assert err and "would remove 6" in err
        assert db.get(models.AppMeta, exo.EXCHANGE_DELEGATES_CONFIRMED_KEY) is None
        boxes["mailboxes"] = [
            _mailbox(
                "board@example.com",
                "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                [f"d{i}@example.com" for i in range(4)],
            ),
            _mailbox(
                "info@example.com",
                "cccccccc-cccc-cccc-cccc-cccccccccccc",
                [f"d{i}@example.com" for i in range(6)],
            ),
        ]
        status2, _s2, _e2 = _step(db, org)
        assert status2 == "preview"
        db.refresh(board)
        assert len(services.list_shared_mailbox_delegates(db, org, board)) == 6
        assert services.list_shared_mailbox_delegates(db, org, info) == []
    finally:
        db.close()
        get_settings.cache_clear()


def test_wipe_of_planned_mappings_ignores_unrelated_csv_mapping(
    monkeypatch, client, admin_env
):
    import app.db as dbmod

    boxes = {"mailboxes": []}

    def fetch():
        return _payload(boxes["mailboxes"])

    _enable_exchange(monkeypatch, fetch)
    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        people = []
        shared = []
        for name, ext in (
            ("board", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"),
            ("info", "cccccccc-cccc-cccc-cccc-cccccccccccc"),
            ("help", "dddddddd-dddd-dddd-dddd-dddddddddddd"),
        ):
            box = models.Employee(
                organization_id=org.id,
                email=f"{name}@example.com",
                active=True,
                is_shared_mailbox=True,
                source="m365",
                external_id=ext,
            )
            delegate = models.Employee(
                organization_id=org.id,
                email=f"{name}-ea@example.com",
                active=True,
                source="m365",
                external_id=f"{name[0]}1111111-1111-1111-1111-111111111111",
            )
            people.extend([box, delegate])
            shared.append((box, delegate, ext))
        csv_box = models.Employee(
            organization_id=org.id,
            email="csvbox@example.com",
            active=True,
            is_shared_mailbox=True,
            shared_mailbox_flag_source="manual",
            source="csv",
            external_id="",
        )
        csv_delegate = models.Employee(
            organization_id=org.id,
            email="csv-ea@example.com",
            active=True,
            source="csv",
            external_id="",
        )
        db.add_all([*people, csv_box, csv_delegate])
        db.commit()
        for box, delegate, _ext in shared:
            services.replace_shared_mailbox_delegates(db, org, box, [delegate.id])
        services.replace_shared_mailbox_delegates(db, org, csv_box, [csv_delegate.id])
        db.commit()
        boxes["mailboxes"] = [
            _mailbox(box.email, ext, [delegate.email]) for box, delegate, ext in shared
        ]
        _clear_exchange_meta(db)
        assert _step(db, org)[0] == "preview"
        assert _confirm(db, org, confirm_exchange_delegates=True)[0] == "connected"
        boxes["mailboxes"] = [
            _mailbox(box.email, ext, []) for box, _delegate, ext in shared
        ]
        status, _s, err = _step(db, org)
        assert status == "error"
        assert err and "would remove 3" in err
        for box, delegate, _ext in shared:
            db.refresh(box)
            assert [d.id for d in services.list_shared_mailbox_delegates(db, org, box)] == [
                delegate.id
            ]
        assert [d.id for d in services.list_shared_mailbox_delegates(db, org, csv_box)] == [
            csv_delegate.id
        ]
    finally:
        db.close()
        get_settings.cache_clear()


def test_confirm_without_fingerprint_errors_when_stored_preview_exists(
    monkeypatch, client, admin_env
):
    import app.db as dbmod

    def fetch():
        return _payload(
            [_mailbox("board@example.com", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", ["alice@example.com"])]
        )

    _enable_exchange(monkeypatch, fetch)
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
        _clear_exchange_meta(db)
        assert _step(db, org)[0] == "preview"
        status, _s, err = _step(db, org, confirm_exchange_delegates=True)
        assert status == "error"
        assert err and "exchange_preview_fingerprint" in err
    finally:
        db.close()
        get_settings.cache_clear()


def test_confirm_with_stale_dialog_fingerprint_repreviews(monkeypatch, client, admin_env):
    """M1: Confirm must match the fingerprint the admin reviewed, not only the latest stored hash."""
    import app.db as dbmod

    mailbox_state: list[dict] = []

    def fetch():
        return _payload([mailbox_state[0]])

    _enable_exchange(monkeypatch, fetch)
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
        bob = models.Employee(
            organization_id=org.id,
            email="bob@example.com",
            active=True,
            source="m365",
            external_id="cccccccc-cccc-cccc-cccc-cccccccccccc",
        )
        db.add_all([board, alice, bob])
        db.commit()
        _clear_exchange_meta(db)
        mailbox_state.append(
            _mailbox("board@example.com", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", ["alice@example.com"])
        )
        assert _step(db, org)[0] == "preview"
        dialog_fp = exo._meta_value(db, exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY)

        mailbox_state[0] = _mailbox(
            "board@example.com", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", ["bob@example.com"]
        )
        assert _step(db, org)[0] == "preview"
        assert services.list_shared_mailbox_delegates(db, org, board) == []

        status, _skipped, err = _step(
            db,
            org,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=dialog_fp,
        )
        assert status == "error"
        assert err and "stored preview" in err
        assert services.list_shared_mailbox_delegates(db, org, board) == []

        current_fp = exo.stored_preview_fingerprint(db)
        status, _skipped, _err = _confirm(
            db,
            org,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=current_fp,
        )
        assert status == "connected"
        bob_ids = [d.id for d in services.list_shared_mailbox_delegates(db, org, board)]
        assert bob_ids == [bob.id]
    finally:
        db.close()
        get_settings.cache_clear()


def test_confirm_stale_dialog_fingerprint_http_409(monkeypatch, client, admin_env):
    """M1 HTTP: Confirm with a reviewed fingerprint that is no longer stored returns 409."""
    from tests.test_directory_sync import AUTH, FakeProvider

    provider = FakeProvider()
    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"m365": provider})
    mailbox_state: list[dict] = []

    def fetch():
        return _payload([mailbox_state[0]])

    _enable_exchange(monkeypatch, fetch)
    import app.db as dbmod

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
        bob = models.Employee(
            organization_id=org.id,
            email="bob@example.com",
            active=True,
            source="m365",
            external_id="cccccccc-cccc-cccc-cccc-cccccccccccc",
        )
        db.add_all([board, alice, bob])
        db.commit()
        _clear_exchange_meta(db)
        mailbox_state.append(
            _mailbox(
                "board@example.com",
                "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                ["alice@example.com"],
            )
        )
        assert _step(db, org)[0] == "preview"
        dialog_fp = exo._meta_value(db, exo.EXCHANGE_DELEGATES_PREVIEW_HASH_KEY)
        mailbox_state[0] = _mailbox(
            "board@example.com",
            "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
            ["bob@example.com"],
        )
        assert _step(db, org)[0] == "preview"
    finally:
        db.close()

    refused = client.post(
        "/api/directory/sync/m365"
        f"?confirm_exchange_delegates=1&exchange_preview_fingerprint={dialog_fp}",
        headers=AUTH,
    )
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "preview_stale"
    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board = (
            db.query(models.Employee)
            .filter(models.Employee.email == "board@example.com")
            .one()
        )
        assert services.list_shared_mailbox_delegates(db, org, board) == []
    finally:
        db.close()
        get_settings.cache_clear()


def test_confirm_after_org_confirmed_stale_fingerprint_applies_nothing(
    monkeypatch, client, admin_env
):
    """L4: after first confirm, dialog Confirm still binds to the reviewed fingerprint."""
    import app.db as dbmod

    mailbox_state: list[dict] = []

    def fetch():
        return _payload([mailbox_state[0]])

    _enable_exchange(monkeypatch, fetch)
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
        bob = models.Employee(
            organization_id=org.id,
            email="bob@example.com",
            active=True,
            source="m365",
            external_id="cccccccc-cccc-cccc-cccc-cccccccccccc",
        )
        db.add_all([board, alice, bob])
        db.commit()
        _clear_exchange_meta(db)
        mailbox_state.append(
            _mailbox(
                "board@example.com",
                "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                ["alice@example.com"],
            )
        )
        assert _step(db, org)[0] == "preview"
        alice_fp = exo.stored_preview_fingerprint(db)
        assert _confirm(
            db,
            org,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=alice_fp,
        )[0] == "connected"
        assert [d.id for d in services.list_shared_mailbox_delegates(db, org, board)] == [
            alice.id
        ]

        mailbox_state[0] = _mailbox(
            "board@example.com",
            "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
            ["alice@example.com", "bob@example.com"],
        )
        preview = exo.preview_exchange_delegate_changes(db, org, fetch())
        assert preview["confirm_available"] is False
        assert any(row["delegate_email"] == "bob@example.com" for row in preview["adds"])

        status, _skipped, err = _step(
            db,
            org,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=alice_fp,
        )
        assert status == "preview"
        assert err and "current Exchange plan" in err
        assert [d.id for d in services.list_shared_mailbox_delegates(db, org, board)] == [
            alice.id
        ]
        assert exo.stored_preview_fingerprint(db) != alice_fp

        # Scheduled-style run after confirm still applies under the removal-limit guard.
        assert _step(db, org)[0] == "connected"
        ids = {d.id for d in services.list_shared_mailbox_delegates(db, org, board)}
        assert ids == {alice.id, bob.id}
    finally:
        db.close()
        get_settings.cache_clear()


def test_confirm_after_org_confirmed_stale_fingerprint_http_409(
    monkeypatch, client, admin_env
):
    """L4 HTTP: Confirm with the old alice fingerprint returns 409 and applies nothing."""
    from tests.test_directory_sync import AUTH, FakeProvider

    provider = FakeProvider()
    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"m365": provider})
    mailbox_state: list[dict] = []

    def fetch():
        return _payload([mailbox_state[0]])

    _enable_exchange(monkeypatch, fetch)
    import app.db as dbmod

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
        bob = models.Employee(
            organization_id=org.id,
            email="bob@example.com",
            active=True,
            source="m365",
            external_id="cccccccc-cccc-cccc-cccc-cccccccccccc",
        )
        db.add_all([board, alice, bob])
        db.commit()
        _clear_exchange_meta(db)
        mailbox_state.append(
            _mailbox(
                "board@example.com",
                "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                ["alice@example.com"],
            )
        )
        assert _step(db, org)[0] == "preview"
        alice_fp = exo.stored_preview_fingerprint(db)
        assert _confirm(
            db,
            org,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=alice_fp,
        )[0] == "connected"
        mailbox_state[0] = _mailbox(
            "board@example.com",
            "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
            ["alice@example.com", "bob@example.com"],
        )
        preview = client.get("/api/directory/exchange/preview", headers=AUTH)
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body["confirm_available"] is False
    finally:
        db.close()

    refused = client.post(
        "/api/directory/sync/m365"
        f"?confirm_exchange_delegates=1&exchange_preview_fingerprint={alice_fp}",
        headers=AUTH,
    )
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "preview_stale"
    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board = (
            db.query(models.Employee)
            .filter(models.Employee.email == "board@example.com")
            .one()
        )
        alice = (
            db.query(models.Employee)
            .filter(models.Employee.email == "alice@example.com")
            .one()
        )
        assert [d.id for d in services.list_shared_mailbox_delegates(db, org, board)] == [
            alice.id
        ]
        assert exo.stored_preview_fingerprint(db) != alice_fp
    finally:
        db.close()
        get_settings.cache_clear()


def test_confirm_repreviews_when_current_delegates_changed(
    monkeypatch, client, admin_env
):
    import app.db as dbmod

    def fetch():
        return _payload(
            [_mailbox("board@example.com", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", [])]
        )

    _enable_exchange(monkeypatch, fetch)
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
        alex = models.Employee(
            organization_id=org.id,
            email="alex@example.com",
            active=True,
            source="m365",
            external_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        )
        db.add_all([board, alex])
        db.commit()
        _clear_exchange_meta(db)
        assert _step(db, org)[0] == "preview"
        reviewed_fp = exo.stored_preview_fingerprint(db)
        services.replace_shared_mailbox_delegates(db, org, board, [alex.id])
        db.commit()
        status, _s, err = _step(
            db,
            org,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=reviewed_fp,
        )
        assert status == "error"
        assert err and "current Exchange plan" in err
        assert [d.id for d in services.list_shared_mailbox_delegates(db, org, board)] == [
            alex.id
        ]
        assert db.get(models.AppMeta, exo.EXCHANGE_DELEGATES_CONFIRMED_KEY) is None
    finally:
        db.close()
        get_settings.cache_clear()


def test_confirm_repreviews_when_projected_shared_flag_changes(
    monkeypatch, client, admin_env
):
    import app.db as dbmod

    boxes = {
        "mailboxes": [
            _mailbox(
                "alex@example.com",
                "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                [],
                "UserMailbox",
            ),
            _mailbox("board@example.com", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", ["alex@example.com"]),
        ]
    }

    def fetch():
        return _payload(boxes["mailboxes"])

    _enable_exchange(monkeypatch, fetch)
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
        alex = models.Employee(
            organization_id=org.id,
            email="alex@example.com",
            active=True,
            is_shared_mailbox=False,
            source="m365",
            external_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        )
        db.add_all([board, alex])
        db.commit()
        _clear_exchange_meta(db)
        assert _step(db, org)[0] == "preview"
        reviewed_fp = exo.stored_preview_fingerprint(db)
        boxes["mailboxes"] = [
            _mailbox(
                "alex@example.com",
                "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                [],
                "SharedMailbox",
            ),
            _mailbox("board@example.com", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", ["alex@example.com"]),
        ]
        status, _s, err = _step(
            db,
            org,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=reviewed_fp,
        )
        db.refresh(alex)
        assert status == "error"
        assert err and "current Exchange plan" in err
        assert alex.is_shared_mailbox is False
    finally:
        db.close()
        get_settings.cache_clear()


def test_apply_refuses_when_lease_is_lost_before_write(monkeypatch, client, admin_env):
    import app.db as dbmod

    def fetch():
        return _payload(
            [
                _mailbox(
                    "board@example.com",
                    "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    ["alex@example.com"],
                )
            ]
        )

    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()
    monkeypatch.setattr(exo, "fetch_delegates", fetch)
    monkeypatch.setattr(
        exo,
        "status",
        lambda **k: exo.ExchangeStatus(
            state="unavailable",
            enabled=True,
            configured=True,
            missing=(),
            reason="",
            organization="example.onmicrosoft.com",
        ),
    )
    calls = {"n": 0}

    def fence(*_a, **_k):
        calls["n"] += 1
        if calls["n"] >= 3:
            raise leases.LeaseLost("directory")

    monkeypatch.setattr(exo.leases, "assert_held_in", fence)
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
        alex = models.Employee(
            organization_id=org.id,
            email="alex@example.com",
            active=True,
            source="m365",
            external_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        )
        db.add_all([board, alex])
        db.commit()
        _clear_exchange_meta(db)
        monkeypatch.setattr(exo.leases, "assert_held_in", lambda *a, **k: None)
        assert _step(db, org)[0] == "preview"
        reviewed_fp = exo.stored_preview_fingerprint(db)
        monkeypatch.setattr(exo.leases, "assert_held_in", fence)
        calls["n"] = 0
        status, _s, err = _step(
            db,
            org,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=reviewed_fp,
        )
        assert status == "unavailable"
        assert err and "lease" in err
        assert services.list_shared_mailbox_delegates(db, org, board) == []
        assert db.get(models.AppMeta, exo.EXCHANGE_DELEGATES_CONFIRMED_KEY) is None
    finally:
        db.close()
        get_settings.cache_clear()


def test_link_m365_keeps_existing_template(client, admin_env):
    from tests.test_directory_sync import AUTH
    import app.db as dbmod

    res = client.post(
        "/api/employees/import",
        headers=AUTH,
        files={"file": ("p.csv", b"email,first_name\nboard@example.com,Board\n", "text/csv")},
    )
    assert res.status_code == 200
    row = next(
        p
        for p in client.get("/api/employees", headers=AUTH).json()
        if p["email"] == "board@example.com"
    )
    patch = client.patch(
        f"/api/employees/{row['id']}",
        headers=AUTH,
        json={"is_shared_mailbox": True},
    )
    assert patch.status_code == 200
    db = dbmod.SessionLocal()
    try:
        emp = db.get(models.Employee, row["id"])
        template = db.query(models.SignatureTemplate).first()
        if template is None:
            org = db.query(models.Organization).first()
            template = models.SignatureTemplate(
                organization_id=org.id, name="Pinned", is_default=False
            )
            db.add(template)
            db.commit()
            db.refresh(template)
        emp.template_id = template.id
        emp.template_source = "legacy"
        db.commit()
        pinned_id = template.id
    finally:
        db.close()
    linked = client.post(
        f"/api/employees/{row['id']}/link-m365",
        headers=AUTH,
        json={"external_id": "11111111-1111-1111-1111-111111111111"},
    )
    assert linked.status_code == 200
    db = dbmod.SessionLocal()
    try:
        emp = db.get(models.Employee, row["id"])
        assert emp.template_id == pinned_id
        assert emp.template_source == "legacy"
    finally:
        db.close()


def test_exchange_step_error_finalizes_graph_run(client, admin_env, monkeypatch):
    from tests.test_directory_sync import AUTH, FakeProvider

    provider = FakeProvider()
    monkeypatch.setattr("app.directory_sync.get_sync_providers", lambda: {"m365": provider})
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()

    def boom(db, org, lease, lease_ttl=120, **kwargs):
        db.execute(text("SELECT * FROM missing_exchange_table"))

    monkeypatch.setattr(
        "app.providers.exchange_m365_readonly.run_exchange_delegate_step",
        boom,
    )
    res = client.post("/api/directory/sync/m365", headers=AUTH)
    assert res.status_code == 200, res.text
    run = res.json()
    assert run["status"] == "success"
    assert run["exchange_status"] == "error"
    assert run["finished_at"]
    people = client.get("/api/employees", headers=AUTH).json()
    assert any(p["email"] == "alex@acme.example" for p in people)


def test_scheduled_exchange_and_graph_audits_use_scheduler_actor(
    client, admin_env, monkeypatch
):
    from app import directory_sync
    from app.providers.base import DirectoryPerson, DirectorySnapshot
    import app.db as dbmod

    class Fake:
        name = "m365"

        def fetch(self):
            return DirectorySnapshot(
                provider="m365",
                people=[
                    DirectoryPerson(
                        email="board@example.com",
                        external_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                        account_enabled=True,
                        is_shared_mailbox=False,
                    )
                ],
                groups=[],
                skipped=0,
            )

    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()
    monkeypatch.setattr(
        exo,
        "fetch_delegates",
        lambda: _payload(
            [
                _mailbox(
                    "board@example.com",
                    "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    [],
                    "UserMailbox",
                )
            ]
        ),
    )
    monkeypatch.setattr(exo, "configuration_issues", lambda s=None: [])
    monkeypatch.setattr(
        exo,
        "status",
        lambda **k: exo.ExchangeStatus(
            state="unavailable",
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
            shared_mailbox_flag_source="sync",
            source="m365",
            external_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        )
        db.add(board)
        db.commit()
        _clear_exchange_meta(db)
        run = directory_sync.run_sync(db, org, Fake(), trigger="schedule")
        assert run is not None
        events = (
            db.query(models.AuditEvent)
            .filter(
                models.AuditEvent.action.in_(
                    ("exchange_delegate_preview", "shared_mailbox_flag_changed")
                )
            )
            .all()
        )
        assert events
        assert all(event.actor == "scheduler" for event in events)
    finally:
        db.close()
        get_settings.cache_clear()


def test_grant_script_assigns_manage_as_app_after_role_checks():
    from pathlib import Path

    text = Path("scripts/grant-m365-exchange-read.ps1").read_text(encoding="utf-8")
    role_check = text.index("Could not read Exchange role assignments")
    manage = text.index("Assigning Exchange.ManageAsApp")
    member = text.index("Adding service principal to")
    assert role_check < manage < member
