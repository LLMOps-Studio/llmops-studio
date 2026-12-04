"""Alembic environment: runs the migrations on the async engine."""

import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from llmops_studio.db.tables import Base


class MigrationEnvironment:
    def __init__(self) -> None:
        self.url = context.config.get_main_option("sqlalchemy.url")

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
