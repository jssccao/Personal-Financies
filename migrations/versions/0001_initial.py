"""Initial tables: linked logins, accounts, manual settings.

Revision ID: 0001
Revises:
Create Date: 2026-11-10
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plaid_items",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("plaid_item_id", sa.String(100), nullable=False, unique=True),
        sa.Column("linked_by", sa.String(10), nullable=False),
        sa.Column("institution_id", sa.String(50)),
        sa.Column("institution_name", sa.String(200)),
        sa.Column("access_token_enc", sa.Text, nullable=False),
        sa.Column("transactions_cursor", sa.Text),
        sa.Column("status", sa.String(20), nullable=False, server_default="ok"),
        sa.Column("last_error", sa.Text),
        sa.Column("last_synced_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("linked_by IN ('me','husband')", name="ck_items_linked_by"),
    )
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("item_id", sa.Integer, sa.ForeignKey("plaid_items.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("plaid_account_id", sa.String(100), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("official_name", sa.String(200)),
        sa.Column("mask", sa.String(10)),
        sa.Column("type", sa.String(30), nullable=False),
        sa.Column("subtype", sa.String(50)),
        sa.Column("owner", sa.String(10), nullable=False),
        sa.Column("hidden", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("current_balance", sa.Float),
        sa.Column("available_balance", sa.Float),
        sa.Column("iso_currency_code", sa.String(3)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("owner IN ('me','husband','joint')", name="ck_accounts_owner"),
    )
    op.create_table(
        "settings",
        sa.Column("key", sa.String(50), primary_key=True),
        sa.Column("value", sa.Text, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("settings")
    op.drop_table("accounts")
    op.drop_table("plaid_items")
