"""Starts workflow runs and keeps their records."""

import uuid

from llmops_studio.client.lab_directory import LabDirectory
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
from .usage import UsageMeter, UsagePricing


class RunService:
    """Validates a workflow, records the run and hands it to the launcher."""

    def __init__(
        self,
        catalog: NodeCatalog,
        store: RunStore,
        launcher: RunLauncher,
        labs: LabDirectory | None = None,
    ) -> None:
        self._catalog = catalog
        self._store = store
        self._launcher = launcher
        self._validator = WorkflowValidator(catalog)
        # None: no check that the labs of a workflow run (tests, dev).
        self.labs = labs
        # None: tokens without provider and cost.
        self.pricing: UsagePricing | None = None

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
        await self._check_labs(request.workflow)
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

    async def _check_labs(self, workflow: Workflow) -> None:
        """A lab node needs its lab: refuse the run before it starts."""
        if self.labs is None:
            return
        needed = {
            lab
            for node in workflow.nodes
            if self._catalog.has(node.type)
            and (lab := self._catalog.get(node.type).spec.lab)
        }
        missing = await self.labs.missing(needed)
        if missing:
            raise InvalidInputError(LabDirectory.not_installed_message(missing))

    def launch(self, run_id: str) -> None:
        self._launcher.launch(run_id)

    async def get(self, run_id: str) -> RunRecord:
        """The run, with the tokens of its model calls and their cost."""
        record = await self._store.get(run_id)
        usage = UsageMeter().count(record.nodes)
        if usage is not None and self.pricing is not None:
            usage = await self.pricing.price(usage)
        record.usage = usage
        return record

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
