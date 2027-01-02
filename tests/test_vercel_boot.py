"""Vercel cold start must not open the database while importing the app.

The deployment directory is read-only. The default SQLite file and sample images
go under /tmp, and the schema is created on the first request.
"""

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import choose_data_dir


def test_unwritable_app_directory_uses_tmp(tmp_path):
    locked = tmp_path / "appdata"
    locked.mkdir()
    locked.chmod(stat.S_IREAD | stat.S_IEXEC)
    try:
        chosen = choose_data_dir(locked)
    finally:
        locked.chmod(stat.S_IRWXU)
    assert chosen == Path("/tmp/signops-data")
    assert (chosen / "assets").is_dir()


def test_writable_app_directory_stays_put(tmp_path):
    assert choose_data_dir(tmp_path) == tmp_path


def test_vercel_defers_startup_until_the_first_request(monkeypatch):
    """Lifespan must not open the database. The first request does."""
    import app.main as main

    main._startup_done = False
    monkeypatch.setattr(main, "defer_startup", lambda: True)
    opened = {"n": 0}

    def counting():
        opened["n"] += 1

    monkeypatch.setattr(main, "on_startup", counting)
    monkeypatch.setattr(main.scheduler, "start", lambda *_args, **_kwargs: None)
    with TestClient(main.app) as client:
        assert opened["n"] == 0
        response = client.get("/api/health", headers={"host": "127.0.0.1:8742"})
    assert response.status_code == 200
    assert opened["n"] == 1


def test_sample_seed_survives_a_read_only_asset_directory(client, monkeypatch):
    from sqlalchemy import text

    from app import models, services
    from app.db import SessionLocal
    from app.providers.assets_local import LocalAssetProvider

    def refuse(*_args, **_kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr(LocalAssetProvider, "store", refuse)
    db = SessionLocal()
    try:
        db.execute(text("PRAGMA foreign_keys=OFF"))
        for table in (
            "audit_events",
            "signature_templates",
            "legal_notices",
            "assets",
            "organizations",
        ):
            db.execute(text(f"DELETE FROM {table}"))
        db.commit()
        org = services.get_or_bootstrap_org(db)
        db.commit()
        assert org.name == "Acme Corp"
        assert db.query(models.SignatureTemplate).filter_by(is_default=True).count() == 1
    finally:
        db.close()


def test_module_import_does_not_require_a_writable_tree():
    """The failure on Vercel was engine.connect during process startup."""
    root = Path(__file__).resolve().parents[1]
    script = (
        "import os\n"
        "os.environ['VERCEL'] = '1'\n"
        "import app.main\n"
        "print('IMPORT_OK', app.main.get_settings().database_url)\n"
        "print('STARTED', app.main._startup_done)\n"
    )
    env = os.environ.copy()
    env["VERCEL"] = "1"
    env.pop("DATABASE_URL", None)
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "IMPORT_OK" in completed.stdout
    assert "STARTED False" in completed.stdout
    # VERCEL=1 keeps the default SQLite file off the function bundle.
    assert "sqlite:////tmp/signops-data/signops.db" in completed.stdout
