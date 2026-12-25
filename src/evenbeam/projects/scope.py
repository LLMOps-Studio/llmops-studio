"""Which projects a user sees, and what they may do in each.

A user sees their own personal projects and the projects of their teams.
Platform admins see the same: an admin who is not in a team does not see
its projects. A project that the user does not see answers 404, so its
existence stays hidden. The system scheduler sees every project.

In a team project, the user's project role gives the permissions. A team
lead is a lead in every project of the team. A team member without a
project role sees the project's name only: its contents answer 403.
"""

from datetime import datetime
from typing import ClassVar

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.auth import AccessPolicy, Principal, ProjectRole, Role
from evenbeam.db.personal import PersonalProject
from evenbeam.db.tables import ProjectRow, TeamRow, UserRow
from evenbeam.errors import ConflictError, ForbiddenError, NotFoundError


class ProjectScope:
    # ``?project=*``: every project that the user sees.
    ALL: ClassVar[str] = "*"

    def __init__(self, policy: AccessPolicy) -> None:
        self._policy = policy

    # ------------------------------------------------------------ visible

    @staticmethod
    def visible_query(principal: Principal) -> Select:
        """The ids of the projects that the principal sees by name."""
        query = select(ProjectRow.id)
        if principal.user_id is None:
            return query
        if principal.key_project is not None:
            query = query.where(ProjectRow.slug == principal.key_project)
        return query.outerjoin(TeamRow, TeamRow.id == ProjectRow.team_id).where(
            or_(
                ProjectRow.owner_user_id == principal.user_id,
                TeamRow.slug.in_(list(principal.roles)),
            )
        )

    @staticmethod
    def open_query(principal: Principal) -> Select:
        """The ids of the projects whose contents the principal reads: own
        personal projects, projects of a team that the user leads, projects
        with a project role. A platform admin reads every project of
        their teams."""
        query = select(ProjectRow.id)
        if principal.user_id is None:
            return query
        led = [team for team, role in principal.roles.items() if role == Role.LEAD]
        teams = list(principal.roles) if principal.is_admin else led
        if principal.key_project is not None:
            query = query.where(ProjectRow.slug == principal.key_project)
        return query.outerjoin(TeamRow, TeamRow.id == ProjectRow.team_id).where(
            or_(
                ProjectRow.owner_user_id == principal.user_id,
                TeamRow.slug.in_(teams),
                ProjectRow.slug.in_(list(principal.project_roles)),
            )
        )

    async def ids(
        self, session: AsyncSession, principal: Principal, slug: str | None
    ) -> list[int]:
        """Project ids for a list: one project, or all whose contents the
        user reads (``*`` or no project given)."""
        if slug is None or slug == self.ALL:
            return list(await session.scalars(self.open_query(principal)))
        project = await self.find(session, principal, slug)
        await self.check(session, principal, project, "agent.read", write=False)
        return [project.id]

    @staticmethod
    def sees(principal: Principal, project: ProjectRow, team: str | None) -> bool:
        if principal.user_id is None:
            return True
        if principal.key_project is not None and project.slug != principal.key_project:
            # A project key: other projects stay hidden.
            return False
        if project.owner_user_id is not None:
            return project.owner_user_id == principal.user_id
        return team is not None and team in principal.roles

    @staticmethod
    def role(
        principal: Principal, project: ProjectRow, team: str | None
    ) -> ProjectRole | None:
        """The principal's role in a team project; None: name only."""
        if team is None:
            return None
        if principal.roles.get(team) == Role.LEAD:
            role = ProjectRole.LEAD
        else:
            role = principal.project_roles.get(project.slug)
        return role.at_most(principal.key_role) if role else None

    def opens(
        self, principal: Principal, project: ProjectRow, team: str | None
    ) -> bool:
        """The principal reads the contents of the project."""
        if not self.sees(principal, project, team):
            return False
        if principal.user_id is None or project.owner_user_id is not None:
            return True
        return principal.is_admin or self.role(principal, project, team) is not None

    def allows(
        self,
        principal: Principal,
        project: ProjectRow,
        team: str | None,
        permission: str,
    ) -> bool:
        """``permission`` in a project that the principal sees."""
        if not self.sees(principal, project, team):
            return False
        if principal.user_id is None:
            return True
        if project.owner_user_id is not None:
            # The owner may do everything in a personal project (a project
            # key: up to its role); admin-only permissions (gate override)
            # still need the admin flag.
            if permission in self._policy.admin_only and not principal.is_admin:
                return False
            if principal.key_role is None:
                return True
            return permission in self._policy.permissions(principal.key_role)
        if principal.is_admin:
            return True
        if permission in self._policy.admin_only:
            return False
        role = self.role(principal, project, team)
        return role is not None and permission in self._policy.permissions(role)

    # -------------------------------------------------------------- find

    async def find(
        self, session: AsyncSession, principal: Principal, slug: str | None
    ) -> ProjectRow:
        """The project to read. None: the user's personal project."""
        if slug is None:
            return await self.personal(session, principal)
        project = await session.scalar(
            select(ProjectRow).where(ProjectRow.slug == slug)
        )
        if project is None or not self.sees(
            principal, project, await self.team_of(session, project)
        ):
            raise NotFoundError(f"project '{slug}' does not exist")
        return project

    async def require(
        self,
        session: AsyncSession,
        principal: Principal,
        slug: str | None,
        permission: str,
        write: bool = True,
    ) -> ProjectRow:
        """The project, when the principal has ``permission`` in it."""
        project = await self.find(session, principal, slug)
        await self.check(session, principal, project, permission, write)
        return project

    async def check(
        self,
        session: AsyncSession,
        principal: Principal,
        project: ProjectRow,
        permission: str,
        write: bool = False,
    ) -> None:
        """404 when the user does not see the project, 403 without the
        permission, 409 when ``write`` goes to an archived project."""
        team = await self.team_of(session, project)
        if not self.sees(principal, project, team):
            raise NotFoundError(f"project '{project.slug}' does not exist")
        if not self.allows(principal, project, team, permission):
            where = f" in project '{project.slug}'"
            raise ForbiddenError(f"'{principal.username}' may not {permission}{where}")
        if write and project.archived_at is not None:
            raise ConflictError(f"project '{project.slug}' is archived")

    @staticmethod
    def check_open(name: str, archived_at: datetime | None) -> None:
        """409: an archived thing takes no change."""
        if archived_at is not None:
            raise ConflictError(f"{name} is archived; bring it back first")

    @staticmethod
    def join_first(team: str) -> str:
        """An admin knows every team, so the answer names the missing step."""
        return f"you are not a member of team '{team}'; add yourself to it first"

    async def for_team(
        self,
        session: AsyncSession,
        principal: Principal,
        team_slug: str,
        slug: str | None,
    ) -> ProjectRow:
        """The project of the old ``/teams/{team}/...`` address: the team's
        only project, or the one that ``?project=`` names."""
        team = await session.scalar(select(TeamRow).where(TeamRow.slug == team_slug))
        visible = team is not None and (
            principal.user_id is None or team_slug in principal.roles
        )
        if not visible:
            if team is not None and principal.is_admin:
                raise ForbiddenError(self.join_first(team_slug))
            raise NotFoundError(f"team '{team_slug}' does not exist")
        if slug is not None:
            project = await self.find(session, principal, slug)
            if project.team_id != team.id:
                raise NotFoundError(f"team '{team_slug}' has no project '{slug}'")
            return project
        projects = list(
            await session.scalars(
                select(ProjectRow)
                .where(ProjectRow.team_id == team.id)
                .order_by(ProjectRow.id)
            )
        )
        if len(projects) != 1:
            raise ConflictError(
                f"team '{team_slug}' has {len(projects)} projects; "
                "name one with ?project="
            )
        return projects[0]

    # ---------------------------------------------------------- personal

    async def personal(self, session: AsyncSession, principal: Principal) -> ProjectRow:
        """The user's first personal project. Sign-in makes it; a user from
        before gets it here (kept when the request writes)."""
        if principal.user_id is None:
            raise NotFoundError("the system user has no personal project")
        user = await session.get(UserRow, principal.user_id)
        if user is None:
            raise NotFoundError(f"user '{principal.username}' does not exist")
        return await PersonalProject.ensure(session, user)

    @staticmethod
    async def team_of(session: AsyncSession, project: ProjectRow) -> str | None:
        if project.team_id is None:
            return None
        team = await session.get(TeamRow, project.team_id)
        return team.slug if team else None
