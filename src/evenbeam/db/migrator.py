"""Applies the Alembic migrations from the installed package.

studio-core calls ``Migrator.upgrade`` at start, so a new or old database
always has the latest schema. An installed package has no alembic.ini, so
the config is built here; it points to the same migrations folder. In a
checkout, use the ``alembic`` command with alembic.ini.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config


class Migrator:
    SCRIPT_LOCATION = Path(__file__).parent / "migrations"

    def __init__(self, database_url: str) -> None:
        self.config = Config()
        self.config.set_main_option("script_location", str(self.SCRIPT_LOCATION))
        self.config.set_main_option("sqlalchemy.url", database_url)

    def upgrade(self, revision: str = "head") -> None:
        """Blocking. The migration environment runs its own event loop, so an
        async caller runs this in a thread (``asyncio.to_thread``)."""
        command.upgrade(self.config, revision)
