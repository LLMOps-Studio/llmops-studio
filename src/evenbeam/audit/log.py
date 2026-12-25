"""Writes and reads the audit log."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.db import Database
from evenbeam.db.tables import AuditRow, UserRow

from .models import AuditEntry


class AuditLog:
    def __init__(self, database: Database) -> None:
        self._database = database

    @staticmethod
    def add(
        session: AsyncSession,
        actor_id: int | None,
        action: str,
        target: str,
        reason: str = "",
        detail: dict[str, Any] | None = None,
        project_id: int | None = None,
    ) -> None:
        """Add an entry in the caller's transaction, so the change and its
        audit entry are written together or not at all. ``project_id``: the
        project of the change, for the project's activity."""
        session.add(
            AuditRow(
                at=datetime.now(UTC),
                actor_id=actor_id,
                action=action,
                target=target,
                reason=reason,
                detail=detail or {},
                project_id=project_id,
            )
        )

    async def record(
        self,
        actor_id: int | None,
        action: str,
        target: str,
        reason: str = "",
        detail: dict[str, Any] | None = None,
        project_id: int | None = None,
    ) -> None:
        async with self._database.session() as session, session.begin():
            self.add(session, actor_id, action, target, reason, detail, project_id)

    async def list(
        self,
        limit: int = 100,
        action: str | None = None,
        project_id: int | None = None,
        actor: str | None = None,
        kind: str | None = None,
        before: int | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[AuditEntry]:
        """Newest first. ``kind``: the first part of the action (``gate``,
        ``version``, ``asset`` ...); ``before``: entries older than this id;
        ``since`` and ``until``: the time, without ``until`` itself."""
        query = (
            select(AuditRow, UserRow.username)
            .outerjoin(UserRow, AuditRow.actor_id == UserRow.id)
            .order_by(AuditRow.id.desc())
            .limit(limit)
        )
        if action:
            query = query.where(AuditRow.action == action)
        if project_id is not None:
            query = query.where(AuditRow.project_id == project_id)
        if actor:
            query = query.where(UserRow.username == actor)
        if kind:
            query = query.where(AuditRow.action.startswith(f"{kind}."))
        if before is not None:
            query = query.where(AuditRow.id < before)
        if since is not None:
            query = query.where(AuditRow.at >= since)
        if until is not None:
            query = query.where(AuditRow.at < until)
        async with self._database.session() as session:
            rows = await session.execute(query)
            return [
                AuditEntry(
                    id=row.id,
                    at=row.at,
                    actor=username,
                    action=row.action,
                    target=row.target,
                    reason=row.reason,
                    detail=row.detail,
                )
                for row, username in rows
            ]
