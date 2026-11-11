import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

ME, HUSBAND = "me@example.com", "him@example.com"


def _clear_caches() -> None:
    from app import config, db, main

    config.get_settings.cache_clear()
    db.get_engine.cache_clear()
    db._sessionmaker.cache_clear()
    main._dashboard_html.cache_clear()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # so a developer's own .env isn't read
    values = {
        "APP_ENV": "production",
        "ME_EMAIL": ME,
        "HUSBAND_EMAIL": HUSBAND,
        "SECRET_KEY": "x" * 48,
        "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "DATABASE_URL": f"sqlite:///{tmp_path}/data/test.db",
        "BACKUP_DIR": str(tmp_path / "backups"),
        "SYNC_SCHEDULE": "false",
    }
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DEV_USER_EMAIL", raising=False)
    _clear_caches()
    yield values
    _clear_caches()


@pytest.fixture
def migrated(env):
    from app.cli import migrate

    migrate()
    return env


@pytest.fixture
def plaid_env(migrated, monkeypatch):
    from app import config

    monkeypatch.setenv("PLAID_CLIENT_ID", "test-client")
    monkeypatch.setenv("PLAID_SECRET", "test-secret")
    config.get_settings.cache_clear()
    return migrated


@pytest.fixture
def client(migrated):
    from app.main import create_app

    # Requests arrive from 127.0.0.1, as they do through Tailscale Serve.
    return TestClient(create_app(), client=("127.0.0.1", 50000))


def as_user(email: str) -> dict:
    return {"Tailscale-User-Login": email}
