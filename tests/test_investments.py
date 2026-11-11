import json
from datetime import date

import pytest

from app.investments import allocation, asset_classes
from app.models import Account, Holding, PlaidItem
from tests.conftest import ME
from tests.test_linking import link, session
from tests.test_sync import do_sync, fake, item_state, plaid, web  # noqa: F401  (fixtures)

TODAY = date(2026, 11, 11)


@pytest.mark.parametrize("stype,name,expected", [
    ("equity", "Apple Inc", {"Stocks": 1.0}),
    ("etf", "Vanguard Total Stock Market ETF", {"Stocks": 1.0}),
    ("mutual fund", "Vanguard Total Bond Market Index Fund", {"Bonds": 1.0}),
    ("mutual fund", "T. Rowe Price Equity Income Fund", {"Stocks": 1.0}),
    ("mutual fund", "Fidelity Government Money Market Fund", {"Cash": 1.0}),
    ("cash", "U S Dollar", {"Cash": 1.0}),
    ("fixed income", "U S Treasury Bill - due 03/27/2025", {"Bonds": 1.0}),
    ("mutual fund", "Vanguard Target Retirement 2050 Fund", {"Stocks": 0.88, "Bonds": 0.12}),
    ("mutual fund", "Fidelity Freedom 2026 Fund", {"Stocks": 0.5, "Bonds": 0.5}),
    ("mutual fund", "Vanguard Target Retirement 2015 Fund", {"Stocks": 0.3, "Bonds": 0.7}),
    ("mutual fund", "Vanguard Wellington Fund", {"Stocks": 0.6, "Bonds": 0.4}),
    ("derivative", "Nflx Feb 01'18 $355 Call", {"Other": 1.0}),
    ("cryptocurrency", "Bitcoin", {"Other": 1.0}),
    (None, "Mystery", {"Other": 1.0}),
])
def test_asset_classes(stype, name, expected):
    assert asset_classes(stype, name, today=TODAY) == expected


def test_allocation_is_value_weighted_and_sums_to_one():
    a = Account(type="investment", name="401k")
    a.holdings = [
        Holding(value=600.0, asset_classes=json.dumps({"Stocks": 1.0})),
        Holding(value=300.0, asset_classes=json.dumps({"Stocks": 0.6, "Bonds": 0.4})),
        Holding(value=100.0, asset_classes=json.dumps({"Cash": 1.0})),
        Holding(value=0.0, asset_classes=json.dumps({"Other": 1.0})),
    ]
    mix = allocation(a)
    assert mix == {"Stocks": 0.78, "Bonds": 0.12, "Cash": 0.1}
    assert abs(sum(mix.values()) - 1) < 1e-9
    assert allocation(Account(type="investment", name="empty")) is None


def _add_accounts(st):
    st["accounts"] += [
        {"account_id": "ira", "name": "Roth IRA", "mask": "1111", "type": "investment", "subtype": "roth",
         "balances": {"current": 1500.0, "available": None, "iso_currency_code": "USD"}},
        {"account_id": "mtg", "name": "Mortgage", "mask": "2222", "type": "loan", "subtype": "mortgage",
         "balances": {"current": 412000.0, "available": None, "iso_currency_code": "USD"}},
    ]
    cc = st["accounts"][1]["account_id"]
    st["holdings"] = {
        "securities": [
            {"security_id": "s1", "name": "Vanguard Total Stock Market ETF", "ticker_symbol": "VTI", "type": "etf"},
            {"security_id": "s2", "name": "Vanguard Total Bond Market Index Fund", "ticker_symbol": "VBTLX", "type": "mutual fund"},
            {"security_id": "s3", "name": "U S Dollar", "type": "cash"},
        ],
        "holdings": [
            {"account_id": "ira", "security_id": "s1", "quantity": 4, "institution_price": 250, "institution_value": 1000.0},
            {"account_id": "ira", "security_id": "s2", "quantity": 40, "institution_price": 10, "institution_value": 400.0},
            {"account_id": "ira", "security_id": "s3", "quantity": 100, "institution_price": 1, "institution_value": None},
        ],
    }
    st["liabilities"] = {
        "credit": [{"account_id": cc, "aprs": [{"apr_type": "cash_apr", "apr_percentage": 29.99},
                                               {"apr_type": "purchase_apr", "apr_percentage": 22.24}],
                    "minimum_payment_amount": 35.0, "next_payment_due_date": "2026-12-05"}],
        "mortgage": [{"account_id": "mtg", "interest_rate": {"percentage": 6.1, "type": "fixed"},
                      "next_monthly_payment": 2910.0, "origination_principal_amount": 480000.0,
                      "next_payment_due_date": "2026-12-01"}],
        "student": [],
    }


def test_sync_stores_holdings_and_liabilities(web, fake, plaid):  # noqa: F811
    link(web, ME)
    st = item_state(fake)
    _add_accounts(st)
    ok, summary = do_sync(plaid)
    assert ok and "3 holdings" in summary and "2 loans/cards" in summary
    with session() as s:
        ira = s.query(Account).filter_by(plaid_account_id="ira").one()
        assert allocation(ira) == {"Stocks": 0.666, "Bonds": 0.267, "Cash": 0.067}
        cc = s.query(Account).filter_by(type="credit").one()
        assert (cc.rate, cc.payment, cc.next_payment_due) == (22.24, 35.0, date(2026, 12, 5))
        mtg = s.query(Account).filter_by(plaid_account_id="mtg").one()
        assert (mtg.rate, mtg.payment, mtg.original_balance) == (6.1, 2910.0, 480000.0)
    # A second sync replaces holdings instead of adding duplicates.
    do_sync(plaid)
    with session() as s:
        assert s.query(Holding).count() == 3


def test_products_only_requested_when_accounts_need_them(web, fake, plaid, monkeypatch):  # noqa: F811
    from tests import fake_plaid

    monkeypatch.setattr(fake_plaid, "ACCOUNTS", fake_plaid.ACCOUNTS[:1])  # checking only
    link(web, ME)
    do_sync(plaid)
    paths = {p for p, _ in fake.calls}
    assert "/investments/holdings/get" not in paths and "/liabilities/get" not in paths


def test_login_without_liabilities_is_fine(web, fake, plaid):  # noqa: F811
    link(web, ME)
    item_state(fake)["no_liabilities"] = True
    ok, _ = do_sync(plaid)
    assert ok
    with session() as s:
        assert s.query(PlaidItem).one().status == "ok"


def test_summary_and_page_show_investments_and_loans(web, fake, plaid):  # noqa: F811
    from typer.testing import CliRunner

    from app import cli
    from tests.test_linking import as_

    link(web, ME)
    _add_accounts(item_state(fake))
    do_sync(plaid)
    out = CliRunner().invoke(cli.app, ["summary"]).output
    assert "Roth IRA" in out and "Stocks 67%" in out and "6.1%" in out and "originally 480,000" in out
    out = CliRunner().invoke(cli.app, ["holdings"]).output
    assert "Vanguard Total Bond Market Index Fund" in out and "Bonds 100%" in out
    page = web.get("/accounts", headers=as_(ME)).text
    assert "Stocks 67%, Bonds 27%, Cash 7%" in page and "22.24%" in page and "$2,910/mo" in page
