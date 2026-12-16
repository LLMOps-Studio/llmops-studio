"""Notes: every member of a project reads them; a reviewer or more writes
them. A note never changes; it stays when its author leaves."""

from datetime import UTC, datetime
from typing import ClassVar

from sqlalchemy import select

from llmops_studio.audit import AuditLog
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import NoteRow, UserRow
from llmops_studio.projects import ProjectScope

from .models import NoteCreate, NoteRecord, NoteTarget


class NoteService:
    READ: ClassVar[str] = "agent.read"
    WRITE: ClassVar[str] = "note.write"

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._scope = ProjectScope(policy)

    async def list(
        self,
        principal: Principal,
        project: str | None,
        target_kind: NoteTarget | None = None,
        target: str | None = None,
    ) -> list[NoteRecord]:
        """The notes of the project, oldest first."""
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, self.READ, write=False
            )
            query = (
                select(NoteRow, UserRow.username)
                .outerjoin(UserRow, UserRow.id == NoteRow.author_id)
                .where(NoteRow.project_id == row.id)
                .order_by(NoteRow.id)
            )
            if target_kind is not None:
                query = query.where(NoteRow.target_kind == target_kind.value)
            if target is not None:
                query = query.where(NoteRow.target == target)
            rows = await session.execute(query)
            return [self._record(note, author, row.slug) for note, author in rows]

    async def add(
        self, principal: Principal, project: str | None, body: NoteCreate
    ) -> NoteRecord:
        async with self._database.session() as session, session.begin():
            row = await self._scope.require(session, principal, project, self.WRITE)
            note = NoteRow(
                project_id=row.id,
                target_kind=body.target_kind.value,
                target=body.target,
                author_id=principal.user_id,
                body=body.body,
                created_at=datetime.now(UTC),
            )
            session.add(note)
            await session.flush()
            AuditLog.add(
                session,
                principal.user_id,
                "note.create",
                f"{body.target_kind.value}:{body.target}",
                detail={"note": note.id},
                project_id=row.id,
            )
            return self._record(note, principal.username, row.slug)

    @staticmethod
    def _record(note: NoteRow, author: str | None, project: str) -> NoteRecord:
        return NoteRecord(
            id=note.id,
            project=project,
            target_kind=NoteTarget(note.target_kind),
            target=note.target,
            author=author,
            body=note.body,
            created_at=note.created_at,
        )
