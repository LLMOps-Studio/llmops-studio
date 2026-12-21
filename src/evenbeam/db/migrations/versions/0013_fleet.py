"""fleet: why each gate started and what changed, the nightly checks of the
production versions, daily quotas and usage of each project

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-16
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


# Alembic calls the module-level upgrade() and downgrade() of each revision.
def upgrade() -> None:
    with op.batch_alter_table("runs") as table:
        table.add_column(
            sa.Column("launched_at", sa.DateTime(timezone=True), nullable=True)
        )
    with op.batch_alter_table("gate_runs") as table:
        table.add_column(
            sa.Column("trigger", sa.String(20), nullable=False, server_default="manual")
        )
        table.add_column(sa.Column("changes", sa.JSON(), nullable=True))
    op.create_table(
        "revalidation_nights",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "started_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_revalidation_nights_started_at", "revalidation_nights", ["started_at"]
    )
    op.create_table(
        "revalidations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "night_id",
            sa.Integer(),
            sa.ForeignKey("revalidation_nights.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "agent_version_id",
            sa.Integer(),
            sa.ForeignKey("agent_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("changes", sa.JSON(), nullable=True),
        sa.Column(
            "gate_run_id",
            sa.Integer(),
            sa.ForeignKey("gate_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_revalidations_night_id", "revalidations", ["night_id"])
    op.create_index("ix_revalidations_project_id", "revalidations", ["project_id"])
    op.create_table(
        "project_quotas",
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("requests_per_day", sa.Integer(), nullable=True),
        sa.Column("tokens_per_day", sa.Integer(), nullable=True),
        sa.Column(
            "updated_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "project_usage",
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("requests", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_table("project_usage")
    op.drop_table("project_quotas")
    op.drop_table("revalidations")
    op.drop_table("revalidation_nights")
    with op.batch_alter_table("gate_runs") as table:
        table.drop_column("changes")
        table.drop_column("trigger")
    with op.batch_alter_table("runs") as table:
        table.drop_column("launched_at")
