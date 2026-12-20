"""team work: project API keys, providers of some projects only, the
project of each audit entry, official golden set versions, notes

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-16
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


# Alembic calls the module-level upgrade() and downgrade() of each revision.
def upgrade() -> None:
    with op.batch_alter_table("api_keys") as table:
        table.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
        table.add_column(sa.Column("role", sa.String(20), nullable=True))
        table.create_foreign_key(
            "fk_api_keys_project_id_projects",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
        table.create_index("ix_api_keys_project_id", ["project_id"])
    with op.batch_alter_table("audit_log") as table:
        table.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
        table.create_foreign_key(
            "fk_audit_log_project_id_projects",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="SET NULL",
        )
        table.create_index("ix_audit_log_project_id", ["project_id"])
    with op.batch_alter_table("assets") as table:
        table.add_column(sa.Column("official_version_id", sa.Integer(), nullable=True))
        table.create_foreign_key(
            "fk_assets_official_version_id_asset_versions",
            "asset_versions",
            ["official_version_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_table(
        "notes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_kind", sa.String(20), nullable=False),
        sa.Column("target", sa.String(200), nullable=False),
        sa.Column(
            "author_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_notes_project_id", "notes", ["project_id"])
    op.create_index("ix_notes_target", "notes", ["target"])
    op.create_table(
        "provider_limits",
        sa.Column("provider", sa.String(64), primary_key=True),
        sa.Column(
            "updated_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "provider_projects",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint("provider", "project_id"),
    )
    op.create_index("ix_provider_projects_provider", "provider_projects", ["provider"])
    op.create_index(
        "ix_provider_projects_project_id", "provider_projects", ["project_id"]
    )


def downgrade() -> None:
    op.drop_table("notes")
    with op.batch_alter_table("assets") as table:
        table.drop_constraint(
            "fk_assets_official_version_id_asset_versions", type_="foreignkey"
        )
        table.drop_column("official_version_id")
    op.drop_table("provider_projects")
    op.drop_table("provider_limits")
    with op.batch_alter_table("audit_log") as table:
        table.drop_index("ix_audit_log_project_id")
        table.drop_constraint("fk_audit_log_project_id_projects", type_="foreignkey")
        table.drop_column("project_id")
    with op.batch_alter_table("api_keys") as table:
        table.drop_index("ix_api_keys_project_id")
        table.drop_constraint("fk_api_keys_project_id_projects", type_="foreignkey")
        table.drop_column("role")
        table.drop_column("project_id")
