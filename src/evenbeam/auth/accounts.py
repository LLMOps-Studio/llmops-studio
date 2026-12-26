"""User accounts after sign-up: deactivation and passwords."""

from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.db import Database
from evenbeam.db.tables import ApiKeyRow, SessionRow, UserRow
from evenbeam.errors import (
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)

from .credentials import Passwords, Tokens
from .links import PasswordLinkService
from .models import PasswordChange, Principal, ProfileUpdate, UserRecord
from .throttle import LoginThrottle


class AccountService:
    def __init__(
        self, database: Database, passwords: Passwords, throttle: LoginThrottle
    ) -> None:
        self._database = database
        self._passwords = passwords
        self._throttle = throttle

    async def set_active(
        self, principal: Principal, username: str, active: bool
    ) -> UserRecord:
        """A deactivated user loses the sessions and the API keys at once.
        After a reactivation the revoked keys stay revoked."""
        if username == principal.username and not active:
            raise ConflictError("you cannot deactivate your own account")
        async with self._database.session() as session, session.begin():
            user = await self._find(session, username)
            if user.is_active == active:
                return UserRecord.model_validate(user, from_attributes=True)
            user.is_active = active
            revoked = 0
            if not active:
                await self._end_sessions(session, user)
                await PasswordLinkService.cancel_open(session, user.id)
                revoked = await self._revoke_keys(session, user)
            AuditLog.add(
                session,
                principal.user_id,
                "user.activate" if active else "user.deactivate",
                f"user:{username}",
                detail={} if active else {"revoked_keys": revoked},
            )
            return UserRecord.model_validate(user, from_attributes=True)

    async def set_admin(
        self, principal: Principal, username: str, admin: bool
    ) -> UserRecord:
        """Give or take the rights of a platform admin. Nobody takes their
        own, so one admin always stays."""
        if username == principal.username and not admin:
            raise ConflictError("another admin must take your admin rights")
        async with self._database.session() as session, session.begin():
            user = await self._find(session, username)
            if user.is_admin != admin:
                user.is_admin = admin
                AuditLog.add(
                    session,
                    principal.user_id,
                    "user.admin_give" if admin else "user.admin_take",
                    f"user:{username}",
                )
            return UserRecord.model_validate(user, from_attributes=True)

    async def sign_out(self, principal: Principal, username: str) -> None:
        """End every session of a user, for example when somebody else has
        the account. The password and the API keys stay."""
        async with self._database.session() as session, session.begin():
            user = await self._find(session, username)
            await self._end_sessions(session, user)
            AuditLog.add(
                session, principal.user_id, "user.sign_out", f"user:{username}"
            )

    async def reset_password(self, username: str, password: str) -> None:
        """A new password from the command line of the server, for an admin
        who cannot sign in. Every session of the user ends."""
        async with self._database.session() as session, session.begin():
            user = await self._find(session, username)
            user.password_hash = self._passwords.hash(password)
            await self._end_sessions(session, user)
            AuditLog.add(
                session,
                None,
                "user.password_reset",
                f"user:{username}",
                detail={"via": "command line"},
            )
        self._throttle.succeeded(username)

    async def change_profile(
        self, principal: Principal, change: ProfileUpdate
    ) -> Principal:
        """The user's own display name."""
        if principal.via != "session":
            raise ForbiddenError("sign in with the browser to change the profile")
        async with self._database.session() as session, session.begin():
            user = await self._find(session, principal.username)
            before, user.display_name = user.display_name, change.display_name
            if before != change.display_name:
                AuditLog.add(
                    session,
                    user.id,
                    "user.profile_change",
                    f"user:{user.username}",
                    detail={"before": before, "after": change.display_name},
                )
        return principal.model_copy(update={"display_name": change.display_name})

    async def change_password(
        self,
        principal: Principal,
        change: PasswordChange,
        token: str | None,
        address: str,
    ) -> None:
        """The user's own password. The other sessions of the user end; the
        session of ``token`` stays."""
        if principal.via != "session" or token is None:
            raise ForbiddenError("sign in with the browser to change a password")
        self._throttle.check(address, principal.username)
        async with self._database.session() as session, session.begin():
            user = await self._find(session, principal.username)
            valid = self._passwords.verify(user.password_hash, change.current)
            if valid:
                user.password_hash = self._passwords.hash(change.password)
                await self._end_sessions(session, user, keep=Tokens.digest(token))
                await PasswordLinkService.cancel_open(session, user.id)
                AuditLog.add(
                    session, user.id, "user.password_change", f"user:{user.username}"
                )
        if not valid:
            self._throttle.failed(address, principal.username)
            raise InvalidInputError("the current password is wrong")
        self._throttle.succeeded(principal.username)

    # ------------------------------------------------------------ helpers

    @staticmethod
    async def _find(session: AsyncSession, username: str) -> UserRow:
        user = await session.scalar(select(UserRow).where(UserRow.username == username))
        if user is None:
            raise NotFoundError(f"user '{username}' does not exist")
        return user

    @staticmethod
    async def _end_sessions(
        session: AsyncSession, user: UserRow, keep: str = ""
    ) -> None:
        await session.execute(
            delete(SessionRow).where(
                SessionRow.user_id == user.id, SessionRow.token_hash != keep
            )
        )

    @staticmethod
    async def _revoke_keys(session: AsyncSession, user: UserRow) -> int:
        revoked = await session.scalars(
            update(ApiKeyRow)
            .where(ApiKeyRow.user_id == user.id, ApiKeyRow.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
            .returning(ApiKeyRow.id)
        )
        return len(revoked.all())
