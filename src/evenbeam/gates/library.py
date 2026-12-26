"""Finds a suite by name: a file of the installation, or a gate that the
project published itself."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.db.tables import OwnSuiteRow, OwnSuiteVersionRow
from evenbeam.errors import NotFoundError

from .models import Suite
from .suites import SuiteStore


class SuiteLibrary:
    def __init__(self, files: SuiteStore) -> None:
        self.files = files

    async def load(self, session: AsyncSession, project_id: int, name: str) -> Suite:
        """The file, or the newest published version of an own gate."""
        if name in self.files.names():
            return self.files.load(name)
        content = await session.scalar(
            select(OwnSuiteVersionRow.content)
            .join(OwnSuiteRow, OwnSuiteRow.id == OwnSuiteVersionRow.suite_id)
            .where(
                OwnSuiteRow.project_id == project_id,
                OwnSuiteRow.name == name,
                OwnSuiteRow.archived_at.is_(None),
            )
            .order_by(OwnSuiteVersionRow.number.desc())
            .limit(1)
        )
        if content is None:
            raise NotFoundError(f"suite '{name}' does not exist")
        return Suite.model_validate(content)

    async def names(self, session: AsyncSession, project_id: int) -> list[str]:
        """The files first, then the published gates of the project."""
        own = await session.scalars(
            select(OwnSuiteRow.name)
            .join(OwnSuiteVersionRow, OwnSuiteVersionRow.suite_id == OwnSuiteRow.id)
            .where(
                OwnSuiteRow.project_id == project_id, OwnSuiteRow.archived_at.is_(None)
            )
            .distinct()
            .order_by(OwnSuiteRow.name)
        )
        return [*self.files.names(), *own]
