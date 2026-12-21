"""The personal project of a user: made at the first sign-in."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .tables import ProjectRow, UserRow


class PersonalProject:
    @classmethod
    async def ensure(cls, session: AsyncSession, user: UserRow) -> ProjectRow:
        """The user's first personal project; a new one when there is none.
        The caller commits."""
        project = await cls.first(session, user.id)
        if project is not None:
            return project
        project = ProjectRow(
            slug=await cls.free_slug(session, f"{user.username}-personal"),
            name=f"{user.display_name or user.username} (personal)",
            description="",
            owner_user_id=user.id,
            created_at=datetime.now(UTC),
        )
        session.add(project)
        await session.flush()
        return project

    @staticmethod
    async def first(session: AsyncSession, user_id: int) -> ProjectRow | None:
        return await session.scalar(
            select(ProjectRow)
            .where(ProjectRow.owner_user_id == user_id)
            .order_by(ProjectRow.id)
            .limit(1)
        )

    @staticmethod
    async def free_slug(session: AsyncSession, slug: str) -> str:
        """``slug``, or ``slug-2``, ``slug-3``... when it is taken."""
        slug = slug[:64]
        candidate, number = slug, 2
        while await session.scalar(
            select(ProjectRow.id).where(ProjectRow.slug == candidate)
        ):
            suffix = f"-{number}"
            candidate = slug[: 64 - len(suffix)] + suffix
            number += 1
        return candidate
