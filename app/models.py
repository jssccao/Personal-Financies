"""Database tables. Change these only together with a new Alembic migration."""

import datetime as dt
from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

PEOPLE = ("me", "husband")
OWNERS = ("me", "husband", "joint")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PlaidItem(Base):
    """One linked login at one institution (Plaid calls this an Item)."""

    __tablename__ = "plaid_items"
    __table_args__ = (CheckConstraint("linked_by IN ('me','husband')", name="ck_items_linked_by"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plaid_item_id: Mapped[str] = mapped_column(String(100), unique=True)
    linked_by: Mapped[str] = mapped_column(String(10))  # 'me' or 'husband'
    institution_id: Mapped[str | None] = mapped_column(String(50))
    institution_name: Mapped[str | None] = mapped_column(String(200))
    # Fernet ciphertext. Never decrypted outside app.crypto / the Plaid client.
    access_token_enc: Mapped[str] = mapped_column(Text)
    transactions_cursor: Mapped[str | None] = mapped_column(Text)
    # 'ok', 'reauth_required' (show a reconnect link) or 'error'
    status: Mapped[str] = mapped_column(String(20), default="ok")
    last_error: Mapped[str | None] = mapped_column(Text)  # already redacted
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    accounts: Mapped[list["Account"]] = relationship(back_populates="item", cascade="all, delete-orphan")


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (CheckConstraint("owner IN ('me','husband','joint')", name="ck_accounts_owner"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("plaid_items.id", ondelete="CASCADE"), index=True)
    plaid_account_id: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    official_name: Mapped[str | None] = mapped_column(String(200))
    mask: Mapped[str | None] = mapped_column(String(10))  # last 2-4 digits only, as Plaid returns it
    type: Mapped[str] = mapped_column(String(30))  # Plaid type: depository, credit, loan, investment
    subtype: Mapped[str | None] = mapped_column(String(50))
    owner: Mapped[str] = mapped_column(String(10))  # 'me', 'husband' or 'joint'
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    current_balance: Mapped[float | None] = mapped_column(Float)
    available_balance: Mapped[float | None] = mapped_column(Float)
    iso_currency_code: Mapped[str | None] = mapped_column(String(3))
    # Liabilities (credit cards, mortgage, other loans), from Plaid Liabilities
    rate: Mapped[float | None] = mapped_column(Float)  # % per year (purchase APR for cards)
    payment: Mapped[float | None] = mapped_column(Float)  # monthly payment (minimum payment for cards)
    original_balance: Mapped[float | None] = mapped_column(Float)  # loans: amount originally borrowed
    next_payment_due: Mapped[dt.date | None] = mapped_column(Date)
    liabilities_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    holdings_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    item: Mapped[PlaidItem] = relationship(back_populates="accounts")
    transactions: Mapped[list["Transaction"]] = relationship(back_populates="account", cascade="all, delete-orphan")
    holdings: Mapped[list["Holding"]] = relationship(back_populates="account", cascade="all, delete-orphan")


class Holding(Base):
    """One position in an investment account (replaced on every sync)."""

    __tablename__ = "holdings"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    security_id: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    ticker: Mapped[str | None] = mapped_column(String(30))
    security_type: Mapped[str | None] = mapped_column(String(40))  # Plaid: equity, etf, mutual fund, fixed income, cash...
    security_subtype: Mapped[str | None] = mapped_column(String(60))
    quantity: Mapped[float | None] = mapped_column(Float)
    value: Mapped[float] = mapped_column(Float)
    # Share of this holding in each asset class, e.g. {"Stocks": 0.9, "Bonds": 0.1}, as JSON
    asset_classes: Mapped[str] = mapped_column(Text)

    account: Mapped[Account] = relationship(back_populates="holdings")


class Setting(Base):
    """Manual values Plaid can't provide (home value, incomes, ...)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Transaction(Base):
    """A transaction as Plaid reports it, plus our cleaning results.

    `amount` keeps Plaid's sign: positive = money out (a purchase), negative =
    money in (a refund, credit or deposit). That is also the feed's convention
    for spending.
    """

    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    plaid_transaction_id: Mapped[str] = mapped_column(String(100), unique=True)
    date: Mapped[dt.date] = mapped_column(Date, index=True)
    authorized_date: Mapped[dt.date | None] = mapped_column(Date)
    amount: Mapped[float] = mapped_column(Float)
    iso_currency_code: Mapped[str | None] = mapped_column(String(3))
    name: Mapped[str] = mapped_column(String(300))  # raw description from the bank
    merchant_name: Mapped[str | None] = mapped_column(String(200))  # Plaid's merchant name, if any
    merchant: Mapped[str] = mapped_column(String(200))  # cleaned name shown on the dashboard
    pfc_primary: Mapped[str | None] = mapped_column(String(60))  # Plaid personal finance category
    pfc_detailed: Mapped[str | None] = mapped_column(String(100))
    payment_channel: Mapped[str | None] = mapped_column(String(20))
    pending: Mapped[bool] = mapped_column(Boolean, default=False)

    # Cleaning results (recomputed whenever rules change or a sync runs)
    category: Mapped[str] = mapped_column(String(50), default="Uncategorized")
    category_source: Mapped[str] = mapped_column(String(10), default="none")  # rule, plaid, none
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("category_rules.id", ondelete="SET NULL"))
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)
    exclude_reason: Mapped[str | None] = mapped_column(String(40))
    transfer_pair_id: Mapped[int | None] = mapped_column(Integer)
    # Set by hand for this one transaction (a category name, or "Exclude").
    # Beats rules and Plaid; kept across syncs.
    manual_category: Mapped[str | None] = mapped_column(String(50))
    manual_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    account: Mapped[Account] = relationship(back_populates="transactions")


class Category(Base):
    __tablename__ = "categories"

    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    sort: Mapped[int] = mapped_column(Integer, default=100)


class CategoryMap(Base):
    """Renamed and deleted categories, applied to categories that come from
    Plaid (rules name their category directly). target None = deleted, so the
    transactions fall back to Uncategorized."""

    __tablename__ = "category_map"

    source: Mapped[str] = mapped_column(String(50), primary_key=True)
    target: Mapped[str | None] = mapped_column(String(50))


class CategoryRule(Base):
    """Merchant pattern -> category. Higher priority wins; ties go to the longer pattern.

    `pattern` is matched case-insensitively as a substring of the cleaned
    merchant, Plaid's merchant name and the raw description. Prefix it with
    `re:` for a regular expression. Category `Exclude` leaves matches out of
    spending.
    """

    __tablename__ = "category_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    pattern: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(50))
    priority: Mapped[int] = mapped_column(Integer, default=50)
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    trigger: Mapped[str] = mapped_column(String(20))  # schedule, manual, cli
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ok: Mapped[bool | None] = mapped_column(Boolean)
    summary: Mapped[str | None] = mapped_column(Text)  # redacted
