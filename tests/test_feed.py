import json
import re
from datetime import date
from pathlib import Path

import pytest

from app import feed, settings_store
from app.cleaning import reclassify
from app.models import Account, Holding, PlaidItem, Transaction
from tests.conftest import ME
from tests.feed_format import check
from tests.test_linking import as_, session

TODAY = date(2026, 11, 11)


def test_spec_example_passes_the_checker():
    spec = Path(__file__).resolve().parent.parent / "feed-spec.md"
    example = json.loads(re.search(r"```json\n(.*?)```", spec.read_text(), re.S).group(1))
    assert check(example) == []


@pytest.fixture
def data(migrated):
    with session() as s:
        item = PlaidItem(plaid_item_id="i1", linked_by="me", institution_name="Chase", access_token_enc="x")
        chk = Account(plaid_account_id="a1", name="Total Checking", mask="1234", type="depository", subtype="checking",
                      owner="joint", current_balance=8420.10)
        sav = Account(plaid_account_id="a2", name="Savings", type="depository", subtype="savings", owner="joint",
                      current_balance=31500)
        cc = Account(plaid_account_id="a3", name="Sapphire", mask="9876", type="credit", owner="me", current_balance=2140.0,
                     rate=22.24, payment=35)
        cc2 = Account(plaid_account_id="a4", name="Sapphire", mask="5555", type="credit", owner="husband", current_balance=10)
        k401 = Account(plaid_account_id="a5", name="Her 401(k)", type="investment", owner="me", current_balance=148200)
        k401.holdings = [Holding(security_id="s", name="VTI", value=100.0, asset_classes=json.dumps({"Stocks": 1.0}))]
        mtg = Account(plaid_account_id="a6", name="Home Loan", type="loan", subtype="mortgage", owner="joint",
                      current_balance=412000, rate=6.1, payment=2910)
        hidden = Account(plaid_account_id="a7", name="Old card", type="credit", owner="me", current_balance=50, hidden=True)
        item.accounts = [chk, sav, cc, cc2, k401, mtg, hidden]
        s.add(item)
        s.flush()

        def T(acct, d, amount, name, **kw):
            s.add(Transaction(account_id=acct.id, plaid_transaction_id=f"t{name}{d}{amount}", date=d, amount=amount,
                              name=name, merchant=name, **kw))

        T(cc, date(2026, 10, 14), 84.12, "Trader Joe’s", pfc_primary="FOOD_AND_DRINK", pfc_detailed="FOOD_AND_DRINK_GROCERIES")
        T(cc, date(2026, 10, 1), 12.5, "Blue Bottle", pfc_primary="FOOD_AND_DRINK", pfc_detailed="FOOD_AND_DRINK_COFFEE")
        T(cc, date(2026, 10, 20), -25.0, "Amazon refund", pfc_primary="GENERAL_MERCHANDISE",
          pfc_detailed="GENERAL_MERCHANDISE_ONLINE_MARKETPLACES")
        T(cc, date(2026, 10, 21), -500.0, "AUTOMATIC PAYMENT - THANK YOU")
        T(chk, date(2026, 10, 21), 500.0, "CHASE CREDIT CRD AUTOPAY")
        T(cc2, date(2026, 11, 2), 9.99, "<img src=x onerror=alert(1)>")
        T(cc, date(2026, 11, 3), 40.0, "Pending thing", pending=True)
        T(cc, date(2024, 10, 31), 70.0, "Too old")
        T(cc, date(2024, 11, 1), 60.0, "Oldest included")
        T(hidden, date(2026, 10, 5), 30.0, "Hidden card purchase")
        T(chk, date(2026, 10, 1), 2910.0, "ROCKET MORTGAGE", pfc_primary="LOAN_PAYMENTS",
          pfc_detailed="LOAN_PAYMENTS_MORTGAGE_PAYMENT")
        reclassify(s)
        s.commit()


def build():
    with session() as s:
        return feed.build(s, today=TODAY)


def test_feed_format(data):
    f = build()
    assert check(f) == []


def test_accounts(data):
    accts = {a["name"]: a for a in build()["accounts"]}
    assert accts["Total Checking"] == {"name": "Total Checking", "type": "cash", "owner": "joint", "balance": 8420.1}
    assert accts["Sapphire ••9876"]["balance"] == -2140.0  # liabilities negative; same names get the last digits
    assert "Sapphire ••5555" in accts
    assert accts["Her 401(k)"]["allocation"] == {"Stocks": 1.0}
    m = accts["Mortgage (Home Loan)"]
    assert (m["balance"], m["rate"], m["payment"]) == (-412000.0, 6.1, 2910.0)
    assert "originalBalance" not in m
    assert "Old card" not in accts
    assert "rate" not in accts["Sapphire ••9876"]  # the spec has rate/payment for loans only


def test_transactions(data):
    tx = build()["transactions"]
    names = [t["description"] for t in tx]
    assert "Trader Joe’s" in names and "Oldest included" in names
    assert "Too old" not in names  # older than 24 full months
    assert "Pending thing" not in names and "Hidden card purchase" not in names
    assert not any("PAYMENT" in n or "AUTOPAY" in n for n in names)  # card payment left out, both sides
    refund = next(t for t in tx if t["description"] == "Amazon refund")
    assert refund["amount"] == -25.0 and refund["category"] == "Shopping"
    tj = next(t for t in tx if t["description"] == "Trader Joe’s")
    assert tj == {"date": "2026-10-14", "description": "Trader Joe’s", "amount": 84.12, "category": "Groceries",
                  "account": "Sapphire ••9876", "person": "me"}
    mortgage = next(t for t in tx if t["description"] == "ROCKET MORTGAGE")
    assert mortgage["category"] == "Housing" and mortgage["person"] == "joint"


def test_manual_settings(data):
    with session() as s:
        settings_store.set_value(s, "income_me", "7,600")
        settings_store.set_value(s, "income_husband", "$6600")
        settings_store.set_value(s, "home_value", "640000")
        settings_store.set_value(s, "mortgage_original_balance", "480000")
        s.commit()
    f = build()
    assert check(f) == []
    assert f["monthlyIncome"] == {"me": 7600.0, "husband": 6600.0}
    home = next(a for a in f["accounts"] if a["type"] == "property")
    assert home == {"name": "Home (estimated value)", "type": "property", "owner": "joint", "balance": 640000.0}
    m = next(a for a in f["accounts"] if a["name"].startswith("Mortgage"))
    assert m["originalBalance"] == 480000.0


def test_manual_mortgage_when_not_linked(migrated):
    with session() as s:
        for k, v in {"mortgage_balance": "412000", "mortgage_original_balance": "480000", "mortgage_rate": "6.1",
                     "mortgage_payment": "2910"}.items():
            settings_store.set_value(s, k, v)
        s.commit()
    f = build()
    assert check(f) == []
    assert f["accounts"] == [{"name": "Mortgage", "type": "loan", "owner": "joint", "balance": -412000.0,
                              "originalBalance": 480000.0, "rate": 6.1, "payment": 2910.0}]
    assert f["monthlyIncome"] == {"me": 0.0, "husband": 0.0}


def test_endpoint_needs_login_and_returns_json(data, client):
    assert client.get("/api/finances").status_code == 401
    r = client.get("/api/finances", headers=as_(ME))
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    assert r.headers["Cache-Control"] == "no-store"
    assert check(r.json()) == []


def test_status_endpoint(data, client):
    with session() as s:
        s.query(PlaidItem).one().status = "reauth_required"
        s.commit()
    st = client.get("/api/status", headers=as_(ME)).json()
    assert st["needsLogin"] == ["Chase"] and st["linked"] == 1 and len(st["csrfToken"]) == 64


def test_hiding_an_account_hides_everything_tied_to_it(migrated, client):
    """Hide via the Accounts page API, then the feed drops the account's own
    transactions and the matched payments to it from other accounts."""
    from app.auth import CSRF_HEADER, csrf_token_for
    from app.config import get_settings

    with session() as s:
        item = PlaidItem(plaid_item_id="i9", linked_by="me", institution_name="Bank", access_token_enc="x")
        chk = Account(plaid_account_id="c", name="Checking", type="depository", subtype="checking", owner="joint")
        loan = Account(plaid_account_id="l", name="Mortgage", type="loan", subtype="mortgage", owner="joint",
                       current_balance=400000)
        card = Account(plaid_account_id="k", name="Business card", type="credit", owner="me", current_balance=50)
        item.accounts = [chk, loan, card]
        s.add(item)
        s.flush()
        d = date.today().replace(day=1)
        for i, (acct, amt, name, p, dd) in enumerate([
            (chk, 2910.0, "Rocket Mortgage", "LOAN_PAYMENTS", "LOAN_PAYMENTS_MORTGAGE_PAYMENT"),
            (loan, -2910.0, "Payment received", None, None),
            (card, 120.0, "Office supplies", "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_OFFICE_SUPPLIES"),
            (chk, 45.0, "Corner Cafe", "FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE"),
        ]):
            s.add(Transaction(account_id=acct.id, plaid_transaction_id=f"h{i}", date=d, amount=amt, name=name,
                              merchant=name, pfc_primary=p, pfc_detailed=dd))
        reclassify(s)
        s.commit()
        loan_id, card_id = loan.id, card.id

    def shown():
        return {t["description"] for t in client.get("/api/finances", headers=as_(ME)).json()["transactions"]}

    assert {"Rocket Mortgage", "Office supplies", "Corner Cafe"} <= shown()
    h = {**as_(ME), CSRF_HEADER: csrf_token_for(ME, get_settings())}
    for acct_id in (loan_id, card_id):
        assert client.post(f"/api/accounts/{acct_id}", json={"hidden": True}, headers=h).status_code == 200
    names = shown()
    assert "Office supplies" not in names  # the hidden card's own purchase
    assert "Rocket Mortgage" not in names  # checking's payment to the hidden mortgage
    assert "Corner Cafe" in names  # everything else stays
    feed_accounts = {a["name"] for a in client.get("/api/finances", headers=as_(ME)).json()["accounts"]}
    assert "Business card" not in feed_accounts and not any(n.startswith("Mortgage") for n in feed_accounts)
    # Unhiding brings them back
    client.post(f"/api/accounts/{loan_id}", json={"hidden": False}, headers=h)
    assert "Rocket Mortgage" in shown()
