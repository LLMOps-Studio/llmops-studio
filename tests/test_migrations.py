from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Integer,
    MetaData,
    create_engine,
    inspect,
    text,
)

from llmops_studio.db import Base, Migrator


class TestMigrations:
    def test_migrations_match_the_tables(self, tmp_path):
        """A table change without a migration fails here."""
        path = tmp_path / "studio.db"
        Migrator(f"sqlite+aiosqlite:///{path}").upgrade()

        engine = create_engine(f"sqlite:///{path}")
        with engine.connect() as connection:
            diff = compare_metadata(
                MigrationContext.configure(connection), Base.metadata
            )
            tables = set(inspect(connection).get_table_names())
        engine.dispose()

        assert diff == []
        assert {"runs", "node_runs", "alembic_version"} <= tables

    def test_upgrade_twice_is_safe(self, tmp_path):
        migrator = Migrator(f"sqlite+aiosqlite:///{tmp_path / 'studio.db'}")
        migrator.upgrade()
        migrator.upgrade()

    def test_alembic_ini_uses_the_same_migrations(self, tmp_path, monkeypatch):
        """``alembic upgrade head`` in a checkout gives the same schema."""
        root = Path(__file__).resolve().parents[1]
        url = f"sqlite+aiosqlite:///{tmp_path / 'studio.db'}"
        monkeypatch.setenv("STUDIO_DATABASE_URL", url)
        config = Config(str(root / "alembic.ini"))

        assert Path(config.get_main_option("script_location")) == (
            Migrator.SCRIPT_LOCATION
        )
        command.upgrade(config, "head")

        engine = create_engine(f"sqlite:///{tmp_path / 'studio.db'}")
        with engine.connect() as connection:
            diff = compare_metadata(
                MigrationContext.configure(connection), Base.metadata
            )
        engine.dispose()
        assert diff == []


class TestProjectOwners:
    """0009 moves the content of the shared project into personal and team
    projects."""

    def test_content_goes_to_the_right_project(self, tmp_path, monkeypatch):
        root = Path(__file__).resolve().parents[1]
        path = tmp_path / "studio.db"
        monkeypatch.setenv("STUDIO_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
        config = Config(str(root / "alembic.ini"))
        command.upgrade(config, "0008")
        engine = create_engine(f"sqlite:///{path}")
        with engine.begin() as db:
            self._fill(db)
        engine.dispose()

        command.upgrade(config, "head")

        engine = create_engine(f"sqlite:///{path}")
        with engine.connect() as db:
            projects = {
                slug: (team, owner)
                for slug, team, owner in db.execute(
                    text("SELECT slug, team_id, owner_user_id FROM projects")
                )
            }
            where = self._where(db)
        engine.dispose()

        assert projects == {
            "admin-personal": (None, 1),
            "elif-personal": (None, 2),
            "support": (1, None),
            "docs": (2, None),
        }
        assert where["agents"] == {"bot": "support", "rag": "docs"}
        # Used by the gates of both teams: support keeps it, docs gets a copy.
        assert where["assets"] == {
            "golden": ["docs", "support"],
            "notes": "elif-personal",
        }
        assert where["prompts"] == {"used": "support", "mine": "elif-personal"}
        assert where["workflows"] == {"flow": "elif-personal"}
        assert where["runs"] == {
            "gate-run": "support",
            "flow-run": "elif-personal",
            "loose-run": "admin-personal",
        }
        assert where["docs_dataset_is_copy"]

    ROWS: ClassVar[list[tuple[str, dict]]] = [
        ("users", {"id": 1, "username": "admin", "is_admin": True}),
        ("users", {"id": 2, "username": "elif", "display_name": "Elif"}),
        ("teams", {"id": 1, "slug": "support", "name": "Support"}),
        ("teams", {"id": 2, "slug": "docs", "name": "Docs"}),
        ("assets", {"id": 1, "kind": "dataset", "name": "golden", "created_by": 1}),
        ("assets", {"id": 2, "kind": "dataset", "name": "notes", "created_by": 2}),
        ("asset_versions", {"id": 1, "asset_id": 1, "number": 1, "sha256": "aa"}),
        ("asset_versions", {"id": 2, "asset_id": 2, "number": 1, "sha256": "bb"}),
        ("prompts", {"id": 1, "name": "used"}),
        ("prompts", {"id": 2, "name": "mine"}),
        ("prompt_versions", {"id": 1, "prompt_id": 1, "number": 1, "created_by": 1}),
        ("prompt_versions", {"id": 2, "prompt_id": 2, "number": 1, "created_by": 2}),
        (
            "agents",
            {
                "id": 1,
                "team_id": 1,
                "slug": "bot",
                "type": "chat",
                "gate_settings": {"dataset_version_id": 1},
            },
        ),
        (
            "agents",
            {
                "id": 2,
                "team_id": 2,
                "slug": "rag",
                "type": "rag",
                "gate_settings": {"dataset_version_id": 1},
            },
        ),
        (
            "agent_versions",
            {"id": 1, "agent_id": 1, "number": 1, "spec": {"prompt_ref": 1}},
        ),
        ("workflows", {"id": 1, "name": "flow", "created_by": 2}),
        ("workflow_versions", {"id": 1, "workflow_id": 1, "number": 1}),
        ("runs", {"id": "gate-run"}),
        ("runs", {"id": "flow-run", "workflow_version_id": 1}),
        ("runs", {"id": "loose-run"}),
        ("gate_runs", {"id": 1, "agent_version_id": 1, "run_id": "gate-run"}),
    ]

    @classmethod
    def _fill(cls, db) -> None:
        """Insert the rows; required columns that a row leaves out get a
        plain value of their type. Content starts in the shared project."""
        meta = MetaData()
        meta.reflect(db)
        legacy = db.scalar(text("SELECT id FROM projects WHERE slug = 'personal'"))
        for name, values in cls.ROWS:
            table = meta.tables[name]
            row = dict(values)
            if "project_id" in table.c:
                row.setdefault("project_id", legacy)
            for column in table.c:
                if column.name in row or column.nullable or column.primary_key:
                    continue
                row[column.name] = cls._plain(column.type)
            db.execute(table.insert().values(**row))

    @staticmethod
    def _plain(kind):
        if isinstance(kind, DateTime):
            return datetime(2026, 12, 1, tzinfo=UTC)
        if isinstance(kind, JSON):
            return {}
        if isinstance(kind, Boolean):
            return False
        if isinstance(kind, (Integer, Float)):
            return 0
        return ""

    @staticmethod
    def _where(db) -> dict:
        def names(sql: str) -> dict:
            found: dict = {}
            for name, slug in db.execute(text(sql)):
                found.setdefault(name, []).append(slug)
            return {k: v[0] if len(v) == 1 else sorted(v) for k, v in found.items()}

        join = " JOIN projects p ON p.id = t.project_id"
        copy_id = db.scalar(
            text("SELECT a.gate_settings FROM agents a WHERE a.slug = 'rag'")
        )
        docs_version = db.scalar(
            text(
                "SELECT v.id FROM asset_versions v JOIN assets t ON t.id = v.asset_id"
                + join
                + " WHERE p.slug = 'docs'"
            )
        )
        return {
            "agents": names("SELECT t.slug, p.slug FROM agents t" + join),
            "assets": names("SELECT t.name, p.slug FROM assets t" + join),
            "prompts": names("SELECT t.name, p.slug FROM prompts t" + join),
            "workflows": names("SELECT t.name, p.slug FROM workflows t" + join),
            "runs": names("SELECT t.id, p.slug FROM runs t" + join),
            "docs_dataset_is_copy": f'"dataset_version_id": {docs_version}' in copy_id,
        }
