"""Investment holdings (with a Stocks/Bonds/Cash/Other split) and liabilities
(credit cards, mortgage, other loans).

Asset classes come from each security's type and name. Plaid doesn't say what a
fund holds, so funds are classified by name: bond/treasury/income funds are
Bonds, money market and sweep funds are Cash, target-date funds are split
using a typical glide path, balanced funds 60/40, and other funds Stocks. It's
an estimate, good for the dashboard's mix bar, not for tax or rebalancing.
"""

import json
import re
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from app.models import Account, Holding, PlaidItem

CLASSES = ("Stocks", "Bonds", "Cash", "Other")

_CASH = re.compile(r"money market|\bmmf\b|cash reserve|sweep|settlement fund|core position|govt? (money|cash)|treasury money|\bcash\b", re.I)
_BONDS = re.compile(r"\bbond|treasury|t-bill|\btips\b|fixed income|municipal|\bmuni\b|aggregate|govt? securities|corporate|income fund|stable value|\bnote\b", re.I)
_TARGET = re.compile(r"(target|retirement|freedom|lifecycle|lifepath|target date|target retirement)\D{0,30}(20\d\d)", re.I)
_EQUITY = re.compile(r"equity|stock|growth|value fund|s&p|500 index|total market|small cap|mid cap|large cap|international|emerging", re.I)
_BALANCED = re.compile(r"balanced|wellington|wellesley|lifestrategy|asset allocation|moderate allocation|conservative allocation|60/40", re.I)


def asset_classes(security_type: str | None, name: str, subtype: str | None = None, today: date | None = None) -> dict[str, float]:
    """Estimated share of a security in each asset class."""
    t = (security_type or "").lower()
    sub = (subtype or "").lower()
    n = name or ""
    if t == "cash" or "money market" in sub or _CASH.search(n) and t in ("mutual fund", "etf", "cash", "other", ""):
        return {"Cash": 1.0}
    if t == "fixed income" or "bond" in sub:
        return {"Bonds": 1.0}
    if t == "equity":
        return {"Stocks": 1.0}
    if t in ("mutual fund", "etf"):
        m = _TARGET.search(n)
        if m:
            years = int(m.group(2)) - (today or date.today()).year
            # Typical glide path: ~90% stocks 25+ years out, ~50% at the target year, ~30% later.
            stocks = 0.9 if years >= 25 else 0.3 if years <= -7 else 0.5 + 0.4 * years / 25 if years >= 0 else 0.5 + 0.2 * years / 7
            stocks = round(stocks, 2)
            return {"Stocks": stocks, "Bonds": round(1 - stocks, 2)}
        if _BALANCED.search(n):
            return {"Stocks": 0.6, "Bonds": 0.4}
        if _BONDS.search(n) and not _EQUITY.search(n):
            return {"Bonds": 1.0}
        return {"Stocks": 1.0}
    return {"Other": 1.0}  # options, crypto, loans, anything else


def allocation(account: Account) -> dict[str, float] | None:
    """Value-weighted asset mix of an investment account, shares rounded to 0.001.

    None if there are no holdings (the feed then leaves `allocation` out and the
    dashboard shows the account as Other)."""
    total = 0.0
    mix = {c: 0.0 for c in CLASSES}
    for h in account.holdings:
        if h.value is None or h.value <= 0:
            continue
        total += h.value
        for c, share in json.loads(h.asset_classes).items():
            mix[c] += h.value * share
    if total <= 0:
        return None
    out = {c: round(v / total, 3) for c, v in mix.items() if v > 0}
    # Make the shares add up to exactly 1 after rounding.
    biggest = max(out, key=out.get)
    out[biggest] = round(out[biggest] + 1 - sum(out.values()), 3)
    return out


def apply_holdings(session: Session, item: PlaidItem, data: dict) -> int:
    """Replace the login's holdings with Plaid's current list. Returns the count."""
    by_plaid_id = {a.plaid_account_id: a for a in item.accounts}
    securities = {s["security_id"]: s for s in data.get("securities", [])}
    now = datetime.now(timezone.utc)
    touched = set()
    for acct in by_plaid_id.values():
        if acct.type in ("investment", "brokerage"):
            acct.holdings.clear()
            touched.add(acct.id)
    session.flush()
    n = 0
    for h in data.get("holdings", []):
        acct = by_plaid_id.get(h["account_id"])
        if acct is None:
            continue
        if acct.id not in touched:
            acct.holdings.clear()
            touched.add(acct.id)
        sec = securities.get(h.get("security_id"), {})
        name = sec.get("name") or sec.get("ticker_symbol") or "Unknown security"
        value = h.get("institution_value")
        if value is None and h.get("quantity") is not None and h.get("institution_price") is not None:
            value = h["quantity"] * h["institution_price"]
        classes = asset_classes(sec.get("type"), name, sec.get("subtype"))
        acct.holdings.append(Holding(
            security_id=h.get("security_id") or "",
            name=name[:200],
            ticker=sec.get("ticker_symbol"),
            security_type=sec.get("type"),
            security_subtype=sec.get("subtype"),
            quantity=h.get("quantity"),
            value=float(value or 0),
            asset_classes=json.dumps(classes),
        ))
        n += 1
    for acct in by_plaid_id.values():
        if acct.id in touched:
            acct.holdings_updated_at = now
    return n


def apply_liabilities(item: PlaidItem, data: dict) -> int:
    """Store rate, payment, original balance and next due date. Returns accounts updated."""
    by_plaid_id = {a.plaid_account_id: a for a in item.accounts}
    now = datetime.now(timezone.utc)
    n = 0

    def due(s):  # noqa: ANN001, ANN202
        try:
            return date.fromisoformat(s) if s else None
        except ValueError:
            return None

    for c in data.get("credit") or []:
        acct = by_plaid_id.get(c.get("account_id"))
        if acct is None:
            continue
        aprs = c.get("aprs") or []
        purchase = next((a for a in aprs if a.get("apr_type") == "purchase_apr"), aprs[0] if aprs else None)
        acct.rate = purchase.get("apr_percentage") if purchase else None
        acct.payment = c.get("minimum_payment_amount")
        acct.next_payment_due = due(c.get("next_payment_due_date"))
        acct.liabilities_updated_at = now
        n += 1
    for m in data.get("mortgage") or []:
        acct = by_plaid_id.get(m.get("account_id"))
        if acct is None:
            continue
        acct.rate = (m.get("interest_rate") or {}).get("percentage")
        acct.payment = m.get("next_monthly_payment") or m.get("last_payment_amount")
        acct.original_balance = m.get("origination_principal_amount")
        acct.next_payment_due = due(m.get("next_payment_due_date"))
        acct.liabilities_updated_at = now
        n += 1
    for st in data.get("student") or []:
        acct = by_plaid_id.get(st.get("account_id"))
        if acct is None:
            continue
        acct.rate = st.get("interest_rate_percentage")
        acct.payment = st.get("minimum_payment_amount") or st.get("last_payment_amount")
        acct.original_balance = st.get("origination_principal_amount")
        acct.next_payment_due = due(st.get("next_payment_due_date"))
        acct.liabilities_updated_at = now
        n += 1
    return n
