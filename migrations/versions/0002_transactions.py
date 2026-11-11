"""Transactions, categories, category rules (seeded), sync runs.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-11
"""

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

CATEGORIES = ["Housing", "Groceries", "Dining", "Transport", "Utilities", "Insurance", "Shopping", "Travel",
              "Health", "Entertainment", "Subscriptions", "Household", "Credits"]

# (pattern, category, priority, note)
RULES = [
    ("payrange", "Household", 100, "Laundry"),
    ("costco", "Groceries", 100, None),
    ("allstate", "Insurance", 100, "Real insurance charges, not card payments"),
    ("tesla supercharger", "Transport", 100, None),
    ("supercharger", "Transport", 90, None),
    ("chargepoint", "Transport", 100, None),
    ("paze credit", "Credits", 100, None),
    ("annual fee refund", "Credits", 100, None),
    ("annual membership fee credit", "Credits", 100, None),
    ("fee refund", "Credits", 90, None),
    # Common subscriptions (Plaid files most of these under Entertainment)
    ("netflix", "Subscriptions", 50, None),
    ("spotify", "Subscriptions", 50, None),
    ("hulu", "Subscriptions", 50, None),
    ("disney plus", "Subscriptions", 50, None),
    ("disneyplus", "Subscriptions", 50, None),
    ("youtube premium", "Subscriptions", 50, None),
    ("apple.com/bill", "Subscriptions", 50, None),
    ("icloud", "Subscriptions", 50, None),
]


def upgrade() -> None:
    categories = op.create_table(
        "categories",
        sa.Column("name", sa.String(50), primary_key=True),
        sa.Column("sort", sa.Integer, nullable=False, server_default="100"),
    )
    rules = op.create_table(
        "category_rules",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("pattern", sa.String(200), nullable=False),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("priority", sa.Integer, nullable=False, server_default="50"),
        sa.Column("note", sa.String(200)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "transactions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("plaid_transaction_id", sa.String(100), nullable=False, unique=True),
        sa.Column("date", sa.Date, nullable=False, index=True),
        sa.Column("authorized_date", sa.Date),
        sa.Column("amount", sa.Float, nullable=False),
        sa.Column("iso_currency_code", sa.String(3)),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("merchant_name", sa.String(200)),
        sa.Column("merchant", sa.String(200), nullable=False),
        sa.Column("pfc_primary", sa.String(60)),
        sa.Column("pfc_detailed", sa.String(100)),
        sa.Column("payment_channel", sa.String(20)),
        sa.Column("pending", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("category", sa.String(50), nullable=False, server_default="Uncategorized"),
        sa.Column("category_source", sa.String(10), nullable=False, server_default="none"),
        sa.Column("rule_id", sa.Integer, sa.ForeignKey("category_rules.id", ondelete="SET NULL")),
        sa.Column("excluded", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("exclude_reason", sa.String(40)),
        sa.Column("transfer_pair_id", sa.Integer),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "sync_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("ok", sa.Boolean),
        sa.Column("summary", sa.Text),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(categories, [{"name": n, "sort": i} for i, n in enumerate(CATEGORIES)])
    op.bulk_insert(rules, [{"pattern": p, "category": c, "priority": pr, "note": n, "created_at": now} for p, c, pr, n in RULES])


def downgrade() -> None:
    op.drop_table("sync_runs")
    op.drop_table("transactions")
    op.drop_table("category_rules")
    op.drop_table("categories")
