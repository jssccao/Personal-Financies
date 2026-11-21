"""Cleaning: merchant names, categories, and what counts as spending.

Spending amounts are positive, refunds and credits negative. Left out of
spending (so nothing is counted twice): credit card payments, transfers between
your own accounts, investment contributions, income and deposits, and anything
inside investment or loan accounts.

Order of decisions for each transaction:
  1. Investment, loan and savings/CD/money market accounts: never spending.
  2. A transfer matched between two of your linked accounts: left out, except
     that a mortgage/loan payment from checking stays as spending (Housing).
  3. A category set by hand on that one transaction, then your category
     rules (highest priority first). A rule always wins over
     Plaid's categories and the name-based checks below. Category "Exclude"
     leaves the transaction out.
  4. Names that unmistakably mean a card payment or a paycheck: left out,
     whatever the sign or Plaid's category.
  5. Plaid's categories for card payments, investment contributions, incoming
     transfers and income: left out.
  6. Weaker name-based checks when Plaid gives no category.
  7. Category from Plaid's category, else "Uncategorized".
"""

import re
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Account, CategoryMap, CategoryRule, Transaction

UNCATEGORIZED = "Uncategorized"
EXCLUDE = "Exclude"

# -- merchant names -------------------------------------------------------------

# Payment processor prefixes, e.g. "TST* Blue Bottle", "SQ *JOES CAFE", "PAYPAL *SPOTIFY"
_PREFIX = re.compile(r"^\s*(?:tst|sq|sp|dd|uep|paypal|pp|py|tcb|cko|sgr|bt|ic|in|fs|sms|lsp|sumup|zettle)\s*\*\s*", re.I)
_AFTER_MARK = re.compile(r"\s*[#*].*$")  # "TRADER JOE S #552 ..." -> "TRADER JOE S"
_TRAILING_CODE = re.compile(r"(?:\s+(?:store|str|no\.?|loc)?\s*[a-z]*\d[\w\-./]*)+\s*$", re.I)
_SPACES = re.compile(r"\s+")


def clean_merchant(name: str, merchant_name: str | None = None) -> str:
    """A tidy merchant name for display and rule matching."""
    if merchant_name and merchant_name.strip():
        return merchant_name.strip()
    s = _PREFIX.sub("", name or "")
    s = _AFTER_MARK.sub("", s)
    s = _TRAILING_CODE.sub("", s)
    s = _SPACES.sub(" ", s).strip(" -.,")
    if not s:
        s = (name or "Unknown").strip()
    if s.isupper():
        s = s.title().replace("'S ", "'s ")
    return s


def merchant_key(merchant: str) -> str:
    """Normalized key for grouping and for new rules created from a merchant."""
    return _SPACES.sub(" ", merchant.lower()).strip()


# -- rules ----------------------------------------------------------------------

@dataclass(frozen=True)
class Rule:
    id: int
    pattern: str
    category: str
    priority: int
    regex: re.Pattern | None

    def matches(self, haystack: str) -> bool:
        return bool(self.regex.search(haystack)) if self.regex else self.pattern in haystack


def load_rules(session: Session) -> list[Rule]:
    out = []
    for r in session.scalars(select(CategoryRule)):
        pat = r.pattern.strip().lower()
        regex = None
        if pat.startswith("re:"):
            try:
                regex = re.compile(r.pattern.strip()[3:], re.I)
            except re.error:
                continue  # a broken regex shouldn't stop syncing
        out.append(Rule(r.id, pat, r.category, r.priority, regex))
    # Highest priority first; on a tie the more specific (longer) pattern wins.
    return sorted(out, key=lambda r: (-r.priority, -len(r.pattern), r.id))


def match_rule(rules: list[Rule], t: Transaction) -> Rule | None:
    hay = " | ".join(x for x in (t.merchant, t.merchant_name, t.name) if x).lower()
    return next((r for r in rules if r.matches(hay)), None)


# -- Plaid category -> ours -----------------------------------------------------

_PFC_DETAILED = {
    "FOOD_AND_DRINK_GROCERIES": "Groceries",
    "RENT_AND_UTILITIES_RENT": "Housing",
    "LOAN_PAYMENTS_MORTGAGE_PAYMENT": "Housing",
    "LOAN_PAYMENTS_CAR_PAYMENT": "Transport",
    "GENERAL_SERVICES_INSURANCE": "Insurance",
    "PERSONAL_CARE_GYMS_AND_FITNESS_CENTERS": "Health",
    "HOME_IMPROVEMENT_FURNITURE": "Household",
    "HOME_IMPROVEMENT_HARDWARE": "Household",
    "HOME_IMPROVEMENT_REPAIR_AND_MAINTENANCE": "Household",
    "HOME_IMPROVEMENT_SECURITY": "Household",
    "HOME_IMPROVEMENT_OTHER_HOME_IMPROVEMENT": "Household",
    "GENERAL_SERVICES_AUTOMOTIVE": "Transport",
}
_PFC_PRIMARY = {
    "FOOD_AND_DRINK": "Dining",
    "TRANSPORTATION": "Transport",
    "TRAVEL": "Travel",
    "RENT_AND_UTILITIES": "Utilities",
    "MEDICAL": "Health",
    "ENTERTAINMENT": "Entertainment",
    "GENERAL_MERCHANDISE": "Shopping",
    "HOME_IMPROVEMENT": "Household",
}

# Plaid categories that are never spending (when not overridden by a rule)
_EXCLUDED_DETAILED = {
    "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT": "card payment",
    "TRANSFER_OUT_INVESTMENT_AND_RETIREMENT_FUNDS": "investment contribution",
    "TRANSFER_OUT_SAVINGS": "transfer",
}
_EXCLUDED_PRIMARY = {"TRANSFER_IN": "transfer", "INCOME": "income"}

# Names that unmistakably describe paying a credit card: left out whatever the
# sign or Plaid's category (sandbox and some banks report odd signs).
_CARD_PAYMENT_STRONG = re.compile(
    r"payment\s*-?\s*thank|automatic payment|autopay payment|"
    r"(credit\s*(card|crd)|card\s*services|\bcrd\b|\bcard\b|amex|american express|capital one|discover|citi|chase card)"
    r".*(payment|pmt|autopay|epay)|amex epayment",
    re.I,
)
# Weaker hints ("autopay", "online payment"): also used by utilities and insurers,
# so only trusted when Plaid gives no category and the sign fits.
_CARD_PAYMENT_TEXT = re.compile(
    _CARD_PAYMENT_STRONG.pattern + r"|autopay|thank you|online payment|mobile payment|e-?payment|ach pmt", re.I
)
# Paychecks and other income, whatever the sign.
_INCOME_TEXT = re.compile(r"payroll|direct dep|dir dep|electronic credit|gusto pay|\bsalary\b|adp wage", re.I)
# Savings-type accounts: money moved in or out, or interest. Never spending.
_SAVINGS_SUBTYPES = {"savings", "cd", "money market"}
_TRANSFER_TEXT = re.compile(r"transfer|xfer|zelle|venmo|\bach\b|from (checking|savings)|to (checking|savings)|deposit", re.I)


def load_category_map(session: Session) -> dict[str, str | None]:
    return {m.source: m.target for m in session.scalars(select(CategoryMap))}


def mapped(category: str | None, cat_map: dict[str, str | None] | None) -> str | None:
    """Apply renames/deletions (follows chains: A renamed to B, B renamed to C)."""
    seen = set()
    while category is not None and cat_map and category in cat_map and category not in seen:
        seen.add(category)
        category = cat_map[category]
    return category


def plaid_category(t: Transaction) -> str | None:
    if t.pfc_detailed and t.pfc_detailed in _PFC_DETAILED:
        return _PFC_DETAILED[t.pfc_detailed]
    if t.pfc_primary and t.pfc_primary in _PFC_PRIMARY:
        return _PFC_PRIMARY[t.pfc_primary]
    return None


# -- transfer matching ------------------------------------------------------------

def _transfer_candidate(t: Transaction) -> bool:
    kind = t.account.type
    if kind in ("credit", "loan"):
        return t.amount < 0  # a payment arriving; purchases are never one side of a transfer
    if kind in ("investment", "brokerage"):
        return True
    # Checking/savings: only with evidence that it's a payment or transfer.
    if t.pfc_primary in ("TRANSFER_IN", "TRANSFER_OUT", "LOAN_PAYMENTS"):
        return True
    return bool(_CARD_PAYMENT_TEXT.search(t.name) or _TRANSFER_TEXT.search(t.name))


def match_transfers(txns: list[Transaction], window_days: int = 4) -> dict[int, int]:
    """Pair money leaving one of your accounts with the same amount arriving in
    another within a few days. Returns {transaction id: paired transaction id}."""
    cands = [t for t in txns if not t.pending and t.amount != 0 and _transfer_candidate(t)]
    by_amount: dict[int, list[Transaction]] = {}
    for t in cands:
        by_amount.setdefault(round(t.amount * 100), []).append(t)
    pairs: dict[int, int] = {}
    for t in sorted(cands, key=lambda x: (x.date, x.id)):
        if t.id in pairs or t.amount <= 0:  # start from the money-out side
            continue
        best = None
        for u in by_amount.get(-round(t.amount * 100), []):
            if u.id in pairs or u.account_id == t.account_id:
                continue
            gap = abs((u.date - t.date).days)
            if gap <= window_days and (best is None or gap < abs((best.date - t.date).days)):
                best = u
        if best:
            pairs[t.id] = best.id
            pairs[best.id] = t.id
    return pairs


# -- classification ------------------------------------------------------------

@dataclass
class Result:
    category: str
    source: str  # rule, plaid, none
    rule_id: int | None
    excluded: bool
    reason: str | None


def classify(t: Transaction, rules: list[Rule], pair: Transaction | None,
             cat_map: dict[str, str | None] | None = None) -> Result:
    acct_type = t.account.type
    if acct_type in ("investment", "brokerage"):
        return Result(UNCATEGORIZED, "none", None, True, "investment account")
    if acct_type == "loan":
        return Result(UNCATEGORIZED, "none", None, True, "loan account")
    if acct_type == "depository" and (t.account.subtype or "").lower() in _SAVINGS_SUBTYPES:
        return Result(UNCATEGORIZED, "none", None, True, "savings account")

    # Set by hand for this one transaction: beats rules, Plaid and transfer matching.
    if t.manual_category:
        if t.manual_category == EXCLUDE:
            return Result(UNCATEGORIZED, "manual", None, True, "excluded by hand")
        return Result(t.manual_category, "manual", None, False, None)

    if pair is not None:
        other = pair.account.type
        if other == "loan" and t.amount > 0:
            # Mortgage/loan payment from checking: real spending; the loan side is left out.
            rule = match_rule(rules, t)
            if rule and rule.category != EXCLUDE:
                return Result(rule.category, "rule", rule.id, False, None)
            cat = mapped(plaid_category(t) or "Housing", cat_map)
            return Result(cat or UNCATEGORIZED, "plaid" if cat else "none", None, False, None)
        if acct_type == "credit" or other == "credit":
            return Result(UNCATEGORIZED, "none", None, True, "card payment")
        if other in ("investment", "brokerage"):
            return Result(UNCATEGORIZED, "none", None, True, "investment contribution")
        return Result(UNCATEGORIZED, "none", None, True, "transfer")

    rule = match_rule(rules, t)
    if rule:
        if rule.category == EXCLUDE:
            return Result(UNCATEGORIZED, "rule", rule.id, True, "rule")
        return Result(rule.category, "rule", rule.id, False, None)

    if acct_type in ("credit", "depository") and _CARD_PAYMENT_STRONG.search(t.name):
        return Result(UNCATEGORIZED, "none", None, True, "card payment")
    if acct_type == "depository" and _INCOME_TEXT.search(t.name):
        return Result(UNCATEGORIZED, "none", None, True, "income")

    reason = _EXCLUDED_DETAILED.get(t.pfc_detailed or "") or _EXCLUDED_PRIMARY.get(t.pfc_primary or "")
    if reason:
        return Result(UNCATEGORIZED, "none", None, True, reason)

    if not t.pfc_primary:
        if _CARD_PAYMENT_TEXT.search(t.name) and (acct_type == "credit" and t.amount < 0 or acct_type == "depository" and t.amount > 0):
            return Result(UNCATEGORIZED, "none", None, True, "card payment")
        if acct_type == "depository" and t.amount < 0 and _TRANSFER_TEXT.search(t.name):
            return Result(UNCATEGORIZED, "none", None, True, "transfer")

    raw = plaid_category(t)
    cat = mapped(raw, cat_map)
    if acct_type == "depository" and t.amount < 0 and raw is None:
        # Money arriving in checking/savings that isn't a recognisable refund: a deposit.
        return Result(UNCATEGORIZED, "none", None, True, "deposit")
    return Result(cat or UNCATEGORIZED, "plaid" if cat else "none", None, False, None)


def reclassify(session: Session, since_days: int | None = None) -> int:
    """Recompute categories and exclusions for all (or recent) transactions.

    Runs after every sync and whenever rules change. Returns how many changed."""
    q = select(Transaction).options(joinedload(Transaction.account))
    if since_days is not None:
        from datetime import date

        q = q.where(Transaction.date >= date.today() - timedelta(days=since_days))
    txns = list(session.scalars(q).unique())
    rules = load_rules(session)
    cat_map = load_category_map(session)
    pairs = match_transfers(txns)
    by_id = {t.id: t for t in txns}
    changed = 0
    for t in txns:
        pair = by_id.get(pairs.get(t.id, -1))
        r = classify(t, rules, pair, cat_map)
        new = (r.category, r.source, r.rule_id, r.excluded, r.reason, pair.id if pair else None)
        old = (t.category, t.category_source, t.rule_id, t.excluded, t.exclude_reason, t.transfer_pair_id)
        if new != old:
            (t.category, t.category_source, t.rule_id, t.excluded, t.exclude_reason, t.transfer_pair_id) = new
            changed += 1
    session.flush()
    return changed


def uncategorized_merchants(session: Session, since=None) -> list[dict]:  # noqa: ANN001
    """Merchants with counted spending but no category, biggest first.
    `since` (a date) limits it to transactions on or after that day."""
    rows: dict[str, dict] = {}
    q = (
        select(Transaction)
        .join(Account)
        .where(Transaction.excluded.is_(False), Transaction.category == UNCATEGORIZED, Account.hidden.is_(False))
    )
    if since is not None:
        q = q.where(Transaction.date >= since)
    hidden = hidden_transaction_ids(session)
    for t in session.scalars(q):
        if not is_shown(t, hidden):
            continue
        k = merchant_key(t.merchant)
        r = rows.setdefault(k, {"merchant": t.merchant, "key": k, "count": 0, "total": 0.0, "example": t.name,
                                "account": f"{t.account.type}/{t.account.subtype or '-'}",
                                "plaid": t.pfc_detailed or t.pfc_primary or "-",
                                "accounts": {}, "first": t.date, "last": t.date, "transactions": []})
        r["count"] += 1
        r["total"] += t.amount
        r["first"], r["last"] = min(r["first"], t.date), max(r["last"], t.date)
        name = account_label(t.account)
        r["accounts"][name] = t.account.owner  # card/account name -> me, husband or joint
        r["transactions"].append({"id": t.id, "date": t.date, "amount": t.amount, "account": name,
                                  "owner": t.account.owner, "description": t.name, "pending": t.pending})
    # Transactions of these merchants already categorized one at a time stay in the
    # list, marked done, so it's clear which ones were handled and which weren't.
    if rows:
        dq = select(Transaction).join(Account).where(Transaction.manual_category.is_not(None), Account.hidden.is_(False))
        if since is not None:
            dq = dq.where(Transaction.date >= since)
        for t in session.scalars(dq):
            r = rows.get(merchant_key(t.merchant))
            if r is None or not is_shown(t, hidden):
                continue
            r["done"] = r.get("done", 0) + 1
            r["transactions"].append({"id": t.id, "date": t.date, "amount": t.amount, "account": account_label(t.account),
                                      "owner": t.account.owner, "description": t.name, "pending": t.pending,
                                      "manual": t.manual_category})
    for r in rows.values():
        r.setdefault("done", 0)
        # Still to do first, then the ones already done; newest first within each.
        r["transactions"].sort(key=lambda x: (bool(x.get("manual")), -x["date"].toordinal()))
    return sorted(rows.values(), key=lambda r: -abs(r["total"]))


def set_by_hand(session: Session, limit: int = 50) -> list[Transaction]:
    """Transactions categorized one at a time, most recently changed first."""
    q = (select(Transaction).join(Account).options(joinedload(Transaction.account).joinedload(Account.item))
         .where(Transaction.manual_category.is_not(None), Account.hidden.is_(False))
         .order_by(Transaction.manual_set_at.desc().nulls_last(), Transaction.date.desc()).limit(limit))
    return list(session.scalars(q).unique())


def account_label(a: Account) -> str:
    """'Sapphire Preferred ••9876 (Chase)': enough to find the statement."""
    inst = a.item.institution_name if a.item is not None else None
    s = a.name + (f" ••{a.mask}" if a.mask else "")
    return f"{s} ({inst})" if inst and inst.lower() not in a.name.lower() else s


def top_merchants(session: Session, since, limit: int = 60) -> list[dict]:  # noqa: ANN001
    """Merchants with counted spending since a date, biggest first, with their category."""
    rows: dict[str, dict] = {}
    q = (
        select(Transaction)
        .join(Account)
        .where(Transaction.excluded.is_(False), Transaction.date >= since, Account.hidden.is_(False))
    )
    hidden = hidden_transaction_ids(session)
    for t in session.scalars(q):
        if not is_shown(t, hidden):
            continue
        k = merchant_key(t.merchant)
        r = rows.setdefault(k, {"merchant": t.merchant, "key": k, "count": 0, "total": 0.0, "categories": {},
                                "source": t.category_source})
        r["count"] += 1
        r["total"] += t.amount
        r["categories"][t.category] = r["categories"].get(t.category, 0) + 1
    out = sorted(rows.values(), key=lambda r: -r["total"])[:limit]
    for r in out:
        r["category"] = max(r["categories"], key=r["categories"].get)
    return out


def hidden_transaction_ids(session: Session) -> set[int]:
    """Transactions in hidden accounts. Their matched other halves (a payment from
    checking to a hidden card or loan, a transfer to a hidden savings account) are
    hidden along with them, so hiding an account hides everything tied to it."""
    return set(session.scalars(select(Transaction.id).join(Account).where(Account.hidden.is_(True))))


def is_shown(t: Transaction, hidden_ids: set[int]) -> bool:
    return not t.account.hidden and t.transfer_pair_id not in hidden_ids


def find_transactions(session: Session, q: str, limit: int = 50) -> list[Transaction]:
    """Transactions whose merchant or description contains `q`, or whose amount
    equals it (e.g. "84.12"). Newest first. Hidden accounts are left out."""
    q = q.strip()
    if not q:
        return []
    cond = Transaction.merchant.ilike(f"%{q}%") | Transaction.name.ilike(f"%{q}%")
    try:
        amount = float(q.replace("$", "").replace(",", ""))
        cond = cond | ((Transaction.amount > abs(amount) - 0.005) & (Transaction.amount < abs(amount) + 0.005))
        cond = cond | ((Transaction.amount < -abs(amount) + 0.005) & (Transaction.amount > -abs(amount) - 0.005))
    except ValueError:
        pass
    stmt = (select(Transaction).join(Account).options(joinedload(Transaction.account).joinedload(Account.item))
            .where(Account.hidden.is_(False), cond).order_by(Transaction.date.desc(), Transaction.id.desc()).limit(limit))
    return list(session.scalars(stmt).unique())


def search_merchants(session: Session, q: str, limit: int = 40) -> list[dict]:
    """Merchants whose name (or the bank's description) contains `q`, over all
    dates, with how their transactions are categorized now. Biggest first."""
    q = q.strip()
    if not q:
        return []
    stmt = (select(Transaction).join(Account).options(joinedload(Transaction.account))
            .where(Account.hidden.is_(False), Transaction.merchant.ilike(f"%{q}%") | Transaction.name.ilike(f"%{q}%")))
    hidden = hidden_transaction_ids(session)
    rows: dict[str, dict] = {}
    for t in session.scalars(stmt).unique():
        if not is_shown(t, hidden):
            continue
        k = merchant_key(t.merchant)
        r = rows.setdefault(k, {"merchant": t.merchant, "key": k, "count": 0, "total": 0.0, "first": t.date,
                                "last": t.date, "now": {}, "manual": 0, "spending": 0})
        r["count"] += 1
        r["first"], r["last"] = min(r["first"], t.date), max(r["last"], t.date)
        label = "Not spending" if t.excluded else t.category
        r["now"][label] = r["now"].get(label, 0) + 1
        if not t.excluded:
            r["total"] += t.amount
            r["spending"] += 1
        if t.manual_category:
            r["manual"] += 1
    out = sorted(rows.values(), key=lambda r: (-abs(r["total"]), r["merchant"].casefold()))[:limit]
    for r in out:
        r["now"] = sorted(r["now"].items(), key=lambda x: -x[1])
        r["category"] = r["now"][0][0]
    return out


def priority_to_win(session: Session, merchant_pattern: str, base: int = 60) -> int:
    """A priority high enough for a new rule to beat every rule that currently
    categorizes this merchant's transactions (e.g. the built-in 'costco' rule)."""
    rules = load_rules(session)
    best = base
    for t in session.scalars(select(Transaction).options(joinedload(Transaction.account))).unique():
        if merchant_key(t.merchant) != merchant_pattern:
            continue
        r = match_rule(rules, t)
        if r is not None and r.pattern != merchant_pattern:
            best = max(best, r.priority + 1)
    return min(best, 1000)
