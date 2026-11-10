"""Linking, reconnecting and removing bank logins, and refreshing account lists."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import crypto
from app.models import Account, PlaidItem
from app.plaid_client import PlaidClient, PlaidError

# Plaid account type -> the feed's account type
FEED_TYPES = {"depository": "cash", "credit": "credit", "loan": "loan", "investment": "investment", "brokerage": "investment"}


def access_token(item: PlaidItem) -> str:
    return crypto.decrypt(item.access_token_enc)


def link_new_item(session: Session, plaid: PlaidClient, person: str, public_token: str) -> dict:
    """Exchange a public token from Link and store the new login and its accounts."""
    token, plaid_item_id = plaid.exchange_public_token(public_token)
    existing = session.scalar(select(PlaidItem).where(PlaidItem.plaid_item_id == plaid_item_id))
    if existing:
        return {"item_id": existing.id, "institution": existing.institution_name, "accounts": [], "duplicates": []}

    item_info = plaid.get_item(token)
    institution_id = item_info.get("institution_id")
    institution_name = None
    if institution_id:
        try:
            institution_name = plaid.get_institution(institution_id).get("name")
        except PlaidError:
            pass

    item = PlaidItem(
        plaid_item_id=plaid_item_id,
        linked_by=person,
        institution_id=institution_id,
        institution_name=institution_name or "Unknown institution",
        access_token_enc=crypto.encrypt(token),
        status="ok",
    )
    session.add(item)
    session.flush()
    new_accounts = refresh_accounts(session, plaid, item)

    # The same account linked twice (e.g. a joint account linked by each of you)
    # would be counted twice. Hide the new copy; it can be shown again on the page.
    duplicates = []
    for acct in new_accounts:
        twin = session.scalar(
            select(Account)
            .join(PlaidItem)
            .where(
                PlaidItem.institution_id == institution_id,
                PlaidItem.id != item.id,
                Account.mask == acct.mask,
                Account.subtype == acct.subtype,
                Account.hidden.is_(False),
            )
        )
        if acct.mask and twin:
            acct.hidden = True
            duplicates.append(acct.name)
    session.commit()
    return {
        "item_id": item.id,
        "institution": item.institution_name,
        "accounts": [a.name for a in new_accounts],
        "duplicates": duplicates,
    }


def refresh_accounts(session: Session, plaid: PlaidClient, item: PlaidItem) -> list[Account]:
    """Fetch the login's accounts and balances; returns accounts seen for the first time."""
    try:
        accounts = plaid.get_accounts(access_token(item))
    except PlaidError as e:
        record_error(item, e)
        session.commit()
        raise
    new = []
    by_id = {a.plaid_account_id: a for a in item.accounts}
    for a in accounts:
        row = by_id.get(a["account_id"])
        if row is None:
            row = Account(plaid_account_id=a["account_id"], owner=item.linked_by)
            item.accounts.append(row)
            new.append(row)
        row.name = a.get("name") or "Account"
        row.official_name = a.get("official_name")
        row.mask = a.get("mask")
        row.type = a.get("type") or "other"
        row.subtype = a.get("subtype")
        bal = a.get("balances") or {}
        row.current_balance = bal.get("current")
        row.available_balance = bal.get("available")
        row.iso_currency_code = bal.get("iso_currency_code")
    item.status = "ok"
    item.last_error = None
    session.flush()
    return new


def record_error(item: PlaidItem, e: PlaidError) -> None:
    item.status = "reauth_required" if e.needs_reauth else "error"
    item.last_error = f"{e.error_code}: {e.message}"[:500]


def mark_reconnected(session: Session, plaid: PlaidClient, item: PlaidItem) -> None:
    """After Link update mode succeeds, check the login works and clear the warning."""
    refresh_accounts(session, plaid, item)
    session.commit()


def remove_item(session: Session, plaid: PlaidClient, item: PlaidItem) -> None:
    """Stop Plaid's access at the bank, then delete the login and its accounts here."""
    try:
        plaid.remove_item(access_token(item))
    except PlaidError as e:
        # Already gone at Plaid: fine. Anything else: keep it so it can be retried.
        if e.error_code not in {"ITEM_NOT_FOUND", "INVALID_ACCESS_TOKEN"}:
            raise
    session.delete(item)
    session.commit()
