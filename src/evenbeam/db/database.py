"""Connection to the studio-core database."""

from typing import Any, ClassVar

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from .sealed import Box, Seal


class Database:
    # SQLite (tests, local dev) has one writer at a time. A writer waits
    # this long for the lock before "database is locked"; the default 5 s
    # is too short when runs write in the background on a busy machine.
    SQLITE_BUSY_S: ClassVar[float] = 30.0

    def __init__(self, url: str, box: Box | None = None) -> None:
        """``box`` encrypts the sealed columns; without it they are plain."""
        self.url = url
        sqlite = url.startswith("sqlite")
        self.engine: AsyncEngine = create_async_engine(
            url, connect_args={"timeout": self.SQLITE_BUSY_S} if sqlite else {}
        )
        Seal.attach(self.engine.sync_engine.dialect, box)
        if sqlite:
            event.listen(self.engine.sync_engine, "connect", self._sqlite_wal)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @staticmethod
    def _sqlite_wal(connection: Any, _: Any) -> None:
        """Readers do not block the writer, and the writer not the readers."""
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    def session(self) -> AsyncSession:
        return self.sessions()

    async def close(self) -> None:
        await self.engine.dispose()
