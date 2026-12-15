"""Projects: list, create, rename and archive. There is no delete: every
version of every asset stays."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.audit import AuditLog
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import (
    AgentRow,
    AssetRow,
    ProjectRow,
    PromptRow,
    TeamRow,
    UserRow,
    WorkflowRow,
)
from llmops_studio.errors import ConflictError, ForbiddenError, NotFoundError

from .models import (
    ProjectCounts,
    ProjectCreate,
    ProjectKind,
    ProjectRecord,
    ProjectUpdate,
)
from .scope import ProjectScope


class ProjectService:
    # Creating, renaming and archiving a team project.
    WRITE = "project.write"

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._policy = policy
        self._scope = ProjectScope(policy)

    async def all(
        self, principal: Principal, archived: bool = False
    ) -> list[ProjectRecord]:
        async with self._database.session() as session:
            if principal.user_id is not None:
                await self._scope.personal(session, principal)
            query = (
                select(ProjectRow)
                .where(ProjectRow.id.in_(ProjectScope.visible_query(principal)))
                .order_by(ProjectRow.slug)
            )
            if not archived:
                query = query.where(ProjectRow.archived_at.is_(None))
            rows = await session.scalars(query)
            return [await self._record(session, row) for row in rows]

    async def get(self, principal: Principal, slug: str) -> ProjectRecord:
        async with self._database.session() as session:
            project = await self._scope.find(session, principal, slug)
            return await self._record(session, project)

    async def create(self, principal: Principal, body: ProjectCreate) -> ProjectRecord:
        async with self._database.session() as session, session.begin():
            team_id = None
            if body.team is not None:
                team = await session.scalar(
                    select(TeamRow).where(TeamRow.slug == body.team)
                )
                if team is None or body.team not in principal.roles:
                    raise NotFoundError(f"team '{body.team}' does not exist")
                if not self._policy.allows(principal, self.WRITE, body.team):
                    raise ForbiddenError(
                        f"'{principal.username}' may not {self.WRITE}"
                        f" in team '{body.team}'"
                    )
                team_id = team.id
            project = ProjectRow(
                slug=body.slug,
                name=body.name,
                description=body.description,
                team_id=team_id,
                owner_user_id=None if team_id else principal.user_id,
                created_at=datetime.now(UTC),
            )
            session.add(project)
            try:
                await session.flush()
            except IntegrityError:
                raise ConflictError(f"project '{body.slug}' exists") from None
            AuditLog.add(
                session,
                principal.user_id,
                "project.create",
                f"project:{body.slug}",
                detail={"team": body.team},
            )
            return await self._record(session, project)

    async def update(
        self, principal: Principal, slug: str, body: ProjectUpdate
    ) -> ProjectRecord:
        async with self._database.session() as session, session.begin():
            project = await self._scope.find(session, principal, slug)
            await self._scope.check(session, principal, project, self.WRITE)
            changed = body.model_dump(exclude_none=True)
            if body.archived is not None:
                personal = await self._scope.personal(session, principal)
                if body.archived and project.id == personal.id:
                    raise ConflictError(
                        "your first personal project cannot be archived"
                    )
                project.archived_at = datetime.now(UTC) if body.archived else None
            if body.name is not None:
                project.name = body.name
            if body.description is not None:
                project.description = body.description
            AuditLog.add(
                session,
                principal.user_id,
                "project.update",
                f"project:{slug}",
                detail=changed,
            )
            await session.flush()
            return await self._record(session, project)

    @staticmethod
    async def _record(session: AsyncSession, project: ProjectRow) -> ProjectRecord:
        team = await ProjectScope.team_of(session, project)
        owner = (
            await session.get(UserRow, project.owner_user_id)
            if project.owner_user_id
            else None
        )
        return ProjectRecord(
            slug=project.slug,
            name=project.name,
            description=project.description,
            kind=ProjectKind.TEAM if team else ProjectKind.PERSONAL,
            team=team,
            owner=owner.username if owner else None,
            archived=project.archived_at is not None,
            created_at=project.created_at,
            counts=ProjectCounts(
                agents=await ProjectService._count(session, project, AgentRow),
                datasets=await ProjectService._count(
                    session, project, AssetRow, AssetRow.kind == "dataset"
                ),
                corpora=await ProjectService._count(
                    session, project, AssetRow, AssetRow.kind == "corpus"
                ),
                prompts=await ProjectService._count(session, project, PromptRow),
                workflows=await ProjectService._count(session, project, WorkflowRow),
            ),
        )

    @staticmethod
    async def _count(session: AsyncSession, project: ProjectRow, table, *where) -> int:
        return await session.scalar(
            select(func.count())
            .select_from(table)
            .where(table.project_id == project.id, *where)
        )
