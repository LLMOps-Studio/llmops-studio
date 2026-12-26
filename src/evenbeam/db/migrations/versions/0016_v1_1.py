"""v1.1: settings in the app, own gates, check services, messages, kept
answers, notes that need an answer and the archive

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


ARCHIVE = ("teams", "agents", "assets", "prompts", "workflows", "trace_imports")


# Alembic calls the module-level upgrade() and downgrade() of each revision.
def upgrade() -> None:
    op.create_table(
        "password_links",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_password_links_user_id", "password_links", ["user_id"])
    op.create_table(
        "app_settings",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column(
            "updated_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "run_answers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "run_id",
            sa.String(32),
            sa.ForeignKey("runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_id", sa.String(100), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=False),
        sa.Column("rerun", sa.Integer(), nullable=False),
        sa.Column("row", sa.JSON(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "node_id", "item_id", "rerun"),
    )
    with op.batch_alter_table("runs") as table:
        table.add_column(sa.Column("continue_from", sa.String(32), nullable=True))
        table.add_column(sa.Column("file_print", sa.String(64), nullable=True))
    with op.batch_alter_table("node_runs") as table:
        table.add_column(sa.Column("total", sa.Integer(), nullable=True))
    op.create_table(
        "outbound_hosts",
        sa.Column("host", sa.String(300), primary_key=True),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("purpose", sa.String(100), nullable=False),
        sa.Column(
            "asked_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "decided_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_table(
        "check_services",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("host", sa.String(300), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("secret", sa.Text(), nullable=False),
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("project_id", "name"),
    )
    op.create_table(
        "own_suites",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("base", sa.String(200), nullable=False),
        sa.Column("draft", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "changed_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("project_id", "name"),
    )
    op.create_table(
        "own_suite_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "suite_id",
            sa.Integer(),
            sa.ForeignKey("own_suites.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column(
            "published_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("suite_id", "number"),
    )
    op.create_table(
        "message_channels",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "team_id",
            sa.Integer(),
            sa.ForeignKey("teams.id", ondelete="CASCADE"),
            nullable=True,
            unique=True,
        ),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
            unique=True,
        ),
        sa.Column("way", sa.String(20), nullable=False),
        sa.Column("host", sa.String(300), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("on_action", sa.Boolean(), nullable=False),
        sa.Column("morning", sa.Boolean(), nullable=False),
        sa.Column("also_team", sa.Boolean(), nullable=False),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column(
            "updated_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("(team_id IS NULL) <> (project_id IS NULL)", "one_place"),
    )
    with op.batch_alter_table("notes") as table:
        table.add_column(
            sa.Column(
                "needs_answer", sa.Boolean(), nullable=False, server_default=sa.false()
            )
        )
        table.add_column(sa.Column("solved_by", sa.Integer(), nullable=True))
        table.add_column(
            sa.Column("solved_at", sa.DateTime(timezone=True), nullable=True)
        )
        table.add_column(
            sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True)
        )
        table.add_column(
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
        )
        table.create_foreign_key(
            "fk_notes_solved_by", "users", ["solved_by"], ["id"], ondelete="SET NULL"
        )
    # The encrypted name is longer than the name.
    with op.batch_alter_table("users") as table:
        table.alter_column("display_name", type_=sa.Text(), existing_nullable=False)
    # The name of a personal project showed the name of the person.
    op.execute(
        "UPDATE projects SET name = (SELECT users.username || ' (personal)'"
        " FROM users WHERE users.id = projects.owner_user_id)"
        " WHERE owner_user_id IS NOT NULL AND name = (SELECT users.display_name"
        " || ' (personal)' FROM users WHERE users.id = projects.owner_user_id)"
    )
    for name in ARCHIVE:
        with op.batch_alter_table(name) as table:
            table.add_column(
                sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
            )


def downgrade() -> None:
    """The encrypted texts stay encrypted: an earlier release cannot read them."""
    with op.batch_alter_table("users") as table:
        table.alter_column(
            "display_name", type_=sa.String(200), existing_nullable=False
        )
    for name in ARCHIVE:
        with op.batch_alter_table(name) as table:
            table.drop_column("archived_at")
    with op.batch_alter_table("notes") as table:
        table.drop_constraint("fk_notes_solved_by", type_="foreignkey")
        for column in (
            "deleted_at",
            "edited_at",
            "solved_at",
            "solved_by",
            "needs_answer",
        ):
            table.drop_column(column)
    for name in (
        "message_channels",
        "own_suite_versions",
        "own_suites",
        "check_services",
        "outbound_hosts",
    ):
        op.drop_table(name)
    with op.batch_alter_table("node_runs") as table:
        table.drop_column("total")
    with op.batch_alter_table("runs") as table:
        table.drop_column("file_print")
        table.drop_column("continue_from")
    op.drop_table("run_answers")
    op.drop_table("app_settings")
    op.drop_table("password_links")
