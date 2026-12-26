"""Links with which a user sets the own password. No admin knows it."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.db import Database
from evenbeam.db.tables import PasswordLinkRow, SessionRow, UserRow
from evenbeam.errors import ConflictError, ForbiddenError, NotFoundError

from .credentials import Passwords, Tokens
from .models import (
    PasswordLinkCreated,
    PasswordLinkPreview,
    PasswordLinkRecord,
    Principal,
)
from .throttle import LoginThrottle


class PasswordLinkService:
    """An admin makes a link for a user. The old password and the sessions
    work until the user uses the link. The user sees each link in the
    profile, with its admin, and can cancel it."""

    TTL = timedelta(hours=24)
    # How long the profile names an old link.
    SHOWN = timedelta(days=90)
    GONE = "this link does not work: it is wrong, expired, cancelled or used"

    def __init__(
        self, database: Database, passwords: Passwords, throttle: LoginThrottle
    ) -> None:
        self._database = database
        self._passwords = passwords
        self._throttle = throttle

    # ------------------------------------------------------------ admin

    async def create(self, principal: Principal, username: str) -> PasswordLinkCreated:
        """A new link; an older one of the user stops."""
        if username == principal.username:
            raise ConflictError("change your own password with the current one")
        token, now = Tokens.new(), datetime.now(UTC)
        async with self._database.session() as session, session.begin():
            user = await session.scalar(
                select(UserRow).where(UserRow.username == username)
            )
            if user is None:
                raise NotFoundError(f"user '{username}' does not exist")
            if not user.is_active:
                raise ConflictError(f"user '{username}' is not active")
            await self.cancel_open(session, user.id)
            session.add(
                PasswordLinkRow(
                    user_id=user.id,
                    token_hash=Tokens.digest(token),
                    created_by=principal.user_id,
                    created_at=now,
                    expires_at=now + self.TTL,
                )
            )
            AuditLog.add(
                session, principal.user_id, "user.password_link", f"user:{username}"
            )
        return PasswordLinkCreated(token=token, expires_at=now + self.TTL)

    # ----------------------------------------------------------- public

    async def preview(self, token: str) -> PasswordLinkPreview:
        async with self._database.session() as session:
            row = await session.scalar(
                select(PasswordLinkRow).where(
                    PasswordLinkRow.token_hash == Tokens.digest(token)
                )
            )
            user = await session.get(UserRow, row.user_id) if row else None
            if user is None or not user.is_active or not self._open(row):
                raise NotFoundError(self.GONE)
            return PasswordLinkPreview(
                username=user.username,
                first=user.password_hash is None,
                expires_at=row.expires_at,
            )

    async def use(self, token: str, password: str, address: str) -> str:
        """Set the password; every session of the user ends. The username:
        the caller signs the user in."""
        throttle_key = f"password-link:{address}"
        self._throttle.check(address, throttle_key)
        now = datetime.now(UTC)
        try:
            async with self._database.session() as session, session.begin():
                # One statement: of two requests at once, one gets the link.
                row = (
                    await session.execute(
                        update(PasswordLinkRow)
                        .where(
                            PasswordLinkRow.token_hash == Tokens.digest(token),
                            PasswordLinkRow.used_at.is_(None),
                            PasswordLinkRow.cancelled_at.is_(None),
                            PasswordLinkRow.expires_at > now,
                        )
                        .values(used_at=now)
                        .returning(PasswordLinkRow.user_id, PasswordLinkRow.created_by)
                    )
                ).one_or_none()
                user = await session.get(UserRow, row.user_id) if row else None
                if user is None or not user.is_active:
                    raise NotFoundError(self.GONE)
                admin = (
                    await session.get(UserRow, row.created_by)
                    if row.created_by
                    else None
                )
                if user.password_hash is None:
                    # The first password replaces nothing: no notice.
                    await session.execute(
                        update(PasswordLinkRow)
                        .where(PasswordLinkRow.token_hash == Tokens.digest(token))
                        .values(seen_at=now)
                    )
                user.password_hash = self._passwords.hash(password)
                await session.execute(
                    delete(SessionRow).where(SessionRow.user_id == user.id)
                )
                AuditLog.add(
                    session,
                    user.id,
                    "user.password_change",
                    f"user:{user.username}",
                    detail={
                        "via": "link",
                        "link_by": admin.username if admin else None,
                        "address": address,
                    },
                )
                username = user.username
        except NotFoundError:
            self._throttle.failed(address, throttle_key)
            raise
        self._throttle.succeeded(username)
        return username

    # ------------------------------------------------------------- user

    async def mine(self, principal: Principal) -> list[PasswordLinkRecord]:
        """The links for this user, newest first."""
        async with self._database.session() as session:
            rows = await session.execute(
                select(PasswordLinkRow, UserRow.username)
                .outerjoin(UserRow, UserRow.id == PasswordLinkRow.created_by)
                .where(
                    PasswordLinkRow.user_id == principal.user_id,
                    PasswordLinkRow.created_at > datetime.now(UTC) - self.SHOWN,
                )
                .order_by(PasswordLinkRow.id.desc())
            )
            return [
                PasswordLinkRecord(
                    id=row.id,
                    created_by=admin,
                    created_at=row.created_at,
                    expires_at=row.expires_at,
                    used_at=row.used_at,
                    cancelled_at=row.cancelled_at,
                    seen_at=row.seen_at,
                    open=self._open(row),
                )
                for row, admin in rows.tuples()
            ]

    async def cancel(self, principal: Principal) -> None:
        """The user does not want a new password: the open link stops."""
        self._in_browser(principal)
        async with self._database.session() as session, session.begin():
            if not await self.cancel_open(session, principal.user_id):
                raise ConflictError("no link is open")
            AuditLog.add(
                session,
                principal.user_id,
                "user.password_link_cancel",
                f"user:{principal.username}",
            )

    async def seen(self, principal: Principal) -> None:
        """The user read that a link changed the password."""
        self._in_browser(principal)
        async with self._database.session() as session, session.begin():
            await session.execute(
                update(PasswordLinkRow)
                .where(
                    PasswordLinkRow.user_id == principal.user_id,
                    PasswordLinkRow.used_at.is_not(None),
                    PasswordLinkRow.seen_at.is_(None),
                )
                .values(seen_at=datetime.now(UTC))
            )

    # ---------------------------------------------------------- helpers

    @staticmethod
    def _in_browser(principal: Principal) -> None:
        if principal.via != "session":
            raise ForbiddenError("sign in with the browser to answer a password link")

    @staticmethod
    async def cancel_open(session: AsyncSession, user_id: int) -> bool:
        now = datetime.now(UTC)
        found = await session.scalars(
            update(PasswordLinkRow)
            .where(
                PasswordLinkRow.user_id == user_id,
                PasswordLinkRow.used_at.is_(None),
                PasswordLinkRow.cancelled_at.is_(None),
                PasswordLinkRow.expires_at > now,
            )
            .values(cancelled_at=now)
            .returning(PasswordLinkRow.id)
        )
        return bool(found.all())

    @staticmethod
    def _open(row: PasswordLinkRow) -> bool:
        return (
            row.used_at is None
            and row.cancelled_at is None
            and row.expires_at > datetime.now(UTC)
        )
