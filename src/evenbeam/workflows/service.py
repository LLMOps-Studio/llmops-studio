"""Saved workflows: an edit is a new version, the same workflow is not."""

import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    ProjectRow,
    UserRow,
    WorkflowRow,
    WorkflowVersionRow,
)
from evenbeam.engine import Workflow, WorkflowFile
from evenbeam.errors import ConflictError, NotFoundError
from evenbeam.projects import ProjectScope

from .models import (
    WorkflowCreate,
    WorkflowDetail,
    WorkflowRecord,
    WorkflowSave,
    WorkflowVersionCreated,
    WorkflowVersionDetail,
    WorkflowVersionRecord,
)


class WorkflowStore:
    """Workflows of the project. Writing needs ``run.create``."""

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._scope = ProjectScope(policy)

    async def all(
        self, principal: Principal, project: str | None = None
    ) -> list[WorkflowRecord]:
        """The workflows of ``project``; None or ``*``: of every project
        that the user sees."""
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            rows = await session.execute(
                select(WorkflowRow, ProjectRow.slug)
                .join(ProjectRow, ProjectRow.id == WorkflowRow.project_id)
                .where(
                    WorkflowRow.project_id.in_(ids), WorkflowRow.archived_at.is_(None)
                )
                .order_by(WorkflowRow.name)
            )
            return [
                await self._record(session, workflow, project)
                for workflow, project in rows.tuples()
            ]

    async def get(self, principal: Principal, workflow_id: int) -> WorkflowDetail:
        async with self._database.session() as session:
            workflow, project = await self._open(session, principal, workflow_id)
            record = await self._record(session, workflow, project)
            versions = await session.scalars(
                select(WorkflowVersionRow)
                .where(WorkflowVersionRow.workflow_id == workflow.id)
                .order_by(WorkflowVersionRow.number.desc())
            )
            history = [await self._version_record(session, row) for row in versions]
            return WorkflowDetail(**record.model_dump(), history=history)

    async def version(
        self, principal: Principal, workflow_id: int, number: int
    ) -> WorkflowVersionDetail:
        async with self._database.session() as session:
            await self._open(session, principal, workflow_id)
            row = await self._version(session, workflow_id, number)
            record = await self._version_record(session, row)
        return WorkflowVersionDetail(
            **record.model_dump(),
            workflow=WorkflowFile.loads(row.yaml),
            yaml=row.yaml,
            layout=row.layout,
        )

    async def version_id(self, workflow_id: int, number: int) -> int:
        async with self._database.session() as session:
            return (await self._version(session, workflow_id, number)).id

    async def version_of(self, version_id: int) -> tuple[str, Workflow]:
        """The "name@vN" label and the workflow of a version id."""
        async with self._database.session() as session:
            row = await session.get(WorkflowVersionRow, version_id)
            if row is None:
                raise NotFoundError(f"workflow version {version_id} does not exist")
            workflow = await session.get(WorkflowRow, row.workflow_id)
            return f"{workflow.name}@v{row.number}", WorkflowFile.loads(row.yaml)

    async def create(
        self,
        principal: Principal,
        body: WorkflowCreate,
        project_slug: str | None = None,
    ) -> WorkflowDetail:
        """A new workflow in ``project_slug`` (default: the personal one)."""
        name = body.workflow.name
        async with self._database.session() as session, session.begin():
            project = await self._scope.require(
                session, principal, project_slug, "run.create"
            )
            workflow = WorkflowRow(
                project_id=project.id,
                name=name,
                description=body.description,
                created_by=principal.user_id,
                created_at=datetime.now(UTC),
            )
            session.add(workflow)
            try:
                await session.flush()
            except IntegrityError:
                raise ConflictError(f"a workflow named '{name}' exists") from None
            await self._add_version(session, principal, workflow, body)
            AuditLog.add(
                session,
                principal.user_id,
                "workflow.create",
                f"workflow:{name}",
                project_id=project.id,
            )
            workflow_id = workflow.id
        return await self.get(principal, workflow_id)

    async def add_version(
        self, principal: Principal, workflow_id: int, body: WorkflowSave
    ) -> WorkflowVersionCreated:
        content_hash = self.content_hash(body.workflow)
        async with self._database.session() as session, session.begin():
            workflow, _ = await self._open(session, principal, workflow_id, write=True)
            existing = await session.scalar(
                select(WorkflowVersionRow).where(
                    WorkflowVersionRow.workflow_id == workflow.id,
                    WorkflowVersionRow.content_hash == content_hash,
                )
            )
            if existing is not None:
                record = await self._version_record(session, existing)
                return WorkflowVersionCreated(created=False, **record.model_dump())
            row = await self._add_version(session, principal, workflow, body)
            AuditLog.add(
                session,
                principal.user_id,
                "workflow.version",
                f"workflow:{workflow.name}@{row.number}",
                reason=body.note,
                project_id=workflow.project_id,
            )
            record = await self._version_record(session, row)
            return WorkflowVersionCreated(created=True, **record.model_dump())

    @staticmethod
    def content_hash(workflow: Workflow) -> str:
        text = json.dumps(workflow.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    async def _add_version(
        self,
        session: AsyncSession,
        principal: Principal,
        workflow: WorkflowRow,
        body: WorkflowSave,
    ) -> WorkflowVersionRow:
        number = (
            await session.scalar(
                select(func.max(WorkflowVersionRow.number)).where(
                    WorkflowVersionRow.workflow_id == workflow.id
                )
            )
            or 0
        ) + 1
        row = WorkflowVersionRow(
            workflow_id=workflow.id,
            number=number,
            yaml=WorkflowFile.dumps(body.workflow),
            content_hash=self.content_hash(body.workflow),
            layout=body.layout,
            note=body.note,
            created_by=principal.user_id,
            created_at=datetime.now(UTC),
        )
        session.add(row)
        await session.flush()
        return row

    async def _record(
        self, session: AsyncSession, workflow: WorkflowRow, project: str
    ) -> WorkflowRecord:
        latest = await session.scalar(
            select(WorkflowVersionRow)
            .where(WorkflowVersionRow.workflow_id == workflow.id)
            .order_by(WorkflowVersionRow.number.desc())
            .limit(1)
        )
        if latest is None:
            raise NotFoundError(f"workflow '{workflow.name}' has no version")
        return WorkflowRecord(
            id=workflow.id,
            project=project,
            name=workflow.name,
            description=workflow.description,
            created_at=workflow.created_at,
            latest=await self._version_record(session, latest),
            versions=latest.number,
        )

    @staticmethod
    async def _version_record(
        session: AsyncSession, row: WorkflowVersionRow
    ) -> WorkflowVersionRecord:
        author = await session.get(UserRow, row.created_by) if row.created_by else None
        return WorkflowVersionRecord(
            id=row.id,
            number=row.number,
            content_hash=row.content_hash,
            nodes=len(WorkflowFile.loads(row.yaml).nodes),
            note=row.note,
            created_by=author.username if author else None,
            created_at=row.created_at,
        )

    @staticmethod
    async def _version(
        session: AsyncSession, workflow_id: int, number: int
    ) -> WorkflowVersionRow:
        row = await session.scalar(
            select(WorkflowVersionRow).where(
                WorkflowVersionRow.workflow_id == workflow_id,
                WorkflowVersionRow.number == number,
            )
        )
        if row is None:
            raise NotFoundError(f"workflow {workflow_id} has no version {number}")
        return row

    @staticmethod
    async def _find(session: AsyncSession, workflow_id: int) -> tuple[WorkflowRow, str]:
        row = await session.execute(
            select(WorkflowRow, ProjectRow.slug)
            .join(ProjectRow, ProjectRow.id == WorkflowRow.project_id)
            .where(WorkflowRow.id == workflow_id)
        )
        found = row.tuples().first()
        if found is None:
            raise NotFoundError(f"workflow {workflow_id} does not exist")
        return found

    async def _open(
        self,
        session: AsyncSession,
        principal: Principal,
        workflow_id: int,
        write: bool = False,
    ) -> tuple[WorkflowRow, str]:
        """The workflow and its project slug; 404 when the user does not see
        its project."""
        workflow, slug = await self._find(session, workflow_id)
        project = await session.get(ProjectRow, workflow.project_id)
        try:
            await self._scope.check(
                session,
                principal,
                project,
                "run.create" if write else "run.read",
                write,
            )
        except NotFoundError:
            raise NotFoundError(f"workflow {workflow_id} does not exist") from None
        if write:
            self._scope.check_open(f"workflow '{workflow.name}'", workflow.archived_at)
        return workflow, slug
