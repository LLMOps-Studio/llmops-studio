from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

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
