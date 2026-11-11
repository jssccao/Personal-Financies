"""Cleaning rules: merchant names, payments, transfers, refunds, categories."""

from datetime import date

import pytest

from app.cleaning import Rule, classify, clean_merchant, match_transfers
from app.models import Account, Transaction

# The seeded rules (see migrations/versions/0002_transactions.py), as the app loads them.
SEEDED = [
    ("payrange", "Household", 100), ("costco", "Groceries", 100), ("allstate", "Insurance", 100),
    ("tesla supercharger", "Transport", 100), ("supercharger", "Transport", 90), ("chargepoint", "Transport", 100),
    ("paze credit", "Credits", 100), ("annual fee refund", "Credits", 100), ("fee refund", "Credits", 90),
    ("netflix", "Subscriptions", 50),
]


def rules(extra=()):
    out = [Rule(i, p, c, pr, None) for i, (p, c, pr) in enumerate([*SEEDED, *extra], start=1)]
    return sorted(out, key=lambda r: (-r.priority, -len(r.pattern), r.id))


ACCTS = {k: Account(id=i, type=k, name=k) for i, k in enumerate(["depository", "credit", "investment", "loan"], 1)}
ACCTS["savings"] = Account(id=9, type="depository", subtype="savings", name="savings")
ACCTS["cd"] = Account(id=10, type="depository", subtype="cd", name="cd")
_ids = iter(range(1, 10_000))


def T(acct, amount, name, primary=None, detailed=None, merchant_name=None, day=14, pending=False):
    a = ACCTS[acct]
    t = Transaction(id=next(_ids), account=a, account_id=a.id, amount=amount, name=name, merchant_name=merchant_name,
                    merchant=clean_merchant(name, merchant_name), pfc_primary=primary, pfc_detailed=detailed,
                    date=date(2026, 10, day), pending=pending)
    return t


def run(*txns, extra_rules=()):
    pairs = match_transfers(list(txns))
    by = {t.id: t for t in txns}
    return [classify(t, rules(extra_rules), by.get(pairs.get(t.id, -1))) for t in txns]


# -- merchant names -------------------------------------------------------------

@pytest.mark.parametrize("raw,clean", [
    ("TST* BLUE BOTTLE COFFEE", "Blue Bottle Coffee"),
    ("SQ *JOES CAFE", "Joes Cafe"),
    ("DD *DOORDASH BURGERJOINT", "Doordash Burgerjoint"),
    ("PAYPAL *SPOTIFYUSAI", "Spotifyusai"),
    ("TRADER JOE S #552 SAN FRANCISCO CA", "Trader Joe S"),
    ("COSTCO WHSE #0423", "Costco Whse"),
    ("SHELL OIL 57444", "Shell Oil"),
    ("CHEVRON 0091234 STORE 12", "Chevron"),
    ("Local Thai Kitchen", "Local Thai Kitchen"),
])
def test_merchant_prefixes_and_store_numbers_removed(raw, clean):
    assert clean_merchant(raw) == clean


def test_plaid_merchant_name_preferred():
    assert clean_merchant("SQ *BLUEBTL 123", "Blue Bottle Coffee") == "Blue Bottle Coffee"


# -- payments and transfers are excluded ----------------------------------------------

def test_card_payment_excluded_on_both_sides():
    pay = T("depository", 500.0, "CHASE CREDIT CRD AUTOPAY", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
    recv = T("credit", -500.0, "AUTOMATIC PAYMENT - THANK YOU", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", day=15)
    a, b = run(pay, recv)
    assert (a.excluded, a.reason) == (True, "card payment")
    assert (b.excluded, b.reason) == (True, "card payment")


def test_card_payment_excluded_even_when_card_not_linked():
    (r,) = run(T("depository", 300.0, "CITI AUTOPAY PAYMENT", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"))
    assert r.excluded and r.reason == "card payment"


def test_card_payment_found_by_name_without_plaid_category():
    a, b = run(T("depository", 75.0, "AMEX EPAYMENT ACH PMT"), T("credit", -40.0, "MOBILE PAYMENT - THANK YOU"))
    assert a.excluded and b.excluded


def test_transfer_between_own_accounts_excluded():
    out = T("depository", 1000.0, "ONLINE TRANSFER TO SAVINGS", "TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")
    into = T("savings", -1000.0, "ONLINE TRANSFER FROM CHECKING", "TRANSFER_IN", "TRANSFER_IN_ACCOUNT_TRANSFER", day=15)
    a, b = run(out, into)
    assert (a.excluded, a.reason, b.excluded) == (True, "transfer", True)
    # Between two checking accounts as well
    ACCTS["checking2"] = Account(id=11, type="depository", subtype="checking", name="checking2")
    c, d = run(T("depository", 300.0, "TRANSFER TO CHK 5678"), T("checking2", -300.0, "TRANSFER FROM CHK 1234"))
    assert c.excluded and d.excluded and c.reason == "transfer"


def test_transfer_to_someone_else_stays_for_review():
    (r,) = run(T("depository", 120.0, "ZELLE TO ALEX", "TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER"))
    assert not r.excluded and r.category == "Uncategorized"


def test_investment_contribution_excluded():
    out = T("depository", 500.0, "FIDELITY MONEYLINE", "TRANSFER_OUT", "TRANSFER_OUT_INVESTMENT_AND_RETIREMENT_FUNDS")
    inv = T("investment", -500.0, "CONTRIBUTION", day=16)
    a, b = run(out, inv)
    assert (a.excluded, a.reason) == (True, "investment contribution")
    assert b.excluded
    (c,) = run(T("depository", 200.0, "VANGUARD BUY", "TRANSFER_OUT", "TRANSFER_OUT_INVESTMENT_AND_RETIREMENT_FUNDS"))
    assert c.excluded and c.reason == "investment contribution"


def test_mortgage_payment_counts_once_as_housing():
    pay = T("depository", 2910.0, "ROCKET MORTGAGE PAYMENT", "LOAN_PAYMENTS", "LOAN_PAYMENTS_MORTGAGE_PAYMENT")
    loan = T("loan", -2910.0, "PAYMENT RECEIVED", day=15)
    a, b = run(pay, loan)
    assert (a.excluded, a.category) == (False, "Housing")
    assert b.excluded


def test_income_and_deposits_excluded():
    a, b = run(T("depository", -3000.0, "ACME PAYROLL", "INCOME", "INCOME_WAGES"), T("depository", -50.0, "MOBILE DEPOSIT"))
    assert a.excluded and a.reason == "income"
    assert b.excluded


def test_purchase_and_unrelated_refund_not_paired():
    buy = T("credit", 50.0, "TARGET", "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_SUPERSTORES")
    refund = T("depository", -50.0, "VENDOR REFUND", "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_OTHER_GENERAL_MERCHANDISE")
    a, _ = run(buy, refund)
    assert not a.excluded and a.category == "Shopping"


def test_pending_never_paired():
    pay = T("depository", 500.0, "CREDIT CRD AUTOPAY", pending=True)
    recv = T("credit", -500.0, "PAYMENT THANK YOU")
    assert match_transfers([pay, recv]) == {}


# -- spending signs ------------------------------------------------------------------

def test_spending_positive_refunds_negative():
    buy, refund = run(
        T("credit", 84.12, "TRADER JOE S #552", "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES"),
        T("credit", -25.0, "AMAZON.COM REFUND", "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_ONLINE_MARKETPLACES"),
    )
    assert (buy.excluded, buy.category) == (False, "Groceries")
    assert (refund.excluded, refund.category) == (False, "Shopping")


def test_investment_and_loan_account_activity_never_spending():
    a, b = run(T("investment", 1000.0, "BUY VTSAX"), T("loan", 15.0, "INTEREST CHARGED"))
    assert a.excluded and b.excluded


# -- seeded rules ------------------------------------------------------------------------

@pytest.mark.parametrize("acct,amount,name,primary,detailed,expected", [
    ("credit", 3.75, "PAYRANGE LAUNDRY 1234", None, None, "Household"),
    ("credit", 212.40, "COSTCO WHSE #0423", "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_SUPERSTORES", "Groceries"),
    ("depository", 182.0, "ALLSTATE INS ACH PMT", "LOAN_PAYMENTS", "LOAN_PAYMENTS_OTHER_PAYMENT", "Insurance"),
    ("credit", 18.20, "TESLA SUPERCHARGER US", "TRANSPORTATION", "TRANSPORTATION_GAS", "Transport"),
    ("credit", 9.10, "CHARGEPOINT INC", None, None, "Transport"),
    ("credit", -10.0, "PAZE CREDIT", "TRANSFER_IN", "TRANSFER_IN_OTHER_TRANSFER_IN", "Credits"),
    ("credit", -95.0, "ANNUAL FEE REFUND", "BANK_FEES", "BANK_FEES_OTHER_BANK_FEES", "Credits"),
    ("credit", 15.49, "NETFLIX.COM", "ENTERTAINMENT", "ENTERTAINMENT_TV_AND_MOVIES", "Subscriptions"),
])
def test_seeded_rules(acct, amount, name, primary, detailed, expected):
    (r,) = run(T(acct, amount, name, primary, detailed))
    assert (r.category, r.excluded, r.source) == (expected, False, "rule")


def test_allstate_payment_not_mistaken_for_card_payment_without_plaid_category():
    (r,) = run(T("depository", 182.0, "ALLSTATE PAYMENT ACH PMT"))
    assert (r.category, r.excluded) == ("Insurance", False)


def test_unmatched_is_uncategorized():
    (r,) = run(T("credit", 42.0, "SOME NEW SHOP"))
    assert (r.category, r.source, r.excluded) == ("Uncategorized", "none", False)


def test_rule_priority_and_specificity():
    extra = [("trader joe", "Dining", 100), ("trader joe s", "Groceries", 100), ("trader", "Shopping", 200)]
    (r,) = run(T("credit", 10.0, "TRADER JOE S #1"), extra_rules=extra)
    assert r.category == "Shopping"  # higher priority wins
    (r,) = run(T("credit", 10.0, "TRADER JOE S #1"), extra_rules=extra[:2])
    assert r.category == "Groceries"  # same priority: longer pattern wins


def test_exclude_and_regex_rules():
    import re

    ex = Rule(900, "re:^venmo", "Exclude", 100, re.compile("^venmo", re.I))
    t = T("depository", 30.0, "VENMO PAYMENT 1023", "TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")
    r = classify(t, sorted([ex, *rules()], key=lambda r: -r.priority), None)
    assert r.excluded and r.reason == "rule"


# -- odd data seen in Plaid's sandbox (and some banks) --------------------------------

@pytest.mark.parametrize("acct,amount,name,primary,detailed,reason", [
    ("depository", 5850.0, "ACH Electronic CreditGUSTO PAY 123456", "TRANSFER_OUT", "TRANSFER_OUT_OTHER_TRANSFER_OUT", "income"),
    ("depository", -5850.0, "ACH Electronic CreditGUSTO PAY 123456", None, None, "income"),
    ("credit", 2078.5, "AUTOMATIC PAYMENT - THANK", "TRANSFER_OUT", "TRANSFER_OUT_OTHER_TRANSFER_OUT", "card payment"),
    ("depository", 2078.5, "AUTOMATIC PAYMENT - THANK", None, None, "card payment"),
    ("cd", 1000.0, "CD DEPOSIT .INITIAL.", "TRANSFER_OUT", "TRANSFER_OUT_OTHER_TRANSFER_OUT", "savings account"),
    ("savings", -4.22, "INTRST PYMNT", "INCOME", "INCOME_INTEREST_EARNED", "savings account"),
])
def test_never_spending_whatever_the_sign(acct, amount, name, primary, detailed, reason):
    (r,) = run(T(acct, amount, name, primary, detailed))
    assert (r.excluded, r.reason) == (True, reason)


def test_weak_payment_words_alone_do_not_exclude_real_bills():
    (r,) = run(T("depository", 89.99, "COMCAST AUTOPAY", "RENT_AND_UTILITIES", "RENT_AND_UTILITIES_INTERNET_AND_CABLE"))
    assert (r.excluded, r.category) == (False, "Utilities")
