"""Reads and changes the operation settings.

The environment gives the first values. A change in the app is in the
database, so studio-core and every worker use it at once, without a restart.
"""

from datetime import UTC, datetime, timedelta

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.config.settings import StudioConfig
from evenbeam.db import Database
from evenbeam.db.tables import AppSettingRow

from .models import OperationChange, OperationSettings


class OperationService:
    PERMISSION = "platform.admin"
    NAME = "operation"

    def __init__(
        self, database: Database, policy: AccessPolicy, config: StudioConfig
    ) -> None:
        self._database = database
        self._policy = policy
        self._first = OperationSettings(
            nightly_hour_utc=config.nightly_hour_utc,
            max_running=config.max_running,
            max_running_per_project=config.max_running_per_project,
            max_age_days=config.nightly_max_age_days,
        )

    async def current(self) -> OperationSettings:
        async with self._database.session() as session:
            row = await session.get(AppSettingRow, self.NAME)
            if row is None:
                return self._first
            return OperationSettings.model_validate(row.value)

    async def is_night(self, now: datetime | None = None) -> bool:
        """True in the hour of the nightly check; the scheduler asks hourly."""
        settings = await self.current()
        hour = (now or datetime.now(UTC)).hour
        return settings.nightly_on and hour == settings.nightly_hour_utc

    async def nightly_on(self) -> bool:
        return (await self.current()).nightly_on

    async def is_morning(self, now: datetime | None = None) -> bool:
        """True in the hour of the morning message."""
        settings = await self.current()
        return (now or datetime.now(UTC)).hour == settings.morning_hour_utc

    async def proof_for(self) -> timedelta:
        """How long a live version counts as checked. Without the nightly
        check only a gate renews it, so the longer time applies."""
        settings = await self.current()
        proof = timedelta(hours=settings.proof_hours)
        if settings.nightly_on:
            return proof
        return max(proof, timedelta(days=settings.max_age_days))

    async def max_age(self) -> timedelta:
        return timedelta(days=(await self.current()).max_age_days)

    async def public_url(self) -> str:
        return (await self.current()).public_url

    async def limits(self) -> tuple[int, int]:
        """The limits of the run queue: in total and for one project."""
        settings = await self.current()
        return settings.max_running, settings.max_running_per_project

    async def get(self, principal: Principal) -> OperationSettings:
        self._policy.require(principal, self.PERMISSION)
        return await self.current()

    async def set(
        self, principal: Principal, change: OperationChange
    ) -> OperationSettings:
        """Audit: operation.settings."""
        self._policy.require(principal, self.PERMISSION)
        before = await self.current()
        after = OperationSettings(**change.model_dump(exclude={"reason"}))
        async with self._database.session() as session, session.begin():
            row = await session.get(AppSettingRow, self.NAME)
            if row is None:
                row = AppSettingRow(name=self.NAME)
                session.add(row)
            row.value = after.model_dump()
            row.updated_by = principal.user_id
            row.updated_at = datetime.now(UTC)
            AuditLog.add(
                session,
                principal.user_id,
                "operation.settings",
                "platform:operation",
                reason=change.reason,
                detail={"before": before.model_dump(), "after": after.model_dump()},
            )
        return after
