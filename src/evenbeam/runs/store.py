"""Reads and writes runs in the database."""

from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.db import Database, NodeRunRow, RunRow
from evenbeam.db.tables import (
    AssetRow,
    AssetVersionRow,
    GateRunRow,
    ProjectRow,
    WorkflowRow,
    WorkflowVersionRow,
)
from evenbeam.engine import (
    NodeRunStatus,
    RunEvent,
    RunResult,
    RunStatus,
    Workflow,
)
from evenbeam.errors import RunNotFoundError

from .answers import AnswerStore
from .models import NodeRunRecord, QueuedRunRow, RunPage, RunRecord, RunSummary


class RunStore:
    # Node outputs may hold Pydantic models or other values that the JSON
    # column cannot store as they are.
    _JSON = TypeAdapter(dict[str, Any])

    def __init__(self, database: Database) -> None:
        self._database = database

    @property
    def database(self) -> Database:
        return self._database

    async def create(
        self,
        run_id: str,
        workflow: Workflow,
        params: dict[str, Any],
        project_id: int,
        workflow_version_id: int | None = None,
        continue_from: str | None = None,
        file_print: str | None = None,
    ) -> None:
        """Insert the run and one pending row per node."""
        async with self._database.session() as session, session.begin():
            session.add(
                RunRow(
                    id=run_id,
                    workflow_name=workflow.name,
                    workflow=workflow.model_dump(mode="json"),
                    params=params,
                    status=RunStatus.QUEUED.value,
                    created_at=datetime.now(UTC),
                    workflow_version_id=workflow_version_id,
                    project_id=project_id,
                    continue_from=continue_from,
                    file_print=file_print,
                    nodes=[
                        NodeRunRow(
                            node_id=node.id,
                            node_type=node.type,
                            status=NodeRunStatus.PENDING.value,
                        )
                        for node in workflow.nodes
                    ],
                )
            )

    async def apply_event(self, event: RunEvent) -> None:
        """Keep node status current while the run is in progress."""
        if event.node_id is None:
            return
        async with self._database.session() as session, session.begin():
            row = await self._node_row(session, event.run_id, event.node_id)
            if row.status == NodeRunStatus.SKIPPED.value:
                return  # a late event of a stopped run
            row.status = event.status
            if event.kind == "node_started":
                row.started_at = event.at
            elif event.kind == "node_finished":
                row.finished_at = event.at
                row.attempts = event.detail.get("attempts", row.attempts)

    async def save_result(
        self, result: RunResult, launch: datetime | None = None
    ) -> bool:
        """Write the final state of every node, with outputs and errors.

        False when the run is no longer running: the reaper closed it
        because its heartbeat stopped. The late result is dropped, so the
        run and its gate verdict stay as the reaper left them.
        """
        async with self._database.session() as session, session.begin():
            run = await session.get(RunRow, result.run_id)
            if run is None:
                raise RunNotFoundError(result.run_id)
            if not self._is_of(run, launch):
                return False
            run.status = result.status.value
            run.finished_at = datetime.now(UTC)
            for row in run.nodes:
                node = result.nodes[row.node_id]
                row.status = node.status.value
                row.attempts = node.attempts
                row.started_at = node.started_at
                row.finished_at = node.finished_at
                row.outputs = (
                    self._JSON.dump_python(node.outputs, mode="json")
                    if node.outputs
                    else None
                )
                row.error_type = node.error.type if node.error else None
                row.error_message = node.error.message if node.error else None
            if result.status is RunStatus.SUCCEEDED:
                await AnswerStore.forget(session, result.run_id)
        return True

    @staticmethod
    def _is_of(run: RunRow, launch: datetime | None) -> bool:
        """The run is running, and in the launch that asks (None: any)."""
        return run.status == RunStatus.RUNNING.value and launch in (
            None,
            run.launched_at,
        )

    async def mark_failed(
        self, run_id: str, message: str, launch: datetime | None = None
    ) -> bool:
        """For a run that stopped outside the engine (a worker crash).

        False when the run had already ended: nothing changes then.
        """
        async with self._database.session() as session, session.begin():
            run = await session.get(RunRow, run_id)
            if run is None:
                raise RunNotFoundError(run_id)
            if not self._is_of(run, launch):
                return False
            run.status = RunStatus.FAILED.value
            run.finished_at = datetime.now(UTC)
            run.error = message
            return True

    async def mark_stopped(self, run_id: str, message: str) -> bool:
        """For a queued, running or paused run that a person stops. False when the
        run had already ended: nothing changes then."""
        now = datetime.now(UTC)
        async with self._database.session() as session, session.begin():
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.id == run_id,
                    RunRow.status.in_(
                        [
                            RunStatus.QUEUED.value,
                            RunStatus.RUNNING.value,
                            RunStatus.PAUSED.value,
                        ]
                    ),
                )
                .values(status=RunStatus.STOPPED.value, finished_at=now, error=message)
                .returning(RunRow.id)
            )
            if result.scalar_one_or_none() is None:
                return False
            await session.execute(
                update(NodeRunRow)
                .where(
                    NodeRunRow.run_id == run_id,
                    NodeRunRow.status.in_(
                        [NodeRunStatus.PENDING.value, NodeRunStatus.RUNNING.value]
                    ),
                )
                .values(status=NodeRunStatus.SKIPPED.value, finished_at=now)
            )
            return True

    async def mark_paused(self, run_id: str) -> bool:
        """Hold a queued or running run. It keeps its id and its answers,
        and gives its place free. False: it does not run."""
        async with self._database.session() as session, session.begin():
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.id == run_id,
                    RunRow.status.in_(
                        [RunStatus.QUEUED.value, RunStatus.RUNNING.value]
                    ),
                )
                .values(status=RunStatus.PAUSED.value)
                .returning(RunRow.id)
            )
            if result.scalar_one_or_none() is None:
                return False
            await session.execute(
                update(NodeRunRow)
                .where(
                    NodeRunRow.run_id == run_id,
                    NodeRunRow.status == NodeRunStatus.RUNNING.value,
                )
                .values(status=NodeRunStatus.PENDING.value, started_at=None)
            )
            return True

    async def mark_resumed(self, run_id: str) -> bool:
        """Put a paused run back in the queue. The nodes start again; a node
        that asks a model finds its answers. False: it is not paused."""
        async with self._database.session() as session, session.begin():
            result = await session.execute(
                update(RunRow)
                .where(RunRow.id == run_id, RunRow.status == RunStatus.PAUSED.value)
                .values(
                    status=RunStatus.QUEUED.value, launched_at=None, heartbeat_at=None
                )
                .returning(RunRow.id)
            )
            if result.scalar_one_or_none() is None:
                return False
            await session.execute(
                update(NodeRunRow)
                .where(NodeRunRow.run_id == run_id)
                .values(
                    status=NodeRunStatus.PENDING.value,
                    started_at=None,
                    finished_at=None,
                )
            )
            return True

    async def take(self, run_id: str) -> datetime | None:
        """The executor takes the run that it got: the time of this launch.
        None: the run does not wait for an executor (any more)."""
        async with self._database.session() as session, session.begin():
            return (
                await session.execute(
                    update(RunRow)
                    .where(
                        RunRow.id == run_id,
                        RunRow.status == RunStatus.RUNNING.value,
                        RunRow.heartbeat_at.is_(None),
                    )
                    .values(heartbeat_at=datetime.now(UTC))
                    .returning(RunRow.launched_at)
                )
            ).scalar_one_or_none()

    async def is_running(self, run_id: str, launch: datetime) -> bool:
        """True while the run is in the same launch: after a pause and a
        resume, another executor has it."""
        async with self._database.session() as session:
            run = await session.get(RunRow, run_id)
            return run is not None and self._is_of(run, launch)

    async def beat(self, run_id: str, launch: datetime) -> None:
        async with self._database.session() as session, session.begin():
            await session.execute(
                update(RunRow)
                .where(
                    RunRow.id == run_id,
                    RunRow.status == RunStatus.RUNNING.value,
                    RunRow.launched_at == launch,
                )
                .values(heartbeat_at=datetime.now(UTC))
            )

    async def stale(self, silent_for: timedelta, waiting_for: timedelta) -> list[str]:
        """Running runs whose executor is gone.

        A run that started has heartbeats: stale when the last one is older
        than ``silent_for``. A run in the queue has none yet; it is stale
        only after ``waiting_for``, as a busy queue is not an error.
        """
        now = datetime.now(UTC)
        async with self._database.session() as session:
            rows = await session.scalars(
                select(RunRow.id).where(
                    RunRow.status == RunStatus.RUNNING.value,
                    or_(
                        and_(
                            RunRow.heartbeat_at.is_not(None),
                            RunRow.heartbeat_at < now - silent_for,
                        ),
                        and_(
                            RunRow.heartbeat_at.is_(None),
                            func.coalesce(RunRow.launched_at, RunRow.created_at)
                            < now - waiting_for,
                        ),
                    ),
                )
            )
            return list(rows)

    async def queue(self) -> list[QueuedRunRow]:
        """The queued runs, oldest first."""
        async with self._database.session() as session:
            rows = await session.execute(
                select(
                    RunRow.id,
                    RunRow.project_id,
                    RunRow.workflow_name,
                    RunRow.created_at,
                )
                .where(RunRow.status == RunStatus.QUEUED.value)
                .order_by(RunRow.created_at, RunRow.id)
            )
            return [
                QueuedRunRow(
                    run_id=run_id,
                    project_id=project_id,
                    workflow=workflow,
                    created_at=created_at,
                )
                for run_id, project_id, workflow, created_at in rows.tuples()
            ]

    async def running_per_project(self) -> dict[int, int]:
        """The number of running runs of each project."""
        async with self._database.session() as session:
            rows = await session.execute(
                select(RunRow.project_id, func.count())
                .where(RunRow.status == RunStatus.RUNNING.value)
                .group_by(RunRow.project_id)
            )
            return dict(rows.tuples().all())

    async def project_slugs(self, ids: set[int]) -> dict[int, str]:
        async with self._database.session() as session:
            rows = await session.execute(
                select(ProjectRow.id, ProjectRow.slug).where(ProjectRow.id.in_(ids))
            )
            return dict(rows.tuples().all())

    async def claim(self, run_id: str) -> bool:
        """Move a queued run to running. False: another process took it."""
        async with self._database.session() as session, session.begin():
            result = await session.execute(
                update(RunRow)
                .where(RunRow.id == run_id, RunRow.status == RunStatus.QUEUED.value)
                .values(status=RunStatus.RUNNING.value, launched_at=datetime.now(UTC))
            )
            return result.rowcount == 1

    async def unfinished(self) -> list[str]:
        async with self._database.session() as session:
            rows = await session.scalars(
                select(RunRow.id).where(RunRow.status == RunStatus.RUNNING.value)
            )
            return list(rows)

    async def counts(self) -> tuple[int, int]:
        """Runs as (waiting, started): a queued run, and a running run that
        no executor has started yet (no heartbeat), wait."""
        async with self._database.session() as session:
            rows = await session.execute(
                select(RunRow.status, RunRow.heartbeat_at.is_(None), func.count())
                .where(
                    RunRow.status.in_([RunStatus.QUEUED.value, RunStatus.RUNNING.value])
                )
                .group_by(RunRow.status, RunRow.heartbeat_at.is_(None))
            )
            waiting = started = 0
            for status, no_heartbeat, count in rows.tuples():
                if status == RunStatus.QUEUED.value or no_heartbeat:
                    waiting += count
                else:
                    started += count
        return waiting, started

    async def get(self, run_id: str) -> RunRecord:
        async with self._database.session() as session:
            run = await session.get(RunRow, run_id)
            if run is None:
                raise RunNotFoundError(run_id)
            record = self._record(run)
            if record.status is not RunStatus.SUCCEEDED:
                await AnswerStore.progress(session, run_id, record.nodes)
            if record.status in (RunStatus.FAILED, RunStatus.STOPPED):
                record.can_continue = await AnswerStore.kept(
                    session, run_id
                ) and not await self._of_gate(session, run_id)
            record.project = await session.scalar(
                select(ProjectRow.slug).where(ProjectRow.id == run.project_id)
            )
            if run.workflow_version_id is not None:
                version = await session.get(WorkflowVersionRow, run.workflow_version_id)
                if version is not None:
                    saved = await session.get(WorkflowRow, version.workflow_id)
                    record.workflow_id = saved.id
                    record.workflow_version = f"{saved.name}@v{version.number}"
            return record

    async def list(
        self,
        limit: int = 50,
        workflow_id: int | None = None,
        project_ids: list[int] | None = None,
        offset: int = 0,
    ) -> RunPage:
        """The newest runs; ``project_ids`` None: of every project."""
        async with self._database.session() as session:
            query = (
                select(
                    RunRow,
                    WorkflowVersionRow.number,
                    WorkflowRow.id,
                    WorkflowRow.name,
                    ProjectRow.slug,
                )
                .join(ProjectRow, ProjectRow.id == RunRow.project_id)
                .outerjoin(
                    WorkflowVersionRow,
                    WorkflowVersionRow.id == RunRow.workflow_version_id,
                )
                .outerjoin(
                    WorkflowRow, WorkflowRow.id == WorkflowVersionRow.workflow_id
                )
            )
            if workflow_id is not None:
                query = query.where(WorkflowRow.id == workflow_id)
            if project_ids is not None:
                query = query.where(RunRow.project_id.in_(project_ids))
            total = await session.scalar(
                select(func.count()).select_from(
                    query.with_only_columns(RunRow.id).subquery()
                )
            )
            rows = await session.execute(
                query.order_by(RunRow.created_at.desc(), RunRow.id)
                .offset(offset)
                .limit(limit)
            )
            runs = [
                self._summary(row, number, saved_id, saved_name, project)
                for row, number, saved_id, saved_name, project in rows.tuples()
            ]
            return RunPage(runs=runs, total=total or 0)

    async def workflow_project(self, version_id: int) -> str | None:
        """The project slug of a saved workflow version."""
        async with self._database.session() as session:
            return await session.scalar(
                select(ProjectRow.slug)
                .join(WorkflowRow, WorkflowRow.project_id == ProjectRow.id)
                .join(
                    WorkflowVersionRow, WorkflowVersionRow.workflow_id == WorkflowRow.id
                )
                .where(WorkflowVersionRow.id == version_id)
            )

    async def project_of(self, session: AsyncSession, run_id: str) -> ProjectRow:
        project = await session.scalar(
            select(ProjectRow)
            .join(RunRow, RunRow.project_id == ProjectRow.id)
            .where(RunRow.id == run_id)
        )
        if project is None:
            raise RunNotFoundError(run_id)
        return project

    async def foreign_files(self, project_id: int, sha256s: set[str]) -> "list[str]":
        """The files of ``sha256s`` that no asset of the project has."""
        if not sha256s:
            return []
        async with self._database.session() as session:
            own = set(
                await session.scalars(
                    select(AssetVersionRow.sha256)
                    .join(AssetRow, AssetRow.id == AssetVersionRow.asset_id)
                    .where(
                        AssetRow.project_id == project_id,
                        AssetVersionRow.sha256.in_(sha256s),
                    )
                )
            )
        return sorted(sha256s - own)

    async def version_of(self, run_id: str) -> int | None:
        """The saved workflow version that the run started from."""
        async with self._database.session() as session:
            return await session.scalar(
                select(RunRow.workflow_version_id).where(RunRow.id == run_id)
            )

    async def file_print(self, run_id: str) -> str | None:
        """The hash of the files that the run names by path."""
        async with self._database.session() as session:
            return await session.scalar(
                select(RunRow.file_print).where(RunRow.id == run_id)
            )

    async def version_hash(self, version_id: int) -> str | None:
        """The content hash of a saved workflow version; None if it is gone."""
        async with self._database.session() as session:
            version = await session.get(WorkflowVersionRow, version_id)
            return version.content_hash if version else None

    @staticmethod
    def _summary(
        row: RunRow,
        number: int | None,
        workflow_id: int | None,
        workflow_name: str | None,
        project: str | None = None,
    ) -> RunSummary:
        return RunSummary(
            id=row.id,
            project=project,
            workflow_name=row.workflow_name,
            status=RunStatus(row.status),
            created_at=row.created_at,
            finished_at=row.finished_at,
            workflow_id=workflow_id,
            workflow_version=f"{workflow_name}@v{number}" if number else None,
        )

    @staticmethod
    async def _of_gate(session: AsyncSession, run_id: str) -> bool:
        found = await session.scalar(
            select(GateRunRow.id).where(GateRunRow.run_id == run_id).limit(1)
        )
        return found is not None

    @staticmethod
    async def _node_row(session: AsyncSession, run_id: str, node_id: str) -> NodeRunRow:
        row = await session.scalar(
            select(NodeRunRow).where(
                NodeRunRow.run_id == run_id, NodeRunRow.node_id == node_id
            )
        )
        if row is None:
            raise RunNotFoundError(run_id)
        return row

    @staticmethod
    def _record(run: RunRow) -> RunRecord:
        return RunRecord(
            id=run.id,
            workflow_name=run.workflow_name,
            status=RunStatus(run.status),
            created_at=run.created_at,
            finished_at=run.finished_at,
            error=run.error,
            workflow=Workflow.model_validate(run.workflow),
            params=run.params,
            nodes=[
                NodeRunRecord(
                    node_id=row.node_id,
                    node_type=row.node_type,
                    status=NodeRunStatus(row.status),
                    attempts=row.attempts,
                    started_at=row.started_at,
                    finished_at=row.finished_at,
                    duration_s=(
                        (row.finished_at - row.started_at).total_seconds()
                        if row.started_at and row.finished_at
                        else None
                    ),
                    outputs=row.outputs,
                    error_type=row.error_type,
                    error_message=row.error_message,
                    total=row.total,
                )
                for row in run.nodes
            ],
        )
