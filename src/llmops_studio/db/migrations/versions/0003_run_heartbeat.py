"""runs.heartbeat_at

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


# Alembic calls the module-level upgrade() and downgrade() of each revision.
def upgrade() -> None:
    with op.batch_alter_table("runs") as table:
        table.add_column(
            sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("runs") as table:
        table.drop_column("heartbeat_at")
