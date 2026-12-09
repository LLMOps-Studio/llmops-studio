"""Starts workflow runs and keeps their records."""

import uuid

from llmops_studio.engine import (
    NodeCatalog,
    RunStatus,
    ValidationIssue,
    Workflow,
    WorkflowValidator,
)
from llmops_studio.errors import InvalidInputError, InvalidWorkflowError
from llmops_studio.workflows import WorkflowStore

from .compare import RunComparer
from .launcher import RunLauncher
from .models import (
    RunAccepted,
    RunComparison,
    RunRecord,
    RunRequest,
    RunSummary,
    VersionSpecDraft,
)
from .spec_draft import VersionSpecDrafter
from .store import RunStore


class RunService:
    """Validates a workflow, records the run and hands it to the launcher."""

    def __init__(
        self, catalog: NodeCatalog, store: RunStore, launcher: RunLauncher
    ) -> None:
        self._store = store
        self._launcher = launcher
        self._validator = WorkflowValidator(catalog)

    def validate(self, workflow: Workflow) -> list[ValidationIssue]:
        return self._validator.validate(workflow)

    async def start(self, request: RunRequest) -> RunAccepted:
        run_id = await self.prepare(request)
        self.launch(run_id)
        return RunAccepted(run_id=run_id, status=RunStatus.RUNNING)

    async def prepare(self, request: RunRequest) -> str:
        """Validate the workflow and record the run; it does not start yet."""
        issues = self.validate(request.workflow)
        if issues:
            raise InvalidWorkflowError(
                f"workflow '{request.workflow.name}' has {len(issues)} problem(s)",
                [issue.model_dump() for issue in issues],
            )
        if request.workflow_version_id is not None:
            saved = await self._store.version_hash(request.workflow_version_id)
            if saved != WorkflowStore.content_hash(request.workflow):
                raise InvalidInputError(
                    f"the workflow is not saved workflow version "
                    f"{request.workflow_version_id}; save it first"
                )
        run_id = uuid.uuid4().hex
        await self._store.create(
            run_id, request.workflow, request.params, request.workflow_version_id
        )
        return run_id

    def launch(self, run_id: str) -> None:
        self._launcher.launch(run_id)

    async def get(self, run_id: str) -> RunRecord:
        return await self._store.get(run_id)

    async def list(
        self, limit: int = 50, workflow_id: int | None = None
    ) -> list[RunSummary]:
        return await self._store.list(limit, workflow_id)

    async def compare(self, a: str, b: str) -> RunComparison:
        return RunComparer().compare(await self._store.get(a), await self._store.get(b))

    async def version_spec(self, run_id: str) -> VersionSpecDraft:
        return VersionSpecDrafter().draft(await self._store.get(run_id))

    async def wait_idle(self) -> None:
        """Wait until every run of this process has finished."""
        await self._launcher.wait_idle()

    async def stop(self) -> None:
        await self._launcher.stop()
