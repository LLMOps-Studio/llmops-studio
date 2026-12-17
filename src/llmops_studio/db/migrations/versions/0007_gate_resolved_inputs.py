"""gate_runs.resolved: the inputs of a gate as the gateway resolved them

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


# Alembic calls the module-level upgrade() and downgrade() of each revision.
def upgrade() -> None:
    with op.batch_alter_table("gate_runs") as table:
        table.add_column(sa.Column("resolved", sa.JSON(), nullable=True))
        table.add_column(sa.Column("resolved_hash", sa.String(64), nullable=True))
        table.create_index("ix_gate_runs_resolved_hash", ["resolved_hash"])


def downgrade() -> None:
    with op.batch_alter_table("gate_runs") as table:
        table.drop_index("ix_gate_runs_resolved_hash")
        table.drop_column("resolved_hash")
        table.drop_column("resolved")
