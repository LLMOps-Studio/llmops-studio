"""Applies the Alembic migrations, without an alembic.ini file.

studio-core calls ``Migrator.upgrade`` at start, so a new or old database
always has the latest schema. From a shell: ``python -m llmops_studio.db``.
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

    def revision(self, message: str) -> None:
        """Generate a new migration from the difference to the tables."""
        command.revision(self.config, message=message, autogenerate=True)
