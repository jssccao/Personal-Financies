"""Manual values Plaid can't provide, stored in the settings table."""

from sqlalchemy.orm import Session

from app.models import Setting

# key -> (label, help). Numbers are stored as text.
FIELDS = {
    "income_me": ("Your monthly income", "Take-home pay per month. The dashboard's Saved figure is income minus spending."),
    "income_husband": ("Husband's monthly income", "Take-home pay per month."),
    "home_value": ("Home value", "Estimated market value; shown as a property account."),
    "mortgage_original_balance": ("Mortgage original balance", "Only needed if Plaid doesn't report it."),
    "mortgage_balance": ("Mortgage balance (manual)", "Only if the mortgage isn't linked through Plaid."),
    "mortgage_rate": ("Mortgage rate % (manual)", "Only if Plaid doesn't report it."),
    "mortgage_payment": ("Mortgage monthly payment (manual)", "Only if Plaid doesn't report it."),
}


def get_number(session: Session, key: str) -> float | None:
    row = session.get(Setting, key)
    if row is None or row.value.strip() == "":
        return None
    try:
        return float(row.value.replace(",", "").replace("$", "").replace("%", ""))
    except ValueError:
        return None


def set_value(session: Session, key: str, value: str | None) -> None:
    if key not in FIELDS:
        raise KeyError(key)
    row = session.get(Setting, key)
    value = (value or "").strip()
    if not value:
        if row:
            session.delete(row)
        return
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value


def all_values(session: Session) -> dict[str, float | None]:
    return {k: get_number(session, k) for k in FIELDS}
