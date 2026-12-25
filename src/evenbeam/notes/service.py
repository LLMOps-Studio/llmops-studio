"""Notes: every member of a project reads them; a reviewer or more writes
them. The author changes or deletes an own note; a lead can delete every
note. A note stays when its author leaves."""

import builtins
from datetime import UTC, datetime
from typing import ClassVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import NoteRow, ProjectRow, UserRow
from evenbeam.errors import ForbiddenError, NotFoundError
from evenbeam.projects import ProjectScope

from .models import NoteChange, NoteCreate, NoteRecord, NoteTarget


class NoteService:
    READ: ClassVar[str] = "agent.read"
    WRITE: ClassVar[str] = "note.write"
    # A lead: also deletes the notes of others.
    MODERATE: ClassVar[str] = "agent.update"

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._scope = ProjectScope(policy)

    async def list(
        self,
        principal: Principal,
        project: str | None,
        target_kind: NoteTarget | None = None,
        target: str | None = None,
        open_only: bool = False,
    ) -> list[NoteRecord]:
        """The notes of the project (``*``: of every project that the user
        reads), oldest first. ``open_only``: those that need an answer."""
        async with self._database.session() as session:
            if project == ProjectScope.ALL:
                ids = await self._scope.ids(session, principal, project)
            else:
                row = await self._scope.require(
                    session, principal, project, self.READ, write=False
                )
                ids = [row.id]
            query = (
                select(NoteRow, ProjectRow)
                .join(ProjectRow, ProjectRow.id == NoteRow.project_id)
                .where(NoteRow.project_id.in_(ids), NoteRow.deleted_at.is_(None))
                .order_by(NoteRow.id)
            )
            if target_kind is not None:
                query = query.where(NoteRow.target_kind == target_kind.value)
            if target is not None:
                query = query.where(NoteRow.target == target)
            if open_only:
                query = query.where(
                    NoteRow.needs_answer.is_(True), NoteRow.solved_at.is_(None)
                )
            rows = (await session.execute(query)).tuples().all()
            return [
                await self._record(session, principal, note, owner)
                for note, owner in rows
            ]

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
                needs_answer=body.needs_answer,
            )
            session.add(note)
            await session.flush()
            self._audit(session, principal, note, "create")
            return await self._record(session, principal, note, row)

    async def change(
        self, principal: Principal, note_id: int, change: NoteChange
    ) -> NoteRecord:
        """Only the author: nobody else puts words in their mouth."""
        async with self._database.session() as session, session.begin():
            note, project = await self._open(session, principal, note_id)
            if note.author_id != principal.user_id:
                raise ForbiddenError("only the author can change a note")
            if change.body is not None and change.body != note.body:
                note.body = change.body
                note.edited_at = datetime.now(UTC)
            if change.needs_answer is not None:
                note.needs_answer = change.needs_answer
                if not change.needs_answer:
                    note.solved_by = note.solved_at = None
            self._audit(session, principal, note, "update")
            return await self._record(session, principal, note, project)

    async def solve(
        self, principal: Principal, note_id: int, solved: bool
    ) -> NoteRecord:
        """Everybody who may write notes can close or open a question."""
        async with self._database.session() as session, session.begin():
            note, project = await self._open(session, principal, note_id)
            note.solved_by = principal.user_id if solved else None
            note.solved_at = datetime.now(UTC) if solved else None
            self._audit(session, principal, note, "solve" if solved else "reopen")
            return await self._record(session, principal, note, project)

    async def remove(self, principal: Principal, note_id: int) -> None:
        async with self._database.session() as session, session.begin():
            note, project = await self._open(session, principal, note_id)
            if not await self._can_delete(session, principal, note, project):
                raise ForbiddenError("only the author or a lead can delete a note")
            self._audit(session, principal, note, "delete")
            note.deleted_at = datetime.now(UTC)

    # ----------------------------------------------------------- helpers

    async def _open(
        self, session: AsyncSession, principal: Principal, note_id: int
    ) -> tuple[NoteRow, ProjectRow]:
        note = await session.get(NoteRow, note_id)
        project = await session.get(ProjectRow, note.project_id) if note else None
        team = await self._scope.team_of(session, project) if project else None
        if (
            note is None
            or note.deleted_at is not None
            or project is None
            or not self._scope.sees(principal, project, team)
        ):
            raise NotFoundError(f"note {note_id} does not exist")
        await self._scope.check(session, principal, project, self.WRITE, write=True)
        return note, project

    async def _can_delete(
        self,
        session: AsyncSession,
        principal: Principal,
        note: NoteRow,
        project: ProjectRow,
    ) -> bool:
        team = await self._scope.team_of(session, project)
        own = note.author_id == principal.user_id
        return self._scope.allows(
            principal, project, team, self.WRITE if own else self.MODERATE
        )

    @staticmethod
    def _audit(
        session: AsyncSession, principal: Principal, note: NoteRow, action: str
    ) -> None:
        AuditLog.add(
            session,
            principal.user_id,
            f"note.{action}",
            f"{note.target_kind}:{note.target}",
            detail={"note": note.id},
            project_id=note.project_id,
        )

    async def _record(
        self,
        session: AsyncSession,
        principal: Principal,
        note: NoteRow,
        project: ProjectRow,
    ) -> NoteRecord:
        names: builtins.list[str | None] = []
        for user_id in (note.author_id, note.solved_by):
            user = await session.get(UserRow, user_id) if user_id else None
            names.append(user.username if user else None)
        open_project = project.archived_at is None
        may_delete = await self._can_delete(session, principal, note, project)
        return NoteRecord(
            id=note.id,
            project=project.slug,
            target_kind=NoteTarget(note.target_kind),
            target=note.target,
            author=names[0],
            body=note.body,
            created_at=note.created_at,
            edited_at=note.edited_at,
            needs_answer=note.needs_answer,
            solved_by=names[1],
            solved_at=note.solved_at,
            can_edit=open_project
            and may_delete
            and note.author_id == principal.user_id,
            can_delete=open_project and may_delete,
        )
