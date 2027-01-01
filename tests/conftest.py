import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import os
import shutil

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings, get_settings

# Test isolation: the developer's shell and .env must not change test results (an exported
# SSO_* or leftover SIGNOPS_ADMIN_TOKEN must not change outcomes). Tests set what they need
# with monkeypatch.
ISOLATED_PREFIXES = ("SIGNOPS_", "GOOGLE_", "M365_", "GMAIL_", "DIRECTORY_")
ISOLATED_NAMES = {"ALLOWED_HOSTS"} | {name.upper() for name in Settings.model_fields}


def _isolated(name: str) -> bool:
    upper = name.upper()  # pydantic-settings matches env names case-insensitively
    return upper.startswith(ISOLATED_PREFIXES) or upper in ISOLATED_NAMES


# SIGNOPS_REQUIRE_PWSH=1 (CI and the local merge gate): a missing pwsh fails the whole run instead
# of skipping the PowerShell tests. It must be read here, before isolation deletes every SIGNOPS_*
# variable below; tests/test_server_rule.py used to read it after that, so it never took effect.
if os.environ.get("SIGNOPS_REQUIRE_PWSH") == "1" and shutil.which("pwsh") is None:
    raise pytest.UsageError("SIGNOPS_REQUIRE_PWSH=1 but pwsh is not on PATH")

Settings.model_config["env_file"] = None  # never read .env during tests
for _name in [n for n in os.environ if _isolated(n)]:
    del os.environ[_name]


@pytest.fixture(scope="session")
def _install_key_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("install-key")


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch, _install_key_dir):
    """Every test starts without SIGNOPS_*, GOOGLE_*, M365_*, GMAIL_*, DIRECTORY_*,
    ALLOWED_HOSTS or any other Settings variable, and with .env loading disabled. The
    per-install key goes to a temp dir, never the repo's data/."""
    for name in [n for n in os.environ if _isolated(n)]:
        monkeypatch.delenv(name)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setattr("app.install_key.DATA_DIR", _install_key_dir)
    # No real held-back-count timers (5 minutes, daemon) from tests; test_install_key drives them.
    monkeypatch.setattr("app.install_key._start_timer", lambda *a: None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "signops.db"
    assets = tmp_path / "assets"
    assets.mkdir()

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://testserver")

    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setattr("app.config.ASSETS_DIR", assets)

    import app.db as dbmod
    from app.db import Base

    dbmod.engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    dbmod.SessionLocal = sessionmaker(
        bind=dbmod.engine, autoflush=False, autocommit=False
    )
    Base.metadata.create_all(bind=dbmod.engine)

    monkeypatch.setattr("app.providers.assets_local.ASSETS_DIR", assets)
    monkeypatch.setattr("app.main.ASSETS_DIR", assets)
    monkeypatch.setattr("app.main.engine", dbmod.engine, raising=False)

    from app.main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client

    get_settings.cache_clear()


@pytest.fixture()
def env(client, monkeypatch):
    """Signed-in admin session client (Phase 6; replaces shared admin-token fixture)."""
    from tests.session_fixtures import enable_admin_session

    enable_admin_session(client, monkeypatch)
    yield client
    get_settings.cache_clear()


@pytest.fixture()
def admin_env(client, monkeypatch):
    """Signed-in admin session (replaces legacy SIGNOPS_ADMIN_TOKEN env fixture)."""
    from tests.session_fixtures import enable_admin_session

    enable_admin_session(client, monkeypatch)
    yield
    get_settings.cache_clear()


@pytest.fixture()
def viewer_env(client, monkeypatch):
    """Signed-in viewer session client."""
    from tests.session_fixtures import VIEWER_EMAIL, attach_csrf, configure_sso, issue_session

    configure_sso(monkeypatch, SSO_ADMIN_EMAILS="")
    issue_session(client, email=VIEWER_EMAIL, role="viewer")
    attach_csrf(client)
    yield client
    get_settings.cache_clear()
