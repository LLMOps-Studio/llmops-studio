"""project owners: personal and team projects; agents and runs in a project

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-15

Before this revision all content is in one shared "personal" project. This
revision gives each user a personal project and each team a team project,
and moves the content:

- an agent goes to the project of its team;
- a dataset, corpus or prompt that the agents of a team use goes to the
  project of that team (the first team, when more teams use it; a dataset in
  the gate settings of another team is copied to that team's project);
- other datasets, corpora, prompts and workflows go to the personal project
  of the user who created them (no creator: the first admin);
- a gate run goes to the project of its agent, a run of a saved workflow to
  the project of the workflow, other runs to the first admin.
"""

import json
import logging
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

LEGACY = "personal"


# Alembic calls the module-level upgrade() and downgrade() of each revision.
def upgrade() -> None:
    with op.batch_alter_table("projects") as table:
        table.add_column(
            sa.Column("description", sa.Text(), nullable=False, server_default="")
        )
        table.add_column(sa.Column("team_id", sa.Integer(), nullable=True))
        table.add_column(sa.Column("owner_user_id", sa.Integer(), nullable=True))
        table.add_column(
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
        )
        table.create_foreign_key(
            "fk_projects_team_id", "teams", ["team_id"], ["id"], ondelete="RESTRICT"
        )
        table.create_foreign_key(
            "fk_projects_owner_user_id",
            "users",
            ["owner_user_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        table.create_index("ix_projects_team_id", ["team_id"], unique=False)
        table.create_index("ix_projects_owner_user_id", ["owner_user_id"], unique=False)
    with op.batch_alter_table("projects") as table:
        table.alter_column("description", server_default=None)

    with op.batch_alter_table("runs") as table:
        table.add_column(sa.Column("project_id", sa.Integer(), nullable=True))

    ProjectMove(op.get_bind()).run()

    with op.batch_alter_table("projects") as table:
        table.create_check_constraint(
            "one_owner", "(team_id IS NULL) <> (owner_user_id IS NULL)"
        )
    with op.batch_alter_table("runs") as table:
        table.alter_column("project_id", existing_type=sa.Integer(), nullable=False)
        table.create_foreign_key(
            "fk_runs_project_id",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        table.create_index("ix_runs_project_id", ["project_id"], unique=False)
    with op.batch_alter_table("agents") as table:
        table.drop_index("ix_agents_team_id")
        table.drop_column("team_id")
        table.create_unique_constraint(
            "uq_agents_project_id_slug", ["project_id", "slug"]
        )


def downgrade() -> None:
    raise NotImplementedError(
        "0009 moves content into personal and team projects; it cannot be "
        "undone. Restore the database backup that you took before the upgrade."
    )


class ProjectMove:
    """The data part of the upgrade (see the module docstring)."""

    def __init__(self, connection: sa.Connection) -> None:
        self.db = connection
        self.now = datetime.now(UTC)
        self.slugs: set[str] = set(
            self.db.scalars(sa.text("SELECT slug FROM projects")).all()
        )
        self.personal: dict[int, int] = {}  # user id -> project id
        self.team_project: dict[int, int] = {}  # team id -> project id
        self.moved: dict[str, int] = {}

    def run(self) -> None:
        legacy = self.db.scalar(
            sa.text("SELECT id FROM projects WHERE slug = :slug"), {"slug": LEGACY}
        )
        if legacy is not None:
            # Free the slug: a user named like it gets "<name>-personal" anyway.
            self.db.execute(
                sa.text("UPDATE projects SET slug = '_legacy' WHERE id = :id"),
                {"id": legacy},
            )
            self.slugs.discard(LEGACY)
        self._create_projects()
        self._move_agents()
        if legacy is not None:
            self._move_assets(legacy)
            self._move_prompts(legacy)
            self._move_workflows(legacy)
        self._move_runs()
        if legacy is not None:
            self._drop_legacy(legacy)
        logger.info("0009 moved: %s", self.moved)

    # ------------------------------------------------------------ projects

    def _create_projects(self) -> None:
        users = self.db.execute(
            sa.text("SELECT id, username, display_name FROM users ORDER BY id")
        ).all()
        for user_id, username, display_name in users:
            self.personal[user_id] = self._insert(
                f"{username}-personal",
                f"{display_name or username} (personal)",
                owner_user_id=user_id,
            )
        teams = self.db.execute(
            sa.text("SELECT id, slug, name FROM teams ORDER BY id")
        ).all()
        for team_id, slug, name in teams:
            self.team_project[team_id] = self._insert(slug, name, team_id=team_id)

    def _insert(
        self,
        slug: str,
        name: str,
        team_id: int | None = None,
        owner_user_id: int | None = None,
    ) -> int:
        slug = self._free_slug(slug)
        self.db.execute(
            sa.text(
                "INSERT INTO projects (slug, name, description, team_id, "
                "owner_user_id, created_at) VALUES "
                "(:slug, :name, '', :team_id, :owner, :now)"
            ),
            {
                "slug": slug,
                "name": name[:200],
                "team_id": team_id,
                "owner": owner_user_id,
                "now": self.now,
            },
        )
        return self.db.scalar(
            sa.text("SELECT id FROM projects WHERE slug = :slug"), {"slug": slug}
        )

    def _free_slug(self, slug: str) -> str:
        slug = slug[:64]
        candidate, number = slug, 2
        while candidate in self.slugs:
            suffix = f"-{number}"
            candidate = slug[: 64 - len(suffix)] + suffix
            number += 1
        self.slugs.add(candidate)
        return candidate

    def _fallback(self) -> int:
        """The personal project of the first admin, else of the first user."""
        user = self.db.scalar(
            sa.text("SELECT id FROM users ORDER BY is_admin DESC, id LIMIT 1")
        )
        if user is None:
            raise RuntimeError(
                "0009: the database has content but no user to own it; "
                "create an admin user first"
            )
        return self.personal[user]

    def _personal_of(self, user_id: int | None) -> int:
        if user_id is not None and user_id in self.personal:
            return self.personal[user_id]
        return self._fallback()

    # -------------------------------------------------------------- agents

    def _move_agents(self) -> None:
        agents = self.db.execute(sa.text("SELECT id, team_id FROM agents")).all()
        for agent_id, team_id in agents:
            self._set("agents", agent_id, self.team_project[team_id])
        self.moved["agents"] = len(agents)

    def _users_of(self) -> dict[str, dict]:
        """What the agent versions and gate settings of each team use."""
        prompts: dict[int, set[int]] = {}  # prompt version id -> team ids
        corpora: dict[str, set[int]] = {}  # sha256 -> team ids
        datasets: dict[int, set[int]] = {}  # asset version id -> team ids
        rows = self.db.execute(
            sa.text(
                "SELECT a.team_id, v.spec FROM agent_versions v "
                "JOIN agents a ON a.id = v.agent_id"
            )
        ).all()
        for team_id, spec in rows:
            spec = self._json(spec)
            if spec.get("prompt_ref") is not None:
                prompts.setdefault(spec["prompt_ref"], set()).add(team_id)
            if spec.get("corpus_ref"):
                corpora.setdefault(spec["corpus_ref"], set()).add(team_id)
        settings = self.db.execute(
            sa.text("SELECT team_id, gate_settings FROM agents")
        ).all()
        for team_id, value in settings:
            version_id = self._json(value).get("dataset_version_id")
            if version_id is not None:
                datasets.setdefault(version_id, set()).add(team_id)
        return {"prompts": prompts, "corpora": corpora, "datasets": datasets}

    # -------------------------------------------------------------- assets

    def _move_assets(self, legacy: int) -> None:
        used = self._users_of()
        assets = self.db.execute(
            sa.text(
                "SELECT id, kind, created_by FROM assets WHERE project_id = :p "
                "ORDER BY id"
            ),
            {"p": legacy},
        ).all()
        for asset_id, kind, created_by in assets:
            versions = self.db.execute(
                sa.text("SELECT id, sha256 FROM asset_versions WHERE asset_id = :a"),
                {"a": asset_id},
            ).all()
            teams: set[int] = set()
            for version_id, sha in versions:
                if kind == "dataset":
                    teams |= used["datasets"].get(version_id, set())
                else:
                    teams |= used["corpora"].get(sha, set())
            if not teams:
                self._set("assets", asset_id, self._personal_of(created_by))
                continue
            first, *others = sorted(teams)
            self._set("assets", asset_id, self.team_project[first])
            for team_id in others:
                if kind == "dataset":
                    self._copy_dataset(asset_id, team_id)
        self.moved["assets"] = len(assets)

    def _copy_dataset(self, asset_id: int, team_id: int) -> None:
        """A dataset that the gates of more teams use: each team gets a copy,
        with the same files, and its gate settings point to the copy."""
        project = self.team_project[team_id]
        self.db.execute(
            sa.text(
                "INSERT INTO assets (project_id, kind, name, description, "
                "created_by, created_at) SELECT :p, kind, name, description, "
                "created_by, created_at FROM assets WHERE id = :a"
            ),
            {"p": project, "a": asset_id},
        )
        copy = self.db.scalar(
            sa.text(
                "SELECT id FROM assets WHERE project_id = :p AND name = "
                "(SELECT name FROM assets WHERE id = :a) AND kind = 'dataset'"
            ),
            {"p": project, "a": asset_id},
        )
        versions = self.db.execute(
            sa.text("SELECT id, number FROM asset_versions WHERE asset_id = :a"),
            {"a": asset_id},
        ).all()
        mapping: dict[int, int] = {}
        for version_id, number in versions:
            self.db.execute(
                sa.text(
                    "INSERT INTO asset_versions (asset_id, number, sha256, "
                    "media_type, size_bytes, rows, fields, note, created_by, "
                    "created_at) SELECT :c, number, sha256, media_type, "
                    "size_bytes, rows, fields, note, created_by, created_at "
                    "FROM asset_versions WHERE id = :v"
                ),
                {"c": copy, "v": version_id},
            )
            mapping[version_id] = self.db.scalar(
                sa.text(
                    "SELECT id FROM asset_versions WHERE asset_id = :c AND number = :n"
                ),
                {"c": copy, "n": number},
            )
        agents = self.db.execute(
            sa.text("SELECT id, gate_settings FROM agents WHERE team_id = :t"),
            {"t": team_id},
        ).all()
        for agent_id, value in agents:
            settings = self._json(value)
            if settings.get("dataset_version_id") in mapping:
                settings["dataset_version_id"] = mapping[settings["dataset_version_id"]]
                self.db.execute(
                    sa.table(
                        "agents", sa.column("id"), sa.column("gate_settings", sa.JSON)
                    )
                    .update()
                    .where(sa.column("id") == agent_id)
                    .values(gate_settings=settings)
                )
        self.moved["dataset_copies"] = self.moved.get("dataset_copies", 0) + 1

    # ------------------------------------------------------ prompts, flows

    def _move_prompts(self, legacy: int) -> None:
        used = self._users_of()["prompts"]
        prompts = (
            self.db.execute(
                sa.text("SELECT id FROM prompts WHERE project_id = :p"), {"p": legacy}
            )
            .scalars()
            .all()
        )
        for prompt_id in prompts:
            versions = self.db.execute(
                sa.text(
                    "SELECT id, created_by FROM prompt_versions WHERE prompt_id = :p "
                    "ORDER BY number"
                ),
                {"p": prompt_id},
            ).all()
            teams = set().union(*(used.get(v, set()) for v, _ in versions))
            if teams:
                project = self.team_project[min(teams)]
            else:
                project = self._personal_of(versions[0][1] if versions else None)
            self._set("prompts", prompt_id, project)
        self.moved["prompts"] = len(prompts)

    def _move_workflows(self, legacy: int) -> None:
        workflows = self.db.execute(
            sa.text("SELECT id, created_by FROM workflows WHERE project_id = :p"),
            {"p": legacy},
        ).all()
        for workflow_id, created_by in workflows:
            self._set("workflows", workflow_id, self._personal_of(created_by))
        self.moved["workflows"] = len(workflows)

    # ---------------------------------------------------------------- runs

    def _move_runs(self) -> None:
        self.db.execute(
            sa.text(
                "UPDATE runs SET project_id = (SELECT a.project_id FROM gate_runs g "
                "JOIN agent_versions v ON v.id = g.agent_version_id "
                "JOIN agents a ON a.id = v.agent_id WHERE g.run_id = runs.id) "
                "WHERE project_id IS NULL"
            )
        )
        self.db.execute(
            sa.text(
                "UPDATE runs SET project_id = (SELECT w.project_id FROM "
                "workflow_versions wv JOIN workflows w ON w.id = wv.workflow_id "
                "WHERE wv.id = runs.workflow_version_id) "
                "WHERE project_id IS NULL AND workflow_version_id IS NOT NULL"
            )
        )
        rest = self.db.scalar(
            sa.text("SELECT COUNT(*) FROM runs WHERE project_id IS NULL")
        )
        if rest:
            self.db.execute(
                sa.text("UPDATE runs SET project_id = :p WHERE project_id IS NULL"),
                {"p": self._fallback()},
            )
        self.moved["runs"] = self.db.scalar(sa.text("SELECT COUNT(*) FROM runs"))

    def _drop_legacy(self, legacy: int) -> None:
        for table in ("agents", "assets", "prompts", "workflows", "runs"):
            left = self.db.scalar(
                sa.text(f"SELECT COUNT(*) FROM {table} WHERE project_id = :p"),
                {"p": legacy},
            )
            if left:
                raise RuntimeError(f"0009: {left} {table} are still in the old project")
        self.db.execute(sa.text("DELETE FROM projects WHERE id = :p"), {"p": legacy})

    # ------------------------------------------------------------- helpers

    def _set(self, table: str, row_id: int, project_id: int) -> None:
        self.db.execute(
            sa.text(f"UPDATE {table} SET project_id = :p WHERE id = :id"),
            {"p": project_id, "id": row_id},
        )

    @staticmethod
    def _json(value) -> dict:
        if value is None:
            return {}
        if isinstance(value, str):
            return json.loads(value) or {}
        return dict(value)
