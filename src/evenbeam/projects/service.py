"""Projects: list, create, rename, archive and the members of a team
project. There is no delete: every version of every asset stays."""

from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditEntry, AuditLog
from evenbeam.auth import AccessPolicy, Principal, ProjectRole, Role
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AssetRow,
    MembershipRow,
    ProjectMemberRow,
    ProjectRow,
    PromptRow,
    TeamRow,
    UserRow,
    WorkflowRow,
)
from evenbeam.errors import ConflictError, ForbiddenError, NotFoundError

from .models import (
    ProjectCounts,
    ProjectCreate,
    ProjectKind,
    ProjectMember,
    ProjectRecord,
    ProjectUpdate,
)
from .scope import ProjectScope


class ProjectService:
    # Creating, renaming and archiving a team project.
    WRITE = "project.write"
    # Adding, changing and removing the members of a team project.
    MEMBERS = "project.members"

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
            return [await self._record(session, row, principal) for row in rows]

    async def get(self, principal: Principal, slug: str) -> ProjectRecord:
        async with self._database.session() as session:
            project = await self._scope.find(session, principal, slug)
            return await self._record(session, project, principal)

    async def create(self, principal: Principal, body: ProjectCreate) -> ProjectRecord:
        async with self._database.session() as session, session.begin():
            team_id = None
            if body.team is not None:
                roles = principal.roles
                team = await session.scalar(
                    select(TeamRow).where(TeamRow.slug == body.team)
                )
                if team is not None and principal.is_admin and body.team not in roles:
                    raise ForbiddenError(ProjectScope.join_first(body.team))
                if team is None or body.team not in roles:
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
            if team_id is not None and principal.user_id is not None:
                # The creator leads the new team project.
                session.add(
                    ProjectMemberRow(
                        project_id=project.id,
                        user_id=principal.user_id,
                        role=ProjectRole.LEAD.value,
                        added_at=datetime.now(UTC),
                    )
                )
                principal.project_roles[project.slug] = ProjectRole.LEAD
            AuditLog.add(
                session,
                principal.user_id,
                "project.create",
                f"project:{body.slug}",
                detail={"team": body.team},
                project_id=project.id,
            )
            return await self._record(session, project, principal)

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
                project_id=project.id,
            )
            await session.flush()
            return await self._record(session, project, principal)

    # ----------------------------------------------------------- activity

    async def activity(
        self,
        principal: Principal,
        slug: str,
        user: str | None = None,
        kind: str | None = None,
        before: int | None = None,
        limit: int = 50,
    ) -> list[AuditEntry]:
        """Who did what in the project, and when: its audit entries, newest
        first. Every member of the project reads it."""
        async with self._database.session() as session:
            project = await self._scope.find(session, principal, slug)
            await self._scope.check(session, principal, project, "agent.read")
        return await AuditLog(self._database).list(
            limit=limit, project_id=project.id, actor=user, kind=kind, before=before
        )

    # ------------------------------------------------------------ members

    async def members(self, principal: Principal, slug: str) -> list[ProjectMember]:
        """The team leads and the members of a team project."""
        async with self._database.session() as session:
            project = await self._scope.find(session, principal, slug)
            await self._scope.check(session, principal, project, "team.read")
            return await self._members(session, self._team_project(project))

    async def set_member(
        self, principal: Principal, slug: str, username: str, role: ProjectRole
    ) -> list[ProjectMember]:
        """Give a team member a role in the project. The user must be in the
        project's team first."""
        async with self._database.session() as session, session.begin():
            project = await self._scope.require(
                session, principal, slug, self.MEMBERS, write=False
            )
            user = await self._team_member(
                session, self._team_project(project), username
            )
            row = await session.scalar(
                select(ProjectMemberRow).where(
                    ProjectMemberRow.project_id == project.id,
                    ProjectMemberRow.user_id == user.id,
                )
            )
            if row is None:
                session.add(
                    ProjectMemberRow(
                        project_id=project.id,
                        user_id=user.id,
                        role=role.value,
                        added_at=datetime.now(UTC),
                    )
                )
            else:
                row.role = role.value
            AuditLog.add(
                session,
                principal.user_id,
                "project.member_set",
                f"project:{slug}",
                detail={"user": username, "role": role.value},
                project_id=project.id,
            )
            await session.flush()
            return await self._members(session, project)

    async def remove_member(
        self, principal: Principal, slug: str, username: str
    ) -> None:
        """Remove the user's role in the project; the user stays in the team.
        The audit entries of the user stay."""
        async with self._database.session() as session, session.begin():
            project = await self._scope.require(
                session, principal, slug, self.MEMBERS, write=False
            )
            self._team_project(project)
            user = await session.scalar(
                select(UserRow).where(UserRow.username == username)
            )
            removed = None
            if user is not None:
                removed = await session.scalar(
                    delete(ProjectMemberRow)
                    .where(
                        ProjectMemberRow.project_id == project.id,
                        ProjectMemberRow.user_id == user.id,
                    )
                    .returning(ProjectMemberRow.id)
                )
            if removed is None:
                raise NotFoundError(f"'{username}' is not a member of project '{slug}'")
            AuditLog.add(
                session,
                principal.user_id,
                "project.member_remove",
                f"project:{slug}",
                detail={"user": username},
                project_id=project.id,
            )

    @staticmethod
    def _team_project(project: ProjectRow) -> ProjectRow:
        if project.team_id is None:
            raise ConflictError(
                f"project '{project.slug}' is personal: it has no members"
            )
        return project

    @staticmethod
    async def _team_member(
        session: AsyncSession, project: ProjectRow, username: str
    ) -> UserRow:
        user = await session.scalar(select(UserRow).where(UserRow.username == username))
        if user is None:
            raise NotFoundError(f"user '{username}' does not exist")
        membership = await session.scalar(
            select(MembershipRow).where(
                MembershipRow.team_id == project.team_id,
                MembershipRow.user_id == user.id,
            )
        )
        if membership is None:
            raise ConflictError(
                f"'{username}' is not in the team of project '{project.slug}':"
                " add the user to the team first"
            )
        return user

    @staticmethod
    async def _members(
        session: AsyncSession, project: ProjectRow
    ) -> list[ProjectMember]:
        leads = await session.execute(
            select(UserRow.username, UserRow.display_name)
            .join(MembershipRow, MembershipRow.user_id == UserRow.id)
            .where(
                MembershipRow.team_id == project.team_id,
                MembershipRow.role == Role.LEAD.value,
            )
        )
        members = {
            username: ProjectMember(
                username=username,
                display_name=display_name,
                role=ProjectRole.LEAD,
                team_lead=True,
            )
            for username, display_name in leads
        }
        rows = await session.execute(
            select(UserRow.username, UserRow.display_name, ProjectMemberRow.role)
            .join(ProjectMemberRow, ProjectMemberRow.user_id == UserRow.id)
            .where(ProjectMemberRow.project_id == project.id)
        )
        for username, display_name, role in rows:
            members.setdefault(
                username,
                ProjectMember(
                    username=username, display_name=display_name, role=ProjectRole(role)
                ),
            )
        return sorted(members.values(), key=lambda member: member.username)

    async def _record(
        self, session: AsyncSession, project: ProjectRow, principal: Principal
    ) -> ProjectRecord:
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
            member=self._scope.opens(principal, project, team),
            role=ProjectScope.role(principal, project, team),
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
            .where(
                table.project_id == project.id,
                *(
                    [table.archived_at.is_(None)]
                    if hasattr(table, "archived_at")
                    else []
                ),
                *where,
            )
        )
