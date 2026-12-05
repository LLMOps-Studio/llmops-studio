"""Writes and reads the audit log."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.db import Database
from llmops_studio.db.tables import AuditRow, UserRow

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
    ) -> None:
        """Add an entry in the caller's transaction, so the change and its
        audit entry are written together or not at all."""
        session.add(
            AuditRow(
                at=datetime.now(UTC),
                actor_id=actor_id,
                action=action,
                target=target,
                reason=reason,
                detail=detail or {},
            )
        )

    async def record(
        self,
        actor_id: int | None,
        action: str,
        target: str,
        reason: str = "",
        detail: dict[str, Any] | None = None,
    ) -> None:
        async with self._database.session() as session, session.begin():
            self.add(session, actor_id, action, target, reason, detail)

    async def list(
        self, limit: int = 100, action: str | None = None
    ) -> list[AuditEntry]:
        query = (
            select(AuditRow, UserRow.username)
            .outerjoin(UserRow, AuditRow.actor_id == UserRow.id)
            .order_by(AuditRow.id.desc())
            .limit(limit)
        )
        if action:
            query = query.where(AuditRow.action == action)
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
