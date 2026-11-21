"""Per-transaction category set by hand.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-21
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("transactions") as b:
        b.add_column(sa.Column("manual_category", sa.String(50)))


def downgrade() -> None:
    with op.batch_alter_table("transactions") as b:
        b.drop_column("manual_category")
