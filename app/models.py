"""Database tables. Change these only together with a new Alembic migration."""

from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, String, Text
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
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    item: Mapped[PlaidItem] = relationship(back_populates="accounts")


class Setting(Base):
    """Manual values Plaid can't provide (home value, incomes, ...)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
