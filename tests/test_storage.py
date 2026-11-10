import logging

from sqlalchemy import inspect

from app.models import Account, PlaidItem


def test_migrations_create_tables(migrated):
    from app.db import get_engine

    assert {"plaid_items", "accounts", "settings", "alembic_version"} <= set(inspect(get_engine()).get_table_names())


def test_token_encryption_round_trip(env):
    from app import crypto

    token = "access-sandbox-12345678-aaaa-bbbb-cccc-1234567890ab"
    enc = crypto.encrypt(token)
    assert token not in enc
    assert crypto.decrypt(enc) == token


def test_wrong_key_fails_without_leaking(env, monkeypatch):
    from cryptography.fernet import Fernet

    from app import config, crypto

    enc = crypto.encrypt("access-sandbox-secret")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    config.get_settings.cache_clear()
    try:
        crypto.decrypt(enc)
    except ValueError as e:
        assert "secret" not in str(e) and enc not in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_account_rows_and_cascade(migrated):
    from app import crypto
    from app.db import _sessionmaker

    with _sessionmaker()() as s:
        item = PlaidItem(plaid_item_id="item-1", linked_by="me", access_token_enc=crypto.encrypt("access-sandbox-x"))
        item.accounts.append(Account(plaid_account_id="acc-1", name="Checking", type="depository", owner="me"))
        s.add(item)
        s.commit()
        s.delete(item)
        s.commit()
        assert s.query(Account).count() == 0


def test_redaction():
    from app.redact import redact

    text = (
        'token access-production-1a2b3c4d-5e6f-7a8b-9c0d-112233445566 acct 123456789012 mask 4321 '
        '"secret": "abc123" gAAAAABmZ0123456789abcdefghijklmnop'
    )
    out = redact(text)
    assert "1a2b3c4d" not in out and "123456789012" not in out and "abc123" not in out and "gAAAAABmZ0" not in out
    assert "4321" in out


def test_logs_are_redacted(caplog):
    from app.redact import RedactingFilter

    logger = logging.getLogger("t")
    caplog.handler.addFilter(RedactingFilter())
    logger.warning("failed with %s", "access-sandbox-deadbeef-0000-1111-2222-333344445555")
    assert "deadbeef" not in caplog.text


def test_backup(migrated):
    from app.backup import backup

    first = backup(keep=1)
    assert first.exists()


def test_access_log_args_redacted_but_kept_as_tuple():
    from app.redact import RedactingFilter

    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', (
        "127.0.0.1:1", "GET", "/x?t=access-sandbox-deadbeef-0000-1111-2222-333344445555", "1.1", 200), None)
    RedactingFilter().filter(rec)
    assert isinstance(rec.args, tuple) and "deadbeef" not in rec.getMessage()
