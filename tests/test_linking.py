import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import CSRF_HEADER, csrf_token_for
from app.models import Account, PlaidItem
from app.plaid_client import PlaidClient, PlaidError, get_plaid
from tests.conftest import HUSBAND, ME
from tests.fake_plaid import FakePlaid


@pytest.fixture
def plaid_env(migrated, monkeypatch):
    from app import config

    monkeypatch.setenv("PLAID_CLIENT_ID", "test-client")
    monkeypatch.setenv("PLAID_SECRET", "test-secret")
    config.get_settings.cache_clear()
    return migrated


@pytest.fixture
def fake():
    return FakePlaid()


@pytest.fixture
def app(plaid_env, fake):
    from app.config import get_settings
    from app.main import create_app

    app = create_app()
    client = PlaidClient(get_settings(), transport=fake.transport(), sleep=lambda s: None)
    app.dependency_overrides[get_plaid] = lambda: client
    return app


def as_(email):
    from app.config import get_settings

    return {"Tailscale-User-Login": email, CSRF_HEADER: csrf_token_for(email, get_settings())}


@pytest.fixture
def web(app):
    return TestClient(app, client=("127.0.0.1", 1))


def session():
    from app.db import _sessionmaker

    return _sessionmaker()()


def link(web, who, institution="ins_1"):
    tok = web.post("/api/link/token", json={"kind": "bank"}, headers=as_(who))
    assert tok.status_code == 200 and tok.json()["link_token"].startswith("link-sandbox-")
    r = web.post("/api/link/exchange", json={"public_token": f"public-sandbox-x:{institution}"}, headers=as_(who))
    assert r.status_code == 200, r.text
    return r.json()


# -- client --------------------------------------------------------------------

def test_client_retries_rate_limits_then_succeeds(plaid_env, fake):
    from app.config import get_settings

    fake.fail_next = [fake.error(429, "RATE_LIMIT_EXCEEDED", "RATE_LIMIT_EXCEEDED"), fake.error(500, "INTERNAL_SERVER_ERROR", "API_ERROR")]
    sleeps = []
    c = PlaidClient(get_settings(), transport=fake.transport(), sleep=sleeps.append)
    assert c.create_link_token("me", kind="bank")
    assert len(sleeps) == 2 and sleeps[0] < sleeps[1]


def test_client_does_not_retry_item_errors_and_redacts(plaid_env, fake):
    from app.config import get_settings

    c = PlaidClient(get_settings(), transport=fake.transport(), sleep=lambda s: None)
    with pytest.raises(PlaidError) as e:
        c.get_accounts("access-sandbox-12345678-dead-beef")
    assert e.value.error_code == "INVALID_ACCESS_TOKEN"
    assert "12345678-dead-beef" not in str(e.value)
    assert len(fake.calls) == 1


def test_client_gives_up_after_max_attempts(plaid_env, fake):
    from app.config import get_settings

    fake.fail_next = [fake.error(503, "INTERNAL_SERVER_ERROR", "API_ERROR")] * 10
    c = PlaidClient(get_settings(), transport=fake.transport(), sleep=lambda s: None)
    with pytest.raises(PlaidError):
        c.create_link_token("me", kind="bank")
    assert len(fake.calls) == 4


def test_network_errors_are_retried(plaid_env):
    from app.config import get_settings

    attempts = []

    def flaky(request):
        attempts.append(1)
        if len(attempts) < 3:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json={"link_token": "link-x"})

    c = PlaidClient(get_settings(), transport=httpx.MockTransport(flaky), sleep=lambda s: None)
    assert c.create_link_token("me", kind="bank") == "link-x"


def test_link_kinds_request_optional_products(plaid_env, fake):
    from app.config import get_settings

    c = PlaidClient(get_settings(), transport=fake.transport())
    c.create_link_token("me", kind="investments")
    body = fake.calls[-1][1]
    assert body["products"] == ["investments"] and body["optional_products"] == ["transactions"]
    assert body["user"] == {"client_user_id": "me"}


def test_not_configured(migrated):
    from app.config import get_settings

    with pytest.raises(PlaidError) as e:
        PlaidClient(get_settings()).create_link_token("me", kind="bank")
    assert e.value.error_code == "NOT_CONFIGURED"


# -- linking -------------------------------------------------------------------

def test_link_stores_encrypted_token_and_accounts(web, fake):
    r = link(web, ME)
    assert r["institution"] == "Bank ins_1" and len(r["accounts"]) == 2 and r["duplicates"] == []
    with session() as s:
        item = s.query(PlaidItem).one()
        assert item.linked_by == "me" and item.status == "ok"
        assert item.access_token_enc not in fake.items and not item.access_token_enc.startswith("access-")
        assert {a.owner for a in item.accounts} == {"me"}


def test_access_token_never_reaches_the_browser(web, fake):
    link(web, ME)
    token = next(iter(fake.items))
    page = web.get("/accounts", headers=as_(ME))
    assert page.status_code == 200 and token not in page.text and "Plaid Checking" in page.text
    again = web.post("/api/link/exchange", json={"public_token": "public-sandbox-x:ins_9"}, headers=as_(ME))
    assert "access-" not in again.text


def test_same_account_linked_twice_is_hidden(web):
    link(web, ME, "ins_1")
    r = link(web, HUSBAND, "ins_1")
    assert sorted(r["duplicates"]) == ["Plaid Checking", "Plaid Credit Card"]
    with session() as s:
        husband_accts = s.query(Account).join(PlaidItem).filter(PlaidItem.linked_by == "husband").all()
        assert all(a.hidden and a.owner == "husband" for a in husband_accts)
    other = link(web, HUSBAND, "ins_2")
    assert other["duplicates"] == []


def test_mark_account_joint_and_hidden(web):
    link(web, ME)
    with session() as s:
        acct_id = s.query(Account).first().id
    r = web.post(f"/api/accounts/{acct_id}", json={"owner": "joint"}, headers=as_(HUSBAND))
    assert r.json() == {"owner": "joint", "hidden": False}
    assert web.post(f"/api/accounts/{acct_id}", json={"owner": "nobody"}, headers=as_(ME)).status_code == 422
    assert web.post(f"/api/accounts/{acct_id}", json={"hidden": True}, headers=as_(ME)).json()["hidden"] is True


def test_changes_need_csrf(web):
    h = {"Tailscale-User-Login": ME}
    assert web.post("/api/link/token", json={"kind": "bank"}, headers=h).status_code == 403


def test_reauth_shows_reconnect_and_clears(web, fake):
    link(web, ME)
    with session() as s:
        item_id = s.query(PlaidItem).one().id
    next(iter(fake.items.values()))["login_required"] = True
    r = web.post(f"/api/items/{item_id}/refresh", headers=as_(ME))
    assert r.json()["status"] == "reauth_required"
    page = web.get("/accounts", headers=as_(ME)).text
    assert "Needs login" in page and f'data-reconnect="{item_id}"' in page

    # Update mode: the link token is created for the existing login
    assert web.post("/api/link/token", json={"item_id": item_id}, headers=as_(ME)).status_code == 200
    assert "access_token" in fake.calls[-1][1] and "products" not in fake.calls[-1][1]

    next(iter(fake.items.values()))["login_required"] = False
    assert web.post(f"/api/items/{item_id}/reconnected", headers=as_(ME)).status_code == 200
    with session() as s:
        assert s.get(PlaidItem, item_id).status == "ok"


def test_remove_item(web, fake):
    link(web, ME)
    with session() as s:
        item_id = s.query(PlaidItem).one().id
    assert web.post(f"/api/items/{item_id}/remove", headers=as_(ME)).status_code == 200
    assert fake.calls[-1][0] == "/item/remove" and not fake.items
    with session() as s:
        assert s.query(PlaidItem).count() == 0 and s.query(Account).count() == 0


def test_accounts_page_without_plaid_keys(client):
    from tests.conftest import as_user

    page = client.get("/accounts", headers=as_user(ME))
    assert page.status_code == 200 and "Plaid isn" in page.text


def test_plaid_values_are_trimmed(migrated, monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("PLAID_CLIENT_ID", ' "abc123" ')
    monkeypatch.setenv("PLAID_SECRET", "  def456  ")
    s = Settings()
    assert (s.plaid_client_id, s.plaid_secret) == ("abc123", "def456")


def test_plaid_check_command(plaid_env, fake, monkeypatch):
    from typer.testing import CliRunner

    from app import cli, plaid_client

    real = plaid_client.PlaidClient
    monkeypatch.setattr(plaid_client, "PlaidClient", lambda s, **kw: real(s, transport=fake.transport(), **kw))
    fake.route = lambda path, body: (200, {"institutions": []})
    r = CliRunner().invoke(cli.app, ["plaid-check"])
    assert r.exit_code == 0 and "OK" in r.output and "test-secret" not in r.output
    fake.fail_next = [fake.error(400, "INVALID_API_KEYS", "INVALID_INPUT")]
    r = CliRunner().invoke(cli.app, ["plaid-check"])
    assert r.exit_code == 1 and "don't match for sandbox" in r.output


def test_plaid_check_reports_redirect_problems(plaid_env, fake, monkeypatch):
    from typer.testing import CliRunner

    from app import cli, config, plaid_client

    monkeypatch.setenv("PLAID_REDIRECT_URI", "https://nas.example.ts.net/link/oauth")
    config.get_settings.cache_clear()
    real = plaid_client.PlaidClient
    monkeypatch.setattr(plaid_client, "PlaidClient", lambda s, **kw: real(s, transport=fake.transport(), **kw))
    ok = fake.route
    fake.route = lambda path, body: (200, {"institutions": []}) if path == "/institutions/get" else ok(path, body)
    r = CliRunner().invoke(cli.app, ["plaid-check"])
    assert r.exit_code == 0 and "accepted the redirect" in r.output
    fake.route = lambda path, body: (200, {"institutions": []}) if path == "/institutions/get" else fake.error(
        400, "INVALID_FIELD", "INVALID_REQUEST", "OAuth redirect URI must be configured in the developer dashboard")
    r = CliRunner().invoke(cli.app, ["plaid-check"])
    assert r.exit_code == 1 and "https://nas.example.ts.net/link/oauth" in r.output
