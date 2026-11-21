import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from app.models import PlaidItem, SyncRun, Transaction
from app.plaid_client import PlaidClient, get_plaid
from tests.conftest import ME
from tests.fake_plaid import FakePlaid, txn
from tests.test_linking import as_, link, session


@pytest.fixture
def fake():
    return FakePlaid()


@pytest.fixture
def plaid(plaid_env, fake):
    from app.config import get_settings

    return PlaidClient(get_settings(), transport=fake.transport(), sleep=lambda s: None)


@pytest.fixture
def web(plaid_env, plaid):
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_plaid] = lambda: plaid
    return TestClient(app, client=("127.0.0.1", 1))


def item_state(fake):
    return next(iter(fake.items.values()))


def do_sync(plaid, trigger="cli"):
    from app.sync import run_sync

    with session() as s:
        run = run_sync(s, plaid, trigger)
        return run.ok, run.summary


def txns():
    with session() as s:
        return {t.plaid_transaction_id: (t.amount, t.category, t.excluded, t.merchant) for t in s.query(Transaction)}


def test_initial_sync_with_pages_then_changes(web, fake, plaid):
    link(web, ME)
    st = item_state(fake)
    chk, cc = (a["account_id"] for a in st["accounts"])
    st["sync_pages"] = [
        {"added": [txn("t1", cc, 84.12, "TRADER JOE S #552", primary="FOOD_AND_DRINK", detailed="FOOD_AND_DRINK_GROCERIES"),
                   txn("t2", cc, 3.75, "PAYRANGE 1234")]},
        {"added": [txn("t3", chk, 500.0, "CHASE CREDIT CRD AUTOPAY", primary="LOAN_PAYMENTS",
                       detailed="LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"),
                   txn("t4", cc, -500.0, "AUTOMATIC PAYMENT - THANK YOU", date="2026-10-15")]},
    ]
    ok, summary = do_sync(plaid)
    assert ok and "4 new" in summary
    t = txns()
    assert t["t1"] == (84.12, "Groceries", False, "Trader Joe S")
    assert t["t2"][1] == "Household"
    assert t["t3"][2] and t["t4"][2]  # card payment, both sides
    with session() as s:
        assert s.query(PlaidItem).one().transactions_cursor == "2"

    st["sync_pages"].append({
        "modified": [txn("t1", cc, 90.00, "TRADER JOE S #552", primary="FOOD_AND_DRINK", detailed="FOOD_AND_DRINK_GROCERIES")],
        "removed": [{"transaction_id": "t2"}],
    })
    ok, summary = do_sync(plaid)
    assert ok and "1 changed" in summary and "1 removed" in summary
    t = txns()
    assert t["t1"][0] == 90.0 and "t2" not in t
    # Only the new page was requested: the cursor was used.
    assert [b.get("cursor") for p, b in fake.calls if p == "/transactions/sync"][-1] == "2"


def test_mutation_during_pagination_restarts(web, fake, plaid):
    link(web, ME)
    st = item_state(fake)
    st["sync_pages"] = [{"added": [txn("t1", st["accounts"][1]["account_id"], 5.0, "CAFE")]}]
    st["mutate_once"] = True
    ok, _ = do_sync(plaid)
    assert ok and "t1" in txns()


def test_login_needing_reauth_is_flagged_and_others_continue(web, fake, plaid):
    link(web, ME, "ins_1")
    link(web, ME, "ins_2")
    first, second = list(fake.items.values())
    first["login_required"] = True
    second["sync_pages"] = [{"added": [txn("t9", second["accounts"][1]["account_id"], 12.0, "CAFE")]}]
    ok, summary = do_sync(plaid)
    assert not ok and "needs login" in summary and "t9" in txns()
    with session() as s:
        assert sorted(i.status for i in s.query(PlaidItem)) == ["ok", "reauth_required"]


def test_login_without_transactions_is_skipped_quietly(web, fake, plaid):
    link(web, ME)
    item_state(fake)["no_transactions"] = True
    ok, _ = do_sync(plaid)
    assert ok


def test_only_one_sync_at_a_time(web, plaid):
    from app.sync import SyncBusy, _lock

    with _lock():
        with pytest.raises(SyncBusy):
            do_sync(plaid)


def test_sync_now_endpoint(web, monkeypatch):
    from app import sync

    started = []
    monkeypatch.setattr(sync, "start_background", lambda trigger: started.append(trigger) or True)
    r = web.post("/api/sync", headers=as_(ME))
    assert r.json()["started"] and started == ["manual"]
    assert web.post("/api/sync", headers={"Tailscale-User-Login": ME}).status_code == 403  # CSRF
    assert web.get("/api/sync", headers=as_(ME)).json()["running"] is False


def test_sync_now_runs_in_background(web, fake, plaid, monkeypatch):
    import time

    from app import sync

    monkeypatch.setattr(sync, "get_plaid", lambda: plaid)
    link(web, ME)
    assert web.post("/api/sync", headers=as_(ME)).json()["started"]
    for _ in range(50):
        if not web.get("/api/sync", headers=as_(ME)).json()["running"]:
            break
        time.sleep(0.1)
    with session() as s:
        assert s.query(SyncRun).one().ok
    # A second click straight away is refused politely.
    assert web.post("/api/sync", headers=as_(ME)).json()["started"] is False


def test_cli_uncategorized_and_add_rule(web, fake, plaid, monkeypatch):
    from app import cli
    from app import plaid_client

    link(web, ME)
    st = item_state(fake)
    st["sync_pages"] = [{"added": [txn("t1", st["accounts"][1]["account_id"], 42.0, "SOME NEW SHOP 123")]}]
    do_sync(plaid)
    r = CliRunner().invoke(cli.app, ["uncategorized"])
    assert "Some New Shop" in r.output
    r = CliRunner().invoke(cli.app, ["add-rule", "some new shop", "Shopping"])
    assert r.exit_code == 0 and "1 transaction" in r.output
    assert txns()["t1"][1] == "Shopping"
    assert "Everything is categorized" in CliRunner().invoke(cli.app, ["uncategorized"]).output
    r = CliRunner().invoke(cli.app, ["add-rule", "another", "Pets"])
    assert "New category: Pets" in r.output


def test_seed_data_present(migrated):
    from app.models import Category, CategoryRule

    with session() as s:
        assert s.query(Category).count() == 13
        assert {r.pattern for r in s.query(CategoryRule)} >= {"payrange", "costco", "allstate", "chargepoint"}


def test_next_run_time():
    from datetime import datetime

    from app.sync import seconds_until

    assert seconds_until(5, datetime(2026, 11, 11, 4, 0)) == 3600
    assert seconds_until(5, datetime(2026, 11, 11, 6, 0)) == 23 * 3600


def test_cli_summary(web, fake, plaid):
    from datetime import date

    from app import cli

    assert "No transactions" in CliRunner().invoke(cli.app, ["summary"]).output
    link(web, ME)
    st = item_state(fake)
    cc = st["accounts"][1]["account_id"]
    m = date.today().replace(day=1)
    prev = (m.replace(day=1) - __import__("datetime").timedelta(days=1)).replace(day=10).isoformat()
    st["sync_pages"] = [{"added": [txn("t1", cc, 84.12, "TRADER JOE S", date=prev, primary="FOOD_AND_DRINK", detailed="FOOD_AND_DRINK_GROCERIES"),
                                   txn("t2", cc, -500.0, "AUTOMATIC PAYMENT - THANK YOU", date=prev)]}]
    do_sync(plaid)
    out = CliRunner().invoke(cli.app, ["summary"]).output
    assert "2 transactions" in out and "Groceries" in out and "84.12" in out and "card payment" in out


def test_reset_plaid_data_keeps_rules_and_settings(web, fake, plaid, monkeypatch):
    from app import cli, plaid_client, settings_store

    monkeypatch.setattr(plaid_client, "get_plaid", lambda: plaid)
    from app.models import Account, CategoryRule, Setting

    link(web, ME)
    st = item_state(fake)
    st["sync_pages"] = [{"added": [txn("t1", st["accounts"][1]["account_id"], 5.0, "CAFE")]}]
    do_sync(plaid)
    with session() as s:
        settings_store.set_value(s, "home_value", "640000")
        s.commit()
        rules = s.query(CategoryRule).count()
    r = CliRunner().invoke(cli.app, ["reset-plaid-data"])
    assert r.exit_code == 1 and "backup" in r.output
    r = CliRunner().invoke(cli.app, ["reset-plaid-data", "--yes"])
    assert r.exit_code == 0 and "Deleted 1" in r.output
    assert not fake.items  # removed at Plaid too
    with session() as s:
        assert s.query(PlaidItem).count() == 0 and s.query(Account).count() == 0 and s.query(Transaction).count() == 0
        assert s.query(SyncRun).count() == 0
        assert s.query(CategoryRule).count() == rules and s.get(Setting, "home_value") is not None


def test_category_set_by_hand_survives_sync(web, fake, plaid):
    link(web, ME)
    st = item_state(fake)
    cc = st["accounts"][1]["account_id"]
    st["sync_pages"] = [{"added": [txn("t1", cc, 30.0, "MYSTERY SHOP")]}]
    do_sync(plaid)
    with session() as s:
        t = s.query(Transaction).filter_by(plaid_transaction_id="t1").one()
        t.manual_category = "Household"
        s.commit()
    st["sync_pages"].append({"modified": [txn("t1", cc, 31.5, "MYSTERY SHOP")]})  # the bank revises it
    do_sync(plaid)
    with session() as s:
        t = s.query(Transaction).filter_by(plaid_transaction_id="t1").one()
        assert (t.amount, t.manual_category, t.category, t.category_source) == (31.5, "Household", "Household", "manual")
