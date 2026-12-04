"""Starts workflow runs and keeps their records."""

import asyncio
import logging
import uuid

from llmops_studio.engine import (
    FanOutObserver,
    NodeCatalog,
    RunEvent,
    RunResult,
    RunStatus,
    ValidationIssue,
    Workflow,
    WorkflowExecutor,
    WorkflowValidator,
)
from llmops_studio.errors import InvalidWorkflowError

from .events import BrokerObserver, RunEventBroker
from .finisher import RunFinisher
from .models import RunAccepted, RunRecord, RunRequest, RunSummary
from .recorder import RunRecorder
from .store import RunStore

logger = logging.getLogger(__name__)


class RunService:
    """Validates a workflow, records the run and executes it in the background.

    The run executes in a task of this process. The Celery worker replaces
    this task later in phase B; the API and the records stay the same.
    """

    def __init__(
        self,
        catalog: NodeCatalog,
        store: RunStore,
        broker: RunEventBroker,
    ) -> None:
        self._catalog = catalog
        self._store = store
        self._broker = broker
        self._validator = WorkflowValidator(catalog)
        # The recorder comes first: the database has each state before
        # subscribers hear of it.
        self._observer = FanOutObserver([RunRecorder(store), BrokerObserver(broker)])
        self._tasks: set[asyncio.Task[None]] = set()
        self._finishers: list[RunFinisher] = []

    def add_finisher(self, finisher: RunFinisher) -> None:
        self._finishers.append(finisher)

    def validate(self, workflow: Workflow) -> list[ValidationIssue]:
        return self._validator.validate(workflow)

    async def start(self, request: RunRequest) -> RunAccepted:
        run_id = await self.prepare(request)
        self.launch(run_id, request)
        return RunAccepted(run_id=run_id, status=RunStatus.RUNNING)

    async def prepare(self, request: RunRequest) -> str:
        """Validate the workflow and record the run; it does not start yet."""
        issues = self.validate(request.workflow)
        if issues:
            raise InvalidWorkflowError(
                f"workflow '{request.workflow.name}' has {len(issues)} problem(s)",
                [issue.model_dump() for issue in issues],
            )
        run_id = uuid.uuid4().hex
        await self._store.create(run_id, request.workflow, request.params)
        return run_id

    def launch(self, run_id: str, request: RunRequest) -> None:
        task = asyncio.create_task(
            self._execute(run_id, request.workflow, request.params)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def get(self, run_id: str) -> RunRecord:
        return await self._store.get(run_id)

    async def list(self, limit: int = 50) -> list[RunSummary]:
        return await self._store.list(limit)

    async def wait_idle(self) -> None:
        """Wait until every started run has finished."""
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await self.wait_idle()

    async def _execute(self, run_id: str, workflow: Workflow, params: dict) -> None:
        executor = WorkflowExecutor(self._catalog, self._observer)
        status = RunStatus.FAILED
        result = None
        try:
            result = await executor.execute(workflow, run_id=run_id, params=params)
            await self._store.save_result(result)
            status = result.status
        except asyncio.CancelledError:
            await self._store.mark_failed(run_id, "cancelled: studio-core stopped")
            raise
        except Exception as error:
            logger.exception("run %s stopped", run_id)
            await self._store.mark_failed(run_id, f"{type(error).__name__}: {error}")
        finally:
            await self._finish(run_id, result)
            await self._broker.publish(
                RunEvent(run_id=run_id, kind="run_finished", status=status.value)
            )

    async def _finish(self, run_id: str, result: RunResult | None) -> None:
        for finisher in self._finishers:
            try:
                await finisher.finished(run_id, result)
            except Exception:
                logger.exception("finisher of run %s failed", run_id)
