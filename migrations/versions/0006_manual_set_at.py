"""When a transaction's category was set by hand.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-21
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("transactions") as b:
        b.add_column(sa.Column("manual_set_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    with op.batch_alter_table("transactions") as b:
        b.drop_column("manual_set_at")
