"""Projects. Stage 1 has one, "personal"; the UI to manage more comes later."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.db.tables import ProjectRow
from llmops_studio.errors import StudioError


class ProjectDirectory:
    @staticmethod
    async def personal(session: AsyncSession) -> ProjectRow:
        """The project of everything a user creates in Stage 1."""
        project = await session.scalar(
            select(ProjectRow).where(ProjectRow.slug == ProjectRow.PERSONAL)
        )
        if project is None:
            # Migration 0005 creates it; a missing row is a broken install.
            raise StudioError("the personal project is missing; run the migrations")
        return project
