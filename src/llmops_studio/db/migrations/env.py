"""Alembic environment: runs the migrations on the async engine.

The URL comes from the Alembic config (``Migrator`` sets it) or, for the
``alembic`` command with alembic.ini, from STUDIO_DATABASE_URL.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from llmops_studio.config.settings import StudioConfig
from llmops_studio.db.tables import Base


class MigrationEnvironment:
    def __init__(self) -> None:
        config = context.config
        if config.config_file_name is not None:
            fileConfig(config.config_file_name, disable_existing_loggers=False)
        self.url = (
            config.get_main_option("sqlalchemy.url")
            or StudioConfig.from_env().database_url
        )

    def run(self) -> None:
        if context.is_offline_mode():
            context.configure(
                url=self.url,
                target_metadata=Base.metadata,
                literal_binds=True,
                render_as_batch=True,
            )
            with context.begin_transaction():
                context.run_migrations()
        else:
            asyncio.run(self._run_online())

    async def _run_online(self) -> None:
        engine = create_async_engine(self.url)
        async with engine.connect() as connection:
            await connection.run_sync(self._migrate)
        await engine.dispose()

    @staticmethod
    def _migrate(connection: Connection) -> None:
        # Batch mode lets ALTER TABLE migrations also run on SQLite.
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()


MigrationEnvironment().run()
