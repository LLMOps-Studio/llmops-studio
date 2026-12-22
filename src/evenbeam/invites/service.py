"""Team invite links: make, list, revoke, preview and accept."""

import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.auth import (
    AccessPolicy,
    LoginThrottle,
    Passwords,
    Principal,
    ProjectRole,
    Role,
    Tokens,
)
from evenbeam.db import Database
from evenbeam.db.tables import (
    InviteRow,
    MembershipRow,
    ProjectMemberRow,
    ProjectRow,
    TeamRow,
    UserRow,
)
from evenbeam.errors import ConflictError, InvalidInputError, NotFoundError

from .models import (
    InviteAccept,
    InviteCreate,
    InviteCreated,
    InvitePreview,
    InviteRecord,
)


class InviteService:
    """A team lead (or a platform admin) makes a link with a team role, an
    optional project role, an expiry and a use limit. Each person who opens
    the link picks a username and a password and joins with those roles."""

    PERMISSION = "team.members"
    GONE = "this invite link does not work: it is wrong, expired, revoked or used up"

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        passwords: Passwords | None = None,
        throttle: LoginThrottle | None = None,
    ) -> None:
        self._database = database
        self._policy = policy
        self._passwords = passwords or Passwords()
        self._throttle = throttle or LoginThrottle()

    # ------------------------------------------------------------ leads

    async def create(
        self, principal: Principal, team_slug: str, body: InviteCreate
    ) -> InviteCreated:
        self._policy.require(principal, self.PERMISSION, team_slug)
        if (body.project is None) != (body.project_role is None):
            raise InvalidInputError("give both project and project_role, or neither")
        prefix = secrets.token_hex(4)
        token = f"{prefix}.{Tokens.new()}"
        now = datetime.now(UTC)
        async with self._database.session() as session, session.begin():
            team = await self._team(session, team_slug)
            project = await self._project(session, team, body.project)
            row = InviteRow(
                prefix=prefix,
                token_hash=Tokens.digest(token),
                team_id=team.id,
                role=body.role.value,
                project_id=project.id if project else None,
                project_role=body.project_role.value if body.project_role else None,
                created_by=principal.user_id,
                created_at=now,
                expires_at=now + timedelta(days=body.expires_in_days),
                max_uses=body.max_uses,
                uses=0,
            )
            session.add(row)
            await session.flush()
            AuditLog.add(
                session,
                principal.user_id,
                "invite.create",
                f"team:{team_slug}",
                detail={
                    "prefix": prefix,
                    "role": body.role.value,
                    "project": body.project,
                    "max_uses": body.max_uses,
                },
            )
            record = await self._record(session, row, team, project)
        return InviteCreated(token=token, invite=record)

    async def list_invites(
        self, principal: Principal, team_slug: str
    ) -> list[InviteRecord]:
        self._policy.require(principal, self.PERMISSION, team_slug)
        async with self._database.session() as session:
            team = await self._team(session, team_slug)
            rows = await session.scalars(
                select(InviteRow)
                .where(InviteRow.team_id == team.id)
                .order_by(InviteRow.created_at.desc())
            )
            records = []
            for row in rows:
                project = (
                    await session.get(ProjectRow, row.project_id)
                    if row.project_id
                    else None
                )
                records.append(await self._record(session, row, team, project))
            return records

    async def revoke(self, principal: Principal, team_slug: str, prefix: str) -> None:
        self._policy.require(principal, self.PERMISSION, team_slug)
        async with self._database.session() as session, session.begin():
            team = await self._team(session, team_slug)
            row = await session.scalar(
                select(InviteRow).where(
                    InviteRow.team_id == team.id, InviteRow.prefix == prefix
                )
            )
            if row is None:
                raise NotFoundError(f"invite '{prefix}' does not exist")
            if row.revoked_at is None:
                row.revoked_at = datetime.now(UTC)
                AuditLog.add(
                    session,
                    principal.user_id,
                    "invite.revoke",
                    f"team:{team_slug}",
                    detail={"prefix": prefix},
                )

    # ----------------------------------------------------------- public

    async def preview(self, token: str) -> InvitePreview:
        async with self._database.session() as session:
            row = await self._usable(session, token)
            team = await session.get(TeamRow, row.team_id)
            project = (
                await session.get(ProjectRow, row.project_id)
                if row.project_id
                else None
            )
            return InvitePreview(
                team=team.slug,
                team_name=team.name,
                role=Role(row.role),
                project=project.slug if project else None,
                project_name=project.name if project else None,
                project_role=(
                    ProjectRole(row.project_role) if row.project_role else None
                ),
                expires_at=row.expires_at,
            )

    async def accept(self, token: str, body: InviteAccept, address: str) -> None:
        """Make the user and the memberships. The caller then signs them in."""
        throttle_key = f"invite:{address}"
        self._throttle.check(address, throttle_key)
        try:
            async with self._database.session() as session, session.begin():
                row = await self._usable(session, token)
                taken = await session.execute(
                    update(InviteRow)
                    .where(InviteRow.id == row.id, InviteRow.uses < InviteRow.max_uses)
                    .values(uses=InviteRow.uses + 1)
                )
                if taken.rowcount != 1:
                    raise NotFoundError(self.GONE)
                user = UserRow(
                    username=body.username,
                    display_name=body.display_name or body.username,
                    password_hash=self._passwords.hash(body.password),
                    is_admin=False,
                    is_active=True,
                    created_at=datetime.now(UTC),
                )
                session.add(user)
                try:
                    await session.flush()
                except IntegrityError:
                    raise ConflictError(f"user '{body.username}' exists") from None
                session.add(
                    MembershipRow(team_id=row.team_id, user_id=user.id, role=row.role)
                )
                if row.project_id is not None and row.project_role is not None:
                    session.add(
                        ProjectMemberRow(
                            project_id=row.project_id,
                            user_id=user.id,
                            role=row.project_role,
                            added_at=datetime.now(UTC),
                        )
                    )
                AuditLog.add(
                    session,
                    user.id,
                    "invite.accept",
                    f"user:{body.username}",
                    detail={"prefix": row.prefix, "role": row.role},
                )
        except NotFoundError:
            self._throttle.failed(address, throttle_key)
            raise

    # ---------------------------------------------------------- helpers

    async def _usable(self, session: AsyncSession, token: str) -> InviteRow:
        row = await session.scalar(
            select(InviteRow).where(InviteRow.token_hash == Tokens.digest(token))
        )
        if row is None or not self._active(row):
            raise NotFoundError(self.GONE)
        return row

    @staticmethod
    def _active(row: InviteRow) -> bool:
        return (
            row.revoked_at is None
            and row.uses < row.max_uses
            and row.expires_at > datetime.now(UTC)
        )

    @staticmethod
    async def _team(session: AsyncSession, slug: str) -> TeamRow:
        team = await session.scalar(select(TeamRow).where(TeamRow.slug == slug))
        if team is None:
            raise NotFoundError(f"team '{slug}' does not exist")
        return team

    @staticmethod
    async def _project(
        session: AsyncSession, team: TeamRow, slug: str | None
    ) -> ProjectRow | None:
        if slug is None:
            return None
        project = await session.scalar(
            select(ProjectRow).where(
                ProjectRow.slug == slug, ProjectRow.team_id == team.id
            )
        )
        if project is None:
            raise NotFoundError(f"team '{team.slug}' has no project '{slug}'")
        return project

    async def _record(
        self,
        session: AsyncSession,
        row: InviteRow,
        team: TeamRow,
        project: ProjectRow | None,
    ) -> InviteRecord:
        creator = await session.get(UserRow, row.created_by) if row.created_by else None
        return InviteRecord(
            prefix=row.prefix,
            team=team.slug,
            role=Role(row.role),
            project=project.slug if project else None,
            project_role=ProjectRole(row.project_role) if row.project_role else None,
            created_by=creator.username if creator else None,
            created_at=row.created_at,
            expires_at=row.expires_at,
            max_uses=row.max_uses,
            uses=row.uses,
            revoked=row.revoked_at is not None,
            active=self._active(row),
        )
