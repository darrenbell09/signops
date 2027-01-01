"""The test suite ignores the developer's environment and .env (conftest._isolated_environment)."""

import os


def test_environment_is_cleared_for_every_test():
    leaked = [n for n in os.environ if n.upper().startswith(("SIGNOPS_", "GOOGLE_", "M365_")) or n.upper() == "ALLOWED_HOSTS"]
    assert leaked == []


def test_dotenv_in_the_working_directory_is_not_read(tmp_path, monkeypatch):
    from app.config import get_settings

    (tmp_path / ".env").write_text(
        "SIGNOPS_ADMIN_TOKEN=from-dotenv-0123456789abcdef0123456789\nALLOWED_HOSTS=evil.example\n"
        "GOOGLE_CUSTOMER_ID=C0dotenv\n"
    )
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    s = get_settings()
    assert not hasattr(s, "signops_admin_token")
    assert s.allowed_hosts == ""
    # Leftover .env tokens must not become Settings fields (extra="ignore").
    assert "from-dotenv" not in repr(s)
