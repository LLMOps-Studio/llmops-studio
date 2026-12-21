"""project_members: the role of a team member in one team project

Each member of a team gets its team role in every project of the team, so
what every user may do stays the same.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-16
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


# Alembic calls the module-level upgrade() and downgrade() of each revision.
def upgrade() -> None:
    op.create_table(
        "project_members",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "user_id"),
    )
    op.create_index("ix_project_members_project_id", "project_members", ["project_id"])
    op.create_index("ix_project_members_user_id", "project_members", ["user_id"])
    op.execute(
        "INSERT INTO project_members (project_id, user_id, role, added_at) "
        "SELECT projects.id, memberships.user_id, memberships.role, CURRENT_TIMESTAMP "
        "FROM projects JOIN memberships ON memberships.team_id = projects.team_id"
    )


def downgrade() -> None:
    op.drop_index("ix_project_members_user_id", "project_members")
    op.drop_index("ix_project_members_project_id", "project_members")
    op.drop_table("project_members")
