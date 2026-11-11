"""Investment holdings; liability details on accounts.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("accounts") as b:
        b.add_column(sa.Column("rate", sa.Float))
        b.add_column(sa.Column("payment", sa.Float))
        b.add_column(sa.Column("original_balance", sa.Float))
        b.add_column(sa.Column("next_payment_due", sa.Date))
        b.add_column(sa.Column("liabilities_updated_at", sa.DateTime(timezone=True)))
        b.add_column(sa.Column("holdings_updated_at", sa.DateTime(timezone=True)))
    op.create_table(
        "holdings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("security_id", sa.String(100), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("ticker", sa.String(30)),
        sa.Column("security_type", sa.String(40)),
        sa.Column("security_subtype", sa.String(60)),
        sa.Column("quantity", sa.Float),
        sa.Column("value", sa.Float, nullable=False),
        sa.Column("asset_classes", sa.Text, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("holdings")
    with op.batch_alter_table("accounts") as b:
        for c in ("holdings_updated_at", "liabilities_updated_at", "next_payment_due", "original_balance", "payment", "rate"):
            b.drop_column(c)
