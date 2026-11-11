"""Syncing: pull new, changed and removed transactions from Plaid for every
linked login, refresh balances, then re-run the cleaning rules.

Runs daily (in a background thread) and on demand ("Sync now", `finances sync`).
A lock file makes sure only one sync runs at a time, even across processes.
"""

import fcntl
import logging
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import cleaning, investments, linking
from app.config import get_settings
from app.models import Account, PlaidItem, SyncRun, Transaction
from app.plaid_client import PlaidClient, PlaidError, get_plaid
from app.redact import redact

log = logging.getLogger(__name__)

# The login doesn't have (or doesn't support) this product: skip quietly.
NO_PRODUCT = {
    "PRODUCTS_NOT_SUPPORTED", "PRODUCT_NOT_ENABLED", "PRODUCT_NOT_READY", "NO_INVESTMENT_ACCOUNTS",
    "NO_INVESTMENT_AUTH_ACCOUNTS", "NO_LIABILITY_ACCOUNTS", "ADDITIONAL_CONSENT_REQUIRED",
}
MIN_SECONDS_BETWEEN_MANUAL = 60


class SyncBusy(Exception):
    pass


@contextmanager
def _lock():
    s = get_settings()
    if s.database_url.startswith("sqlite:///"):
        path = Path(s.database_url.removeprefix("sqlite:///")).parent / "sync.lock"
    else:
        path = Path("sync.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SyncBusy("A sync is already running.") from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _parse_date(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def _apply(session: Session, accounts: dict[str, Account], t: dict) -> bool:
    acct = accounts.get(t["account_id"])
    if acct is None:
        return False
    row = session.scalar(select(Transaction).where(Transaction.plaid_transaction_id == t["transaction_id"]))
    if row is None:
        row = Transaction(plaid_transaction_id=t["transaction_id"])
        session.add(row)
    pfc = t.get("personal_finance_category") or {}
    row.account_id = acct.id
    row.account = acct
    row.date = _parse_date(t.get("date"))
    row.authorized_date = _parse_date(t.get("authorized_date"))
    row.amount = float(t.get("amount") or 0)
    row.iso_currency_code = t.get("iso_currency_code")
    row.name = (t.get("name") or t.get("merchant_name") or "Unknown")[:300]
    row.merchant_name = (t.get("merchant_name") or None) and t["merchant_name"][:200]
    row.merchant = cleaning.clean_merchant(row.name, row.merchant_name)[:200]
    row.pfc_primary = pfc.get("primary")
    row.pfc_detailed = pfc.get("detailed")
    row.payment_channel = t.get("payment_channel")
    row.pending = bool(t.get("pending"))
    return True


def sync_item(session: Session, plaid: PlaidClient, item: PlaidItem) -> dict:
    """Sync one login: balances, transactions, holdings, liabilities. Returns counts.
    Raises PlaidError (already recorded on the item) if the login can't be read."""
    token = linking.access_token(item)

    # Balances and new accounts first, so new transactions have an account to go to.
    linking.refresh_accounts(session, plaid, item)
    stats = _sync_transactions(session, plaid, item, token)
    stats["holdings"] = _sync_holdings(session, plaid, item, token)
    stats["liabilities"] = _sync_liabilities(plaid, item, token)

    item.last_synced_at = datetime.now(timezone.utc)
    item.status = "ok"
    item.last_error = None
    return stats


def _optional(fn, item: PlaidItem):  # noqa: ANN001, ANN202
    """Run a Plaid call for a product the login may not have; None if it doesn't."""
    try:
        return fn()
    except PlaidError as e:
        if e.error_code in NO_PRODUCT:
            log.info("%s: %s, skipped", item.institution_name, e.error_code)
            return None
        linking.record_error(item, e)
        raise


def _sync_transactions(session: Session, plaid: PlaidClient, item: PlaidItem, token: str) -> dict:
    stats = {"added": 0, "modified": 0, "removed": 0}
    start = item.transactions_cursor
    for restart in range(3):
        cursor, added, modified, removed = start, [], [], []
        try:
            while True:
                r = plaid.transactions_sync(token, cursor)
                added += r.get("added", [])
                modified += r.get("modified", [])
                removed += r.get("removed", [])
                cursor = r.get("next_cursor") or cursor
                if not r.get("has_more"):
                    break
            break
        except PlaidError as e:
            if e.error_code == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION" and restart < 2:
                continue  # Plaid's data changed mid-way: start this login over
            if e.error_code in NO_PRODUCT:
                return stats  # e.g. an investment-only login
            linking.record_error(item, e)
            raise

    accounts = {a.plaid_account_id: a for a in item.accounts}
    if removed:
        ids = [x["transaction_id"] for x in removed]
        stats["removed"] = session.execute(delete(Transaction).where(Transaction.plaid_transaction_id.in_(ids))).rowcount
    for t in added:
        stats["added"] += _apply(session, accounts, t)
    for t in modified:
        stats["modified"] += _apply(session, accounts, t)
    item.transactions_cursor = cursor
    return stats


def _sync_holdings(session: Session, plaid: PlaidClient, item: PlaidItem, token: str) -> int:
    # Only ask when the login has investment accounts (asking can add the product to the login).
    if not any(a.type in ("investment", "brokerage") for a in item.accounts):
        return 0
    data = _optional(lambda: plaid.investments_holdings(token), item)
    return investments.apply_holdings(session, item, data) if data else 0


def _sync_liabilities(plaid: PlaidClient, item: PlaidItem, token: str) -> int:
    if not any(a.type in ("credit", "loan") for a in item.accounts):
        return 0
    data = _optional(lambda: plaid.liabilities(token), item)
    return investments.apply_liabilities(item, data) if data else 0


def run_sync(session: Session, plaid: PlaidClient, trigger: str) -> SyncRun:
    """Sync every login, then re-run the cleaning rules. Raises SyncBusy if one is running."""
    with _lock():
        run = SyncRun(trigger=trigger)
        session.add(run)
        session.commit()
        totals = {"added": 0, "modified": 0, "removed": 0, "holdings": 0, "liabilities": 0}
        problems = []
        items = session.scalars(select(PlaidItem).order_by(PlaidItem.id)).all()
        for item in items:
            try:
                stats = sync_item(session, plaid, item)
                for k in totals:
                    totals[k] += stats[k]
                session.commit()
            except PlaidError as e:
                session.rollback()
                fresh = session.get(PlaidItem, item.id)
                linking.record_error(fresh, e)
                session.commit()
                problems.append(f"{item.institution_name}: {'needs login' if e.needs_reauth else e.error_code}")
            except Exception as e:  # keep going with the other logins
                session.rollback()
                log.exception("Sync of item %s failed", item.id)
                problems.append(f"{item.institution_name}: {type(e).__name__}")
        changed = cleaning.reclassify(session)
        run.finished_at = datetime.now(timezone.utc)
        run.ok = not problems
        run.summary = redact(
            f"{len(items)} login{'s' if len(items) != 1 else ''}: {totals['added']} new, {totals['modified']} changed, "
            f"{totals['removed']} removed, {changed} recategorized; {totals['holdings']} holdings, "
            f"{totals['liabilities']} loans/cards updated."
            + (" Problems: " + "; ".join(problems) + "." if problems else "")
        )
        session.commit()
        log.info("Sync (%s) finished: %s", trigger, run.summary)
        return run


# -- background running --------------------------------------------------------------

_state = threading.Lock()
_running = False


def is_running() -> bool:
    return _running


def _run_in_thread(trigger: str) -> None:
    global _running
    from app.db import _sessionmaker

    try:
        with _sessionmaker()() as session:
            run_sync(session, get_plaid(), trigger)
    except SyncBusy:
        log.info("Sync (%s) skipped: another sync is running", trigger)
    except Exception:
        log.exception("Sync (%s) failed", trigger)
    finally:
        with _state:
            _running = False


def start_background(trigger: str) -> bool:
    """Start a sync in a background thread. False if one is already running here."""
    global _running
    with _state:
        if _running:
            return False
        _running = True
    threading.Thread(target=_run_in_thread, args=(trigger,), name=f"sync-{trigger}", daemon=True).start()
    return True


def last_run(session: Session) -> SyncRun | None:
    return session.scalar(select(SyncRun).order_by(SyncRun.id.desc()).limit(1))


def seconds_until(hour: int, now: datetime | None = None) -> float:
    now = now or datetime.now()
    nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


def _scheduler(stop: threading.Event) -> None:
    from app.db import _sessionmaker

    # Catch up after downtime: if the last good sync is over a day old, sync soon.
    if stop.wait(120):
        return
    with _sessionmaker()() as session:
        last_ok = session.scalar(select(SyncRun).where(SyncRun.ok.is_(True)).order_by(SyncRun.id.desc()).limit(1))
        stale = last_ok is None or last_ok.finished_at is None or (
            datetime.now(timezone.utc) - last_ok.finished_at.replace(tzinfo=timezone.utc) > timedelta(hours=26)
        )
        has_items = session.scalar(select(PlaidItem.id).limit(1)) is not None
    if stale and has_items:
        start_background("schedule")
    while not stop.is_set():
        if stop.wait(seconds_until(get_settings().sync_hour)):
            return
        start_background("schedule")
        time.sleep(1)


def start_scheduler() -> threading.Event:
    stop = threading.Event()
    threading.Thread(target=_scheduler, args=(stop,), name="sync-scheduler", daemon=True).start()
    return stop
