"""teams: whether a rollback to an earlier production version needs a gate

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


# Alembic calls the module-level upgrade() and downgrade() of each revision.
def upgrade() -> None:
    with op.batch_alter_table("teams") as table:
        table.add_column(
            sa.Column(
                "rollback_needs_gate",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("teams") as table:
        table.drop_column("rollback_needs_gate")
