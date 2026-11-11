"""A strict check of the /api/finances format described in feed-spec.md."""

import re

TYPES = {"cash", "investment", "property", "credit", "loan"}
OWNERS = {"me", "husband", "joint"}
ACCOUNT_KEYS = {"name", "type", "owner", "balance"}
OPTIONAL_KEYS = {"investment": {"allocation"}, "loan": {"originalBalance", "rate", "payment"}}
TXN_KEYS = {"date", "description", "amount", "category", "account", "person"}
num = (int, float)


def check(feed: dict) -> list[str]:
    errs = []
    if set(feed) != {"monthlyIncome", "accounts", "transactions"}:
        errs.append(f"top-level keys {sorted(feed)}")
    inc = feed.get("monthlyIncome", {})
    if set(inc) != {"me", "husband"} or not all(isinstance(v, num) and not isinstance(v, bool) for v in inc.values()):
        errs.append(f"monthlyIncome {inc}")
    for a in feed.get("accounts", []):
        extra = set(a) - ACCOUNT_KEYS - OPTIONAL_KEYS.get(a.get("type"), set())
        if not ACCOUNT_KEYS <= set(a) or extra:
            errs.append(f"account keys {sorted(a)}")
        if a.get("type") not in TYPES or a.get("owner") not in OWNERS:
            errs.append(f"account type/owner {a}")
        if not isinstance(a.get("name"), str) or not a["name"]:
            errs.append(f"account name {a}")
        if not isinstance(a.get("balance"), num):
            errs.append(f"balance {a}")
        elif a["type"] in ("credit", "loan") and a["balance"] > 0:
            errs.append(f"liability not negative {a}")
        if "allocation" in a:
            mix = a["allocation"]
            if not set(mix) <= {"Stocks", "Bonds", "Cash", "Other"} or abs(sum(mix.values()) - 1) > 0.001:
                errs.append(f"allocation {mix}")
    names = {a["name"] for a in feed.get("accounts", [])}
    for t in feed.get("transactions", []):
        if set(t) != TXN_KEYS:
            errs.append(f"transaction keys {sorted(t)}")
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", t["date"]):
            errs.append(f"date {t['date']}")
        if not isinstance(t["amount"], num) or t["amount"] == 0:
            errs.append(f"amount {t}")
        if t["person"] not in OWNERS:
            errs.append(f"person {t}")
        if not isinstance(t["description"], str) or not isinstance(t["category"], str):
            errs.append(f"strings {t}")
        if t["account"] not in names:
            errs.append(f"unknown account {t['account']}")
    return errs
