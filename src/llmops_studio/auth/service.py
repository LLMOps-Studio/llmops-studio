"""Users, sign-in, sessions and API keys."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.audit import AuditLog
from llmops_studio.db import Database
from llmops_studio.db.personal import PersonalProject
from llmops_studio.db.tables import (
    ApiKeyRow,
    MembershipRow,
    ProjectMemberRow,
    ProjectRow,
    SessionRow,
    TeamRow,
    UserRow,
)
from llmops_studio.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthenticatedError,
)

from .credentials import Passwords, Tokens
from .models import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyRecord,
    Principal,
    ProjectRole,
    Role,
    SessionGrant,
    UserCreate,
    UserRecord,
)
from .throttle import LoginThrottle


class AuthService:
    SESSION_TTL = timedelta(hours=12)

    def __init__(
        self,
        database: Database,
        audit: AuditLog,
        passwords: Passwords | None = None,
        throttle: LoginThrottle | None = None,
    ) -> None:
        self._database = database
        self._audit = audit
        self._passwords = passwords or Passwords()
        self._throttle = throttle or LoginThrottle()

    # ------------------------------------------------------------- users

    async def list_users(self) -> list[UserRecord]:
        async with self._database.session() as session:
            rows = await session.scalars(select(UserRow).order_by(UserRow.username))
            return [self._user_record(row) for row in rows]

    async def create_user(self, user: UserCreate, actor_id: int | None) -> UserRecord:
        async with self._database.session() as session, session.begin():
            row = UserRow(
                username=user.username,
                display_name=user.display_name or user.username,
                password_hash=(
                    self._passwords.hash(user.password) if user.password else None
                ),
                is_admin=user.is_admin,
                is_active=True,
                created_at=datetime.now(UTC),
            )
            session.add(row)
            try:
                await session.flush()
            except IntegrityError:
                raise ConflictError(f"user '{user.username}' exists") from None
            AuditLog.add(
                session,
                actor_id,
                "user.create",
                f"user:{user.username}",
                detail={"is_admin": user.is_admin},
            )
            return self._user_record(row)

    async def ensure_admin(self, username: str, password: str) -> bool:
        """Create the first admin when no user exists. True if created."""
        async with self._database.session() as session:
            count = await session.scalar(select(func.count()).select_from(UserRow))
        if count:
            return False
        await self.create_user(
            UserCreate(username=username, password=password, is_admin=True), None
        )
        return True

    # ---------------------------------------------------------- sessions

    async def login(self, username: str, password: str, address: str) -> SessionGrant:
        self._throttle.check(address, username)
        async with self._database.session() as session, session.begin():
            user = await session.scalar(
                select(UserRow).where(UserRow.username == username)
            )
            valid = self._passwords.verify(
                user.password_hash if user else None, password
            )
            if user is None or not valid or not user.is_active:
                # Recorded in this transaction, which commits: the error is
                # raised after the block.
                self._throttle.failed(address, username)
                AuditLog.add(
                    session,
                    None,
                    "auth.login_failed",
                    f"user:{username}",
                    detail={"address": address},
                )
                grant = None
            else:
                grant = await self._start_session(session, user, password, address)
        if grant is None:
            raise UnauthenticatedError("wrong username or password")
        self._throttle.succeeded(username)
        return grant

    async def _start_session(
        self, session: AsyncSession, user: UserRow, password: str, address: str
    ) -> SessionGrant:
        if user.password_hash and self._passwords.needs_rehash(user.password_hash):
            user.password_hash = self._passwords.hash(password)
        token, csrf_token = Tokens.new(), Tokens.new()
        now = datetime.now(UTC)
        session.add(
            SessionRow(
                token_hash=Tokens.digest(token),
                user_id=user.id,
                csrf_token=csrf_token,
                created_at=now,
                expires_at=now + self.SESSION_TTL,
            )
        )
        # Expired sessions of this user go when a new one starts.
        await session.execute(
            delete(SessionRow).where(
                SessionRow.user_id == user.id, SessionRow.expires_at < now
            )
        )
        AuditLog.add(
            session,
            user.id,
            "auth.login",
            f"user:{user.username}",
            detail={"address": address},
        )
        # The first sign-in makes the user's personal project.
        await PersonalProject.ensure(session, user)
        return SessionGrant(
            token=token,
            csrf_token=csrf_token,
            expires_at=now + self.SESSION_TTL,
            principal=await self._principal(session, user, "session", csrf_token),
        )

    async def logout(self, token: str) -> None:
        async with self._database.session() as session, session.begin():
            await session.execute(
                delete(SessionRow).where(SessionRow.token_hash == Tokens.digest(token))
            )

    async def from_session(self, token: str) -> Principal:
        async with self._database.session() as session:
            row = await session.get(SessionRow, Tokens.digest(token))
            if row is None or self._expired(row.expires_at):
                raise UnauthenticatedError("session expired; sign in again")
            user = await session.get(UserRow, row.user_id)
            if user is None or not user.is_active:
                raise UnauthenticatedError()
            return await self._principal(session, user, "session", row.csrf_token)

    # ----------------------------------------------------------- API keys

    async def create_api_key(
        self, principal: Principal, request: ApiKeyCreate
    ) -> ApiKeyCreated:
        key, prefix = Tokens.new_api_key()
        now = datetime.now(UTC)
        expires = (
            now + timedelta(days=request.expires_in_days)
            if request.expires_in_days
            else None
        )
        async with self._database.session() as session, session.begin():
            project_id = None
            if request.project is not None:
                project_id = await self._key_project(session, principal, request)
            row = ApiKeyRow(
                prefix=prefix,
                key_hash=Tokens.digest(key),
                name=request.name,
                user_id=principal.user_id,
                project_id=project_id,
                role=request.role.value if request.role else None,
                created_at=now,
                expires_at=expires,
            )
            session.add(row)
            AuditLog.add(
                session,
                principal.user_id,
                "api_key.create",
                f"api_key:{prefix}",
                detail={"project": request.project, "role": row.role},
            )
            record = self._key_record(row, request.project)
        return ApiKeyCreated(key=key, **record.model_dump())

    @staticmethod
    async def _key_project(
        session: AsyncSession, principal: Principal, request: ApiKeyCreate
    ) -> int:
        """The project of a new project key: one that the user opens, and a
        role no higher than the user's own."""
        project = await session.scalar(
            select(ProjectRow).where(ProjectRow.slug == request.project)
        )
        if project is None:
            raise NotFoundError(f"project '{request.project}' does not exist")
        if project.owner_user_id is not None:
            if project.owner_user_id != principal.user_id:
                raise NotFoundError(f"project '{request.project}' does not exist")
            return project.id
        team = await session.get(TeamRow, project.team_id)
        if team is None or team.slug not in principal.roles:
            raise NotFoundError(f"project '{request.project}' does not exist")
        own = (
            ProjectRole.LEAD
            if principal.roles[team.slug] == Role.LEAD
            else principal.project_roles.get(project.slug)
        )
        if own is None:
            raise ForbiddenError(
                f"'{principal.username}' has no role in project '{project.slug}'"
            )
        if request.role is not None and request.role.rank > own.rank:
            raise ForbiddenError(
                f"a key cannot have more than your role '{own.value}' in"
                f" project '{project.slug}'"
            )
        return project.id

    async def list_api_keys(self, principal: Principal) -> list[ApiKeyRecord]:
        async with self._database.session() as session:
            rows = await session.execute(
                select(ApiKeyRow, ProjectRow.slug)
                .outerjoin(ProjectRow, ProjectRow.id == ApiKeyRow.project_id)
                .where(ApiKeyRow.user_id == principal.user_id)
                .order_by(ApiKeyRow.id)
            )
            return [self._key_record(row, project) for row, project in rows]

    async def revoke_api_key(self, principal: Principal, prefix: str) -> None:
        async with self._database.session() as session, session.begin():
            row = await session.scalar(
                select(ApiKeyRow).where(
                    ApiKeyRow.prefix == prefix, ApiKeyRow.user_id == principal.user_id
                )
            )
            if row is None:
                raise NotFoundError(f"API key '{prefix}' does not exist")
            row.revoked_at = row.revoked_at or datetime.now(UTC)
            AuditLog.add(
                session, principal.user_id, "api_key.revoke", f"api_key:{prefix}"
            )

    async def from_api_key(self, key: str) -> Principal:
        async with self._database.session() as session, session.begin():
            row = await session.scalar(
                select(ApiKeyRow).where(ApiKeyRow.key_hash == Tokens.digest(key))
            )
            if (
                row is None
                or row.revoked_at is not None
                or (row.expires_at is not None and self._expired(row.expires_at))
            ):
                raise UnauthenticatedError("unknown, revoked or expired API key")
            row.last_used_at = datetime.now(UTC)
            user = await session.get(UserRow, row.user_id)
            if user is None or not user.is_active:
                raise UnauthenticatedError()
            await PersonalProject.ensure(session, user)
            principal = await self._principal(session, user, "api_key", None)
            if row.project_id is None:
                return principal
            project = await session.get(ProjectRow, row.project_id)
            # A project key is never a platform admin key.
            return principal.model_copy(
                update={
                    "is_admin": False,
                    "key_project": project.slug if project else "",
                    "key_role": ProjectRole(row.role) if row.role else None,
                }
            )

    # ------------------------------------------------------------ helpers

    @staticmethod
    async def _principal(
        session: AsyncSession, user: UserRow, via: str, csrf_token: str | None
    ) -> Principal:
        memberships = await session.execute(
            select(TeamRow.slug, MembershipRow.role)
            .join(TeamRow, TeamRow.id == MembershipRow.team_id)
            .where(MembershipRow.user_id == user.id)
        )
        project_roles = await session.execute(
            select(ProjectRow.slug, ProjectMemberRow.role)
            .join(ProjectRow, ProjectRow.id == ProjectMemberRow.project_id)
            .where(ProjectMemberRow.user_id == user.id)
        )
        return Principal(
            user_id=user.id,
            username=user.username,
            display_name=user.display_name,
            is_admin=user.is_admin,
            roles={slug: Role(role) for slug, role in memberships},
            project_roles={slug: ProjectRole(role) for slug, role in project_roles},
            via=via,
            csrf_token=csrf_token,
        )

    @staticmethod
    def _expired(moment: datetime) -> bool:
        # SQLite returns naive datetimes; they are stored in UTC.
        aware = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
        return aware <= datetime.now(UTC)

    @staticmethod
    def _user_record(row: UserRow) -> UserRecord:
        return UserRecord(
            id=row.id,
            username=row.username,
            display_name=row.display_name,
            is_admin=row.is_admin,
            is_active=row.is_active,
        )

    @staticmethod
    def _key_record(row: ApiKeyRow, project: str | None = None) -> ApiKeyRecord:
        return ApiKeyRecord(
            prefix=row.prefix,
            name=row.name,
            project=project,
            role=ProjectRole(row.role) if row.role else None,
            created_at=row.created_at,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
            last_used_at=row.last_used_at,
        )
