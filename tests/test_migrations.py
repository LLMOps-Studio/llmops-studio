from alembic.autogenerate import compare_metadata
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
