"""Dialect-safe DB helpers: Postgres URL normalization and SQLite-default migrate path."""

import pytest
from sqlalchemy import create_engine, text

from app.db import (
    Base,
    MIGRATION_2C,
    is_postgres_url,
    migrate,
    normalize_database_url,
)


def test_normalize_database_url_postgres_schemes():
    assert normalize_database_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_database_url("postgresql+psycopg://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_database_url("sqlite:////tmp/x.db") == "sqlite:////tmp/x.db"


def test_is_postgres_url():
    assert is_postgres_url("postgres://x")
    assert is_postgres_url("postgresql://x")
    assert is_postgres_url("postgresql+psycopg://x")
    assert not is_postgres_url("sqlite:////tmp/x.db")
    assert not is_postgres_url("")


def test_migrate_uses_inspect_and_named_binds(tmp_path):
    """Regression: migrate must not rely on sqlite_master / ? placeholders only."""
    from app import models  # noqa: F401 — register tables on Base.metadata

    path = tmp_path / "m.db"
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    migrate(eng)
    with eng.connect() as conn:
        row = conn.execute(text("SELECT value FROM app_meta WHERE key = :k"), {"k": MIGRATION_2C}).first()
        assert row is not None and row[0] == "done"


def test_install_key_shared_store_round_trip(tmp_path, monkeypatch):
    """Shared app_meta store keeps the same master when the local file is gone."""
    from app import install_key, models  # noqa: F401

    path = tmp_path / "shared.db"
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    monkeypatch.setattr("app.db.engine", eng)
    # Force the shared-store branch even though the engine is SQLite under the hood.
    monkeypatch.setattr(install_key, "_postgres_shared_store", lambda: True)
    monkeypatch.setattr(install_key, "_masters", {})
    key_file = tmp_path / "install.key"
    monkeypatch.setattr(install_key, "key_path", lambda: key_file)

    a = install_key.derive_key("sso/pending-partition")
    monkeypatch.setattr(install_key, "_masters", {})
    if key_file.exists():
        key_file.unlink()
    b = install_key.derive_key("sso/pending-partition")
    assert a == b
    with eng.connect() as conn:
        row = conn.execute(
            text("SELECT value FROM app_meta WHERE key = :k"), {"k": install_key.INSTALL_KEY_META}
        ).one()
    assert len(bytes.fromhex(row[0])) == install_key.MASTER_BYTES


def _local_postgres_url() -> str | None:
    import os

    url = (os.environ.get("SIGNOPS_TEST_POSTGRES_URL") or "").strip()
    if url:
        return url
    # Optional local smoke DB; skip in CI when Postgres is absent.
    try:
        import psycopg

        with psycopg.connect("postgresql://signops:signops@127.0.0.1:5432/signops", connect_timeout=2):
            return "postgresql://signops:signops@127.0.0.1:5432/signops"
    except Exception:
        return None


@pytest.mark.skipif(_local_postgres_url() is None, reason="local Postgres not available")
def test_postgres_migrate_and_backfill_sql():
    """Postgres rejects SQLite's ``IS NOT (SELECT ...)``; migrate must use DISTINCT FROM."""
    from app import models  # noqa: F401
    from app.db import Base, init_db, normalize_database_url
    import app.db as dbmod
    from sqlalchemy.orm import sessionmaker

    url = normalize_database_url(_local_postgres_url())
    eng = create_engine(url, pool_pre_ping=True)
    # Isolate this run: drop leftover objects from earlier failed migrates.
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    prev_engine, prev_session = dbmod.engine, dbmod.SessionLocal
    dbmod.engine = eng
    dbmod.SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    try:
        Base.metadata.create_all(bind=eng)
        migrate(eng)
        with eng.connect() as conn:
            row = conn.execute(text("SELECT value FROM app_meta WHERE key = :k"), {"k": MIGRATION_2C}).first()
            assert row is not None and row[0] == "done"
        init_db()  # second start is a no-op besides the marker check
    finally:
        dbmod.engine, dbmod.SessionLocal = prev_engine, prev_session
        eng.dispose()
