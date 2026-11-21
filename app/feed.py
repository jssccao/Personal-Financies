"""Builds GET /api/finances in exactly the format of feed-spec.md."""

from collections import Counter
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import cleaning, settings_store
from app.investments import allocation
from app.models import Account, Transaction

FEED_TYPE = {"depository": "cash", "credit": "credit", "loan": "loan", "investment": "investment", "brokerage": "investment"}
# Full months of transactions sent, plus the current month so far. The spec asks
# for at least 3; the dashboard's trend chart and period picker use up to 24
# (Plaid provides up to 2 years when a login is linked).
MONTHS = 24


def start_date(today: date, months: int = MONTHS) -> date:
    y, m = today.year, today.month - months
    while m <= 0:
        y, m = y - 1, m + 12
    return date(y, m, 1)


def _money(x: float | None) -> float:
    return round(float(x or 0), 2)


def display_names(accounts: list[Account]) -> dict[int, str]:
    """Account names, with the last digits added when two share a name."""
    counts = Counter(a.name for a in accounts)
    return {a.id: f"{a.name} ••{a.mask}" if counts[a.name] > 1 and a.mask else a.name for a in accounts}


def build(session: Session, today: date | None = None) -> dict:
    today = today or date.today()
    s = settings_store.all_values(session)

    accounts = session.scalars(
        select(Account).where(Account.hidden.is_(False)).options(selectinload(Account.holdings)).order_by(Account.id)
    ).all()
    accounts = [a for a in accounts if a.type in FEED_TYPE]
    names = display_names(accounts)

    out_accounts = []
    has_mortgage = False
    for a in accounts:
        kind = FEED_TYPE[a.type]
        bal = a.current_balance if a.current_balance is not None else a.available_balance
        entry: dict = {"name": names[a.id], "type": kind, "owner": a.owner}
        if kind in ("credit", "loan"):
            entry["balance"] = -abs(_money(bal))  # liabilities are negative
        else:
            entry["balance"] = _money(bal)
        if kind == "investment":
            mix = allocation(a)
            if mix:
                entry["allocation"] = mix
        if kind == "loan":
            is_mortgage = (a.subtype or "").lower() == "mortgage" or "mortgage" in a.name.lower()
            orig = a.original_balance or (s["mortgage_original_balance"] if is_mortgage else None)
            rate = a.rate if a.rate is not None else (s["mortgage_rate"] if is_mortgage else None)
            pay = a.payment or (s["mortgage_payment"] if is_mortgage else None)
            if is_mortgage:
                has_mortgage = True
                if "mortgage" not in entry["name"].lower():
                    entry["name"] = f"Mortgage ({entry['name']})"  # the dashboard finds the mortgage by name
            if orig:
                entry["originalBalance"] = _money(orig)
            if rate is not None:
                entry["rate"] = round(float(rate), 3)
            if pay:
                entry["payment"] = _money(pay)
        out_accounts.append(entry)

    if s["home_value"]:
        out_accounts.append({"name": "Home (estimated value)", "type": "property", "owner": "joint", "balance": _money(s["home_value"])})
    if not has_mortgage and s["mortgage_balance"]:
        m = {"name": "Mortgage", "type": "loan", "owner": "joint", "balance": -abs(_money(s["mortgage_balance"]))}
        if s["mortgage_original_balance"]:
            m["originalBalance"] = _money(s["mortgage_original_balance"])
        if s["mortgage_rate"] is not None:
            m["rate"] = round(s["mortgage_rate"], 3)
        if s["mortgage_payment"]:
            m["payment"] = _money(s["mortgage_payment"])
        out_accounts.append(m)

    visible = {a.id for a in accounts}
    txns = session.scalars(
        select(Transaction)
        .where(
            Transaction.excluded.is_(False),
            Transaction.pending.is_(False),
            Transaction.date >= start_date(today),
            Transaction.date <= today,
        )
        .order_by(Transaction.date, Transaction.id)
    ).all()
    # Hiding an account hides its transactions and their matched other halves
    # (e.g. the payments from checking to a hidden card or mortgage).
    hidden_ids = cleaning.hidden_transaction_ids(session)
    owner = {a.id: a.owner for a in accounts}
    out_txns = [
        {
            "date": t.date.isoformat(),
            "description": t.merchant,
            "amount": _money(t.amount),  # spending positive, refunds and credits negative
            "category": t.category,
            "account": names[t.account_id],
            "person": owner[t.account_id],
        }
        for t in txns
        if t.account_id in visible and t.transfer_pair_id not in hidden_ids and round(t.amount, 2) != 0
    ]

    return {
        "monthlyIncome": {"me": _money(s["income_me"]), "husband": _money(s["income_husband"])},
        "accounts": out_accounts,
        "transactions": out_txns,
    }
