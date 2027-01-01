"""O1–O3 and related medium fixes (shared mailbox auto-sync post-build review)."""

import pytest

from app import models, services
from app.config import get_settings
from app.providers import exchange_m365_readonly as exo


@pytest.fixture()
def admin_env(monkeypatch):
    monkeypatch.setenv("SIGNOPS_ADMIN_TOKEN", "admin-token-for-tests-0123456789abcdef")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_o1_exchange_promote_only_by_external_id(client, admin_env):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        csv_shared = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            source="csv",
            external_id="",
        )
        m365 = models.Employee(
            organization_id=org.id,
            email="m365board@example.com",
            active=True,
            is_shared_mailbox=False,
            source="m365",
            external_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        )
        ea = models.Employee(
            organization_id=org.id,
            email="ea@example.com",
            active=True,
            source="m365",
            external_id="eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
        )
        db.add_all([csv_shared, m365, ea])
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "recipient_type": "SharedMailbox",
                    "delegates": ["ea@example.com"],
                },
                {
                    "smtp": "m365board@example.com",
                    "external_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "recipient_type": "SharedMailbox",
                    "delegates": ["ea@example.com"],
                },
            ],
        }
        exo.apply_delegate_snapshot(db, org, payload)
        db.commit()
        db.refresh(csv_shared)
        db.refresh(m365)
        assert csv_shared.is_shared_mailbox is True
        assert m365.is_shared_mailbox is True
        assert m365.shared_mailbox_flag_source == "exchange"
        assert services.list_shared_mailbox_delegates(db, org, csv_shared) == []
        assert len(services.list_shared_mailbox_delegates(db, org, m365)) == 1
    finally:
        db.close()


def test_o1_email_only_user_mailbox_refreshes_delegates_without_promote(client, admin_env):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        user = models.Employee(
            organization_id=org.id,
            email="ceo@example.com",
            active=True,
            source="csv",
        )
        ea = models.Employee(
            organization_id=org.id,
            email="ea@example.com",
            active=True,
            source="m365",
            external_id="eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
        )
        db.add_all([user, ea])
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "ceo@example.com",
                    "external_id": "",
                    "recipient_type": "UserMailbox",
                    "delegates": ["ea@example.com"],
                },
            ],
        }
        exo.apply_delegate_snapshot(db, org, payload)
        db.commit()
        db.refresh(user)
        assert user.is_shared_mailbox is False
        assert [d.email for d in services.list_shared_mailbox_delegates(db, org, user)] == [ea.email]
    finally:
        db.close()


def test_o2_preview_then_confirm(monkeypatch, client, admin_env):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()

    monkeypatch.setattr(
        exo,
        "fetch_delegates",
        lambda: {"ok": True, "errors": [], "skipped_unknown_delegates": 0, "mailboxes": []},
    )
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
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        for key in (exo.EXCHANGE_DELEGATES_CONFIRMED_KEY, exo.EXCHANGE_DELEGATES_PREVIEWED_KEY):
            row = db.get(models.AppMeta, key)
            if row:
                db.delete(row)
        db.commit()
        status_skip, _ss, err_skip = exo.run_exchange_delegate_step(
            db,
            org,
            lease=type("L", (), {})(),
            lease_ttl=300,
            confirm_exchange_delegates=True,
        )
        assert status_skip == "preview"
        assert err_skip and "preview" in err_skip
        status, _s, err = exo.run_exchange_delegate_step(
            db, org, lease=type("L", (), {})(), lease_ttl=300
        )
        assert status == "preview"
        assert err and "preview" in err
        assert "delegate_adds=" in err and "delegate_removes=" in err
        reviewed_fp = exo.stored_preview_fingerprint(db)
        status2, _s2, _e2 = exo.run_exchange_delegate_step(
            db,
            org,
            lease=type("L", (), {})(),
            lease_ttl=300,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=reviewed_fp,
        )
        assert status2 == "connected"
        assert db.get(models.AppMeta, exo.EXCHANGE_DELEGATES_CONFIRMED_KEY) is not None
    finally:
        db.close()
        get_settings.cache_clear()


def test_o2_delegate_removal_limit_blocks(client, admin_env):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board_ext = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        board = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            source="m365",
            external_id=board_ext,
        )
        delegates = []
        for i in range(6):
            e = models.Employee(
                organization_id=org.id,
                email=f"d{i}@example.com",
                active=True,
                source="m365",
                external_id=f"{i:08d}-0000-0000-0000-00000000000{i}",
            )
            delegates.append(e)
        db.add(board)
        db.add_all(delegates)
        db.commit()
        services.replace_shared_mailbox_delegates(db, org, board, [d.id for d in delegates])
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": board_ext,
                    "recipient_type": "SharedMailbox",
                    "delegates": [],
                },
            ],
        }
        planned, _preview, _skipped = exo.plan_exchange_delegate_apply(db, org, payload)
        removals = exo._count_delegate_removals(db, org, planned)
        assert removals == 6
        assert removals > exo.delegate_remove_limit(6)
    finally:
        db.close()


def test_o2_delegate_removal_limit_blocks_apply(monkeypatch, client, admin_env):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        board_ext = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        board = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            source="m365",
            external_id=board_ext,
        )
        delegates = []
        for i in range(6):
            e = models.Employee(
                organization_id=org.id,
                email=f"d{i}@example.com",
                active=True,
                source="m365",
                external_id=f"{i:08d}-0000-0000-0000-00000000000{i}",
            )
            delegates.append(e)
        db.add(board)
        db.add_all(delegates)
        db.commit()
        services.replace_shared_mailbox_delegates(db, org, board, [d.id for d in delegates])
        db.commit()
        monkeypatch.setattr(
            exo,
            "fetch_delegates",
            lambda: {
                "ok": True,
                "errors": [],
                "skipped_unknown_delegates": 0,
                "mailboxes": [
                    {
                        "smtp": "board@example.com",
                        "external_id": board_ext,
                        "recipient_type": "SharedMailbox",
                        "delegates": [],
                    }
                ],
            },
        )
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
        for key in (exo.EXCHANGE_DELEGATES_CONFIRMED_KEY, exo.EXCHANGE_DELEGATES_PREVIEWED_KEY):
            row = db.get(models.AppMeta, key)
            if row:
                db.delete(row)
        db.commit()
        preview_status, _ps, _pe = exo.run_exchange_delegate_step(
            db, org, lease=type("L", (), {})(), lease_ttl=300
        )
        db.commit()
        assert preview_status == "preview"
        reviewed_fp = exo.stored_preview_fingerprint(db)
        status, _s, err = exo.run_exchange_delegate_step(
            db,
            org,
            lease=type("L", (), {})(),
            lease_ttl=300,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=reviewed_fp,
        )
        db.commit()
        db.refresh(board)
        assert status == "error"
        assert err and "would remove 6" in err
        assert len(services.list_shared_mailbox_delegates(db, org, board)) == 6
        status2, _s2, err2 = exo.run_exchange_delegate_step(
            db,
            org,
            lease=type("L", (), {})(),
            lease_ttl=300,
            confirm_exchange_delegates=True,
            allow_delegate_removals=6,
            exchange_preview_fingerprint=reviewed_fp,
        )
        db.commit()
        assert status2 == "connected"
        assert err2 is None
        assert services.list_shared_mailbox_delegates(db, org, board) == []
    finally:
        db.close()
        get_settings.cache_clear()


def test_o3_link_m365_endpoint(client, admin_env):
    from tests.test_directory_sync import AUTH

    res = client.post(
        "/api/employees/import",
        headers=AUTH,
        files={"file": ("p.csv", b"email,first_name\nboard@example.com,Board\n", "text/csv")},
    )
    assert res.status_code == 200
    people = client.get("/api/employees", headers=AUTH).json()
    row = next(p for p in people if p["email"] == "board@example.com")
    patch = client.patch(
        f"/api/employees/{row['id']}",
        headers=AUTH,
        json={"is_shared_mailbox": True},
    )
    assert patch.status_code == 200
    guid = "11111111-1111-1111-1111-111111111111"
    linked = client.post(
        f"/api/employees/{row['id']}/link-m365",
        headers=AUTH,
        json={"external_id": guid.upper()},
    )
    assert linked.status_code == 200
    body = linked.json()
    assert body["source"] == "m365"
    assert body["external_id"] == guid.lower()
    assert body["shared_mailbox_flag_source"] == "manual"
    assert body["is_shared_mailbox"] is True


def test_o3_link_rejects_unshared_row(client, admin_env):
    from tests.test_directory_sync import AUTH

    res = client.post(
        "/api/employees/import",
        headers=AUTH,
        files={"file": ("p.csv", b"email,first_name\nalex@example.com,Alex\n", "text/csv")},
    )
    assert res.status_code == 200
    row = next(p for p in client.get("/api/employees", headers=AUTH).json() if p["email"] == "alex@example.com")
    linked = client.post(
        f"/api/employees/{row['id']}/link-m365",
        headers=AUTH,
        json={"external_id": "11111111-1111-1111-1111-111111111111"},
    )
    assert linked.status_code == 400
    assert "shared mailbox" in linked.json()["detail"].lower()


def test_n4_exchange_user_mailbox_clears_exchange_badge(client, admin_env):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        ext = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        emp = models.Employee(
            organization_id=org.id,
            email="board@example.com",
            active=True,
            is_shared_mailbox=True,
            shared_mailbox_flag_source="exchange",
            source="m365",
            external_id=ext,
        )
        db.add(emp)
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": ext,
                    "recipient_type": "UserMailbox",
                    "delegates": [],
                },
            ],
        }
        exo.apply_delegate_snapshot(db, org, payload)
        db.commit()
        db.refresh(emp)
        assert emp.is_shared_mailbox is False
    finally:
        db.close()


def test_r3_exchange_user_mailbox_skips_clear_when_sync_force(client, admin_env):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        ext = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        emp = models.Employee(
            organization_id=org.id,
            email="force@example.com",
            active=True,
            is_shared_mailbox=True,
            shared_mailbox_flag_source="sync",
            shared_mailbox_sync="force",
            source="m365",
            external_id=ext,
        )
        db.add(emp)
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "force@example.com",
                    "external_id": ext,
                    "recipient_type": "UserMailbox",
                    "delegates": [],
                },
            ],
        }
        exo.apply_delegate_snapshot(db, org, payload)
        db.commit()
        db.refresh(emp)
        assert emp.is_shared_mailbox is True
        assert emp.shared_mailbox_sync == "force"
    finally:
        db.close()


def test_r3_exchange_user_mailbox_skips_clear_when_sync_exclude(client, admin_env):
    import app.db as dbmod

    db = dbmod.SessionLocal()
    try:
        org = db.query(models.Organization).first()
        ext = "dddddddd-dddd-dddd-dddd-dddddddddddd"
        emp = models.Employee(
            organization_id=org.id,
            email="exclude@example.com",
            active=True,
            is_shared_mailbox=True,
            shared_mailbox_flag_source="exchange",
            shared_mailbox_sync="exclude",
            source="m365",
            external_id=ext,
        )
        db.add(emp)
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "exclude@example.com",
                    "external_id": ext,
                    "recipient_type": "UserMailbox",
                    "delegates": [],
                },
            ],
        }
        exo.apply_delegate_snapshot(db, org, payload)
        db.commit()
        db.refresh(emp)
        assert emp.is_shared_mailbox is True
        assert emp.shared_mailbox_sync == "exclude"
    finally:
        db.close()


def test_n5_plan_counts_promotion_caused_delegate_removals(client, admin_env):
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
        services.replace_shared_mailbox_delegates(db, org, board, [alex.id])
        db.commit()
        payload = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "recipient_type": "SharedMailbox",
                    "delegates": ["alex@example.com"],
                },
                {
                    "smtp": "alex@example.com",
                    "external_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "recipient_type": "SharedMailbox",
                    "delegates": [],
                },
            ],
        }
        planned, preview, _skipped = exo.plan_exchange_delegate_apply(db, org, payload)
        board_plan = next(ids for emp, ids in planned if emp.id == board.id)
        assert board_plan == []
        assert preview["delegate_removes"] >= 1
        assert exo._count_delegate_removals(db, org, planned) >= 1
    finally:
        db.close()


def test_n7_confirm_requires_matching_preview_plan(monkeypatch, client, admin_env):
    monkeypatch.setenv("M365_EXCHANGE_DELEGATE_SYNC", "1")
    monkeypatch.setenv("M365_EXCHANGE_ORGANIZATION", "example.onmicrosoft.com")
    get_settings.cache_clear()
    payloads = [
        {"ok": True, "errors": [], "skipped_unknown_delegates": 0, "mailboxes": []},
    ]

    def fetch():
        return payloads[0]

    monkeypatch.setattr(exo, "fetch_delegates", fetch)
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
        ea = models.Employee(
            organization_id=org.id,
            email="ea@example.com",
            active=True,
            source="m365",
            external_id="eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
        )
        db.add_all([board, ea])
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
        status, _s, err = exo.run_exchange_delegate_step(
            db, org, lease=type("L", (), {})(), lease_ttl=300
        )
        db.commit()
        assert status == "preview"
        reviewed_fp = exo.stored_preview_fingerprint(db)
        payloads[0] = {
            "ok": True,
            "errors": [],
            "skipped_unknown_delegates": 0,
            "mailboxes": [
                {
                    "smtp": "board@example.com",
                    "external_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "recipient_type": "SharedMailbox",
                    "delegates": ["ea@example.com"],
                }
            ],
        }
        status2, _s2, err2 = exo.run_exchange_delegate_step(
            db,
            org,
            lease=type("L", (), {})(),
            lease_ttl=300,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=reviewed_fp,
        )
        db.commit()
        assert status2 == "error"
        assert err2 and "current Exchange plan" in err2
        assert services.list_shared_mailbox_delegates(db, org, board) == []
        assert exo.run_exchange_delegate_step(
            db, org, lease=type("L", (), {})(), lease_ttl=300
        )[0] == "preview"
        current_fp = exo.stored_preview_fingerprint(db)
        status3, _s3, err3 = exo.run_exchange_delegate_step(
            db,
            org,
            lease=type("L", (), {})(),
            lease_ttl=300,
            confirm_exchange_delegates=True,
            exchange_preview_fingerprint=current_fp,
        )
        db.commit()
        assert status3 == "connected"
        assert err3 is None
        assert [d.email for d in services.list_shared_mailbox_delegates(db, org, board)] == [ea.email]
    finally:
        db.close()
        get_settings.cache_clear()


def test_m12_replace_skips_unchanged_delegates(client, admin_env):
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
        ea = models.Employee(
            organization_id=org.id,
            email="ea@example.com",
            active=True,
            source="m365",
            external_id="eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
        )
        db.add_all([board, ea])
        db.commit()
        services.replace_shared_mailbox_delegates(db, org, board, [ea.id], actor="scheduler")
        db.flush()
        event = (
            db.query(models.AuditEvent)
            .filter(models.AuditEvent.action == "shared_mailbox_delegates_set")
            .order_by(models.AuditEvent.id.desc())
            .first()
        )
        assert event is not None
        assert event.actor == "scheduler"
        before = db.query(models.AuditEvent).count()
        services.replace_shared_mailbox_delegates(db, org, board, [ea.id], actor="scheduler")
        db.flush()
        after = db.query(models.AuditEvent).count()
        assert after == before
    finally:
        db.close()


def test_scrub_jwt_in_stderr():
    token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.chSig"
    out = exo.scrub_exchange_stderr(f"bearer {token}")
    assert token not in out
    assert "[redacted]" in out


def _configure_m365(monkeypatch):
    monkeypatch.setenv("M365_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("M365_CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    monkeypatch.setenv("M365_CLIENT_SECRET", "test-secret-not-a-real-value")
    get_settings.cache_clear()


def test_r5_link_m365_rejects_empty_graph_mail_and_upn(client, admin_env, monkeypatch):
    from app.providers.directory_m365 import Microsoft365DirectoryProvider
    from tests.test_directory_sync import AUTH

    _configure_m365(monkeypatch)
    monkeypatch.setattr(
        Microsoft365DirectoryProvider,
        "lookup_user",
        lambda self, external_id: {
            "id": external_id,
            "mail": "",
            "user_principal_name": "",
        },
    )
    res = client.post(
        "/api/employees/import",
        headers=AUTH,
        files={"file": ("p.csv", b"email,first_name\nboard@example.com,Board\n", "text/csv")},
    )
    assert res.status_code == 200
    row = next(p for p in client.get("/api/employees", headers=AUTH).json() if p["email"] == "board@example.com")
    patch = client.patch(
        f"/api/employees/{row['id']}",
        headers=AUTH,
        json={"is_shared_mailbox": True},
    )
    assert patch.status_code == 200
    linked = client.post(
        f"/api/employees/{row['id']}/link-m365",
        headers=AUTH,
        json={"external_id": "11111111-1111-1111-1111-111111111111"},
    )
    assert linked.status_code == 400
    assert "no mail" in linked.json()["detail"].lower()
    after = client.get("/api/employees", headers=AUTH).json()
    still = next(p for p in after if p["id"] == row["id"])
    assert still["source"] != "m365"


def test_r10_create_shared_mailbox_verifies_graph_object(client, admin_env, monkeypatch):
    from app.providers.directory_m365 import Microsoft365DirectoryProvider
    from tests.test_directory_sync import AUTH

    _configure_m365(monkeypatch)
    guid = "aaaaaaaa-1111-2222-3333-444444444444"

    def lookup(self, external_id):
        if external_id == guid:
            return {"id": guid, "mail": "other@example.com", "user_principal_name": "other@example.com"}
        return None

    monkeypatch.setattr(Microsoft365DirectoryProvider, "lookup_user", lookup)
    mismatch = client.post(
        "/api/employees/shared-mailbox",
        headers=AUTH,
        json={"email": "board@example.com", "external_id": guid, "display_name": "Board"},
    )
    assert mismatch.status_code == 400
    missing = client.post(
        "/api/employees/shared-mailbox",
        headers=AUTH,
        json={
            "email": "board@example.com",
            "external_id": "bbbbbbbb-1111-2222-3333-444444444444",
            "display_name": "Board",
        },
    )
    assert missing.status_code == 400

    monkeypatch.setattr(
        Microsoft365DirectoryProvider,
        "lookup_user",
        lambda self, external_id: {
            "id": external_id,
            "mail": "board@example.com",
            "user_principal_name": "board@example.com",
        },
    )
    ok = client.post(
        "/api/employees/shared-mailbox",
        headers=AUTH,
        json={"email": "board@example.com", "external_id": guid, "display_name": "Board"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["email"] == "board@example.com"