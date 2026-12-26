"""Starts workflow runs and keeps their records."""

import uuid
from typing import ClassVar

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.client.lab_directory import LabDirectory
from evenbeam.engine import (
    NodeCatalog,
    RunStatus,
    ValidationIssue,
    Workflow,
    WorkflowValidator,
)
from evenbeam.errors import ConflictError, InvalidInputError, InvalidWorkflowError
from evenbeam.projects import ProjectScope
from evenbeam.workflows import WorkflowStore

from .compare import RunComparer
from .file_print import FilePrint
from .launcher import RunLauncher
from .models import (
    QueuedRun,
    RunAccepted,
    RunComparison,
    RunPage,
    RunRecord,
    RunRequest,
    VersionSpecDraft,
)
from .queue import RunQueue
from .runner import RunRunner
from .spec_draft import VersionSpecDrafter
from .store import RunStore
from .usage import ProviderGuard, QuotaGuard, UsageMeter, UsagePricing


class RunService:
    """Validates a workflow, records the run and hands it to the launcher.

    Each run belongs to a project. A user reads the runs of the projects
    that they see; a run reads only the uploaded files of its own project.
    """

    # Node config fields that name an uploaded file by its sha256.
    FILE_FIELDS: ClassVar[tuple[str, ...]] = ("sha256", "corpus_sha256")

    def __init__(
        self,
        catalog: NodeCatalog,
        store: RunStore,
        launcher: RunLauncher,
        labs: LabDirectory | None = None,
        policy: AccessPolicy | None = None,
        queue: RunQueue | None = None,
    ) -> None:
        self._catalog = catalog
        self._store = store
        self._scope = ProjectScope(policy or AccessPolicy.load())
        self._launcher = launcher
        # No limits: every run starts at once (tests, dev).
        self.queue = queue or RunQueue(store, launcher)
        self._validator = WorkflowValidator(catalog)
        self._files = FilePrint(catalog)
        # None: no check that the labs of a workflow run (tests, dev).
        self.labs = labs
        # None: tokens without provider and cost.
        self.pricing: UsagePricing | None = None
        # Ends a run that a person stops.
        self.runner: RunRunner | None = None
        # None: every project may use every provider (tests, dev).
        self.access: ProviderGuard | None = None
        # None: no daily limits (tests, dev).
        self.quota: QuotaGuard | None = None

    def validate(self, workflow: Workflow) -> list[ValidationIssue]:
        return self._validator.validate(workflow)

    # ---------------------------------------------------------- projects

    async def project_id(
        self,
        principal: Principal,
        project: str | None,
        permission: str,
        workflow_version_id: int | None = None,
    ) -> int:
        """The id of the project to write a run to. A run of a saved
        workflow goes to the workflow's project."""
        if workflow_version_id is not None:
            saved = await self._store.workflow_project(workflow_version_id)
            if saved is not None and project not in (None, saved):
                raise InvalidInputError(
                    f"saved workflow version {workflow_version_id} is in project"
                    f" '{saved}', not '{project}'"
                )
            project = saved or project
        async with self._store.database.session() as session, session.begin():
            row = await self._scope.require(session, principal, project, permission)
            return row.id

    async def project_ids(self, principal: Principal, project: str | None) -> list[int]:
        async with self._store.database.session() as session:
            return await self._scope.ids(session, principal, project)

    async def require_read(self, principal: Principal, run_id: str) -> None:
        """404 when the run's project is not one that the user sees."""
        async with self._store.database.session() as session:
            project = await self._store.project_of(session, run_id)
            await self._scope.check(session, principal, project, "run.read")

    # -------------------------------------------------------------- runs

    async def start(
        self,
        request: RunRequest,
        project_id: int,
        principal: Principal | None = None,
        continue_from: str | None = None,
    ) -> RunAccepted:
        run_id = await self.prepare(request, project_id, principal, continue_from)
        if principal is not None:
            await AuditLog(self._store.database).record(
                principal.user_id,
                "run.create",
                f"run:{run_id}",
                detail={
                    "workflow": request.workflow.name,
                    **({"continues": continue_from} if continue_from else {}),
                },
                project_id=project_id,
            )
        started = await self.launch(run_id)
        status = RunStatus.RUNNING if run_id in started else RunStatus.QUEUED
        return RunAccepted(run_id=run_id, status=status)

    async def prepare(
        self,
        request: RunRequest,
        project_id: int,
        principal: Principal | None = None,
        continue_from: str | None = None,
    ) -> str:
        """Validate the workflow and record the run; it does not start yet.
        ``principal``: who starts it (audit of a refused provider); None:
        the system scheduler. ``continue_from``: a run of the same project
        whose answers this one uses; the caller checks that they fit."""
        issues = self.validate(request.workflow)
        if issues:
            raise InvalidWorkflowError(
                f"workflow '{request.workflow.name}' has {len(issues)} problem(s)",
                [issue.model_dump() for issue in issues],
            )
        await self._check_labs(request.workflow)
        await self._check_files(request.workflow, project_id)
        if self.quota is not None:
            await self.quota.check(principal, project_id)
        if self.access is not None:
            await self.access.check(
                principal or Principal.system(),
                project_id,
                self.models_of(request.workflow),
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
            run_id,
            request.workflow,
            request.params,
            project_id,
            request.workflow_version_id,
            continue_from,
            self._files.of(request.workflow),
        )
        return run_id

    @staticmethod
    def models_of(workflow: Workflow) -> set[str]:
        """The models that the nodes name: ``model`` and ``*_model`` fields,
        and the alias of a model node without a model."""
        models = {
            value
            for node in workflow.nodes
            for name, value in node.config.items()
            if (name == "model" or name.endswith("_model"))
            and isinstance(value, str)
            and value
        }
        for node in workflow.nodes:
            alias = node.config.get("alias")
            if node.type == "model_ref" and isinstance(alias, str) and alias:
                models.add(node.config.get("model") or alias)
        return models

    async def _check_files(self, workflow: Workflow, project_id: int) -> None:
        """A node reads only the uploaded files of the run's project."""
        sha256s = {
            value
            for node in workflow.nodes
            for name in self.FILE_FIELDS
            if isinstance(value := node.config.get(name), str) and value
        }
        foreign = await self._store.foreign_files(project_id, sha256s)
        if foreign:
            raise InvalidInputError(
                "the project has no dataset or corpus with sha256 "
                + ", ".join(sha[:12] for sha in foreign)
            )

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
        off = await self.labs.turned_off(needed)
        if off:
            raise InvalidInputError(LabDirectory.off_message(off))
        missing = await self.labs.missing(needed)
        if missing:
            raise InvalidInputError(LabDirectory.not_installed_message(missing))

    async def launch(self, run_id: str) -> list[str]:
        """Give the recorded run to the queue; it starts when a place is
        free. Returns the runs that started now."""
        return await self.queue.dispatch()

    async def continue_run(self, principal: Principal, run_id: str) -> RunAccepted:
        """A new run of the same workflow that uses the answers of a run that
        stopped or failed, and asks only for the missing ones."""
        async with self._store.database.session() as session:
            project = await self._store.project_of(session, run_id)
            await self._scope.check(session, principal, project, "run.create")
            self._scope.check_open(f"project '{project.slug}'", project.archived_at)
            project_id = project.id
        record = await self._store.get(run_id)
        if not record.can_continue:
            raise ConflictError(
                "only a run that stopped or failed, with kept answers, can"
                " continue. A gate continues on its own page."
            )
        await self._check_same_data(run_id, record.workflow)
        version_id = await self._store.version_of(run_id)
        return await self.start(
            RunRequest(
                workflow=record.workflow,
                params=record.params,
                workflow_version_id=version_id,
            ),
            project_id,
            principal,
            run_id,
        )

    async def _check_same_data(self, run_id: str, workflow: Workflow) -> None:
        if not self._files.names_paths(workflow):
            return
        before, now = await self._store.file_print(run_id), self._files.of(workflow)
        if before is None or before != now:
            raise ConflictError(
                "the dataset changed since: old and new answers do not mix."
                " Start the run again."
            )

    async def stop_run(self, principal: Principal, run_id: str) -> RunRecord:
        """Stop a queued or running run. A gate run that is stopped has no
        PASS or FAIL. Finished nodes keep their results."""
        project_id = await self._may_stop(principal, run_id)
        if self.runner is None or not await self.runner.stop(
            run_id, f"stopped by {principal.username}"
        ):
            raise ConflictError(f"run '{run_id}' has already ended")
        await AuditLog(self._store.database).record(
            principal.user_id, "run.stop", f"run:{run_id}", project_id=project_id
        )
        return await self.get(run_id)

    async def pause_run(self, principal: Principal, run_id: str) -> RunRecord:
        """Hold a queued or running run, also the run of a gate. Another run
        takes its place."""
        project_id = await self._may_stop(principal, run_id)
        if self.runner is None or not await self.runner.pause(run_id):
            raise ConflictError(f"run '{run_id}' does not run now")
        await AuditLog(self._store.database).record(
            principal.user_id, "run.pause", f"run:{run_id}", project_id=project_id
        )
        await self.queue.dispatch()
        return await self.get(run_id)

    async def resume_run(self, principal: Principal, run_id: str) -> RunAccepted:
        """The same run goes on: it asks only for the answers that miss."""
        project_id = await self._may_stop(principal, run_id)
        record = await self._store.get(run_id)
        if record.status is not RunStatus.PAUSED:
            raise ConflictError(f"run '{run_id}' is not paused")
        await self._check_same_data(run_id, record.workflow)
        await self._check_labs(record.workflow)
        if self.quota is not None:
            await self.quota.check(principal, project_id)
        if self.access is not None:
            await self.access.check(
                principal, project_id, self.models_of(record.workflow)
            )
        if not await self._store.mark_resumed(run_id):
            raise ConflictError(f"run '{run_id}' is not paused")
        await AuditLog(self._store.database).record(
            principal.user_id, "run.resume", f"run:{run_id}", project_id=project_id
        )
        started = await self.launch(run_id)
        status = RunStatus.RUNNING if run_id in started else RunStatus.QUEUED
        return RunAccepted(run_id=run_id, status=status)

    async def _may_stop(self, principal: Principal, run_id: str) -> int:
        """Who may stop a run may pause it and let it go on. The id of its
        project."""
        async with self._store.database.session() as session:
            project = await self._store.project_of(session, run_id)
            await self._scope.check(session, principal, project, "run.stop")
            return project.id

    async def queued(
        self, principal: Principal, project: str | None
    ) -> list[QueuedRun]:
        """The queued runs of the projects that the user reads, each with
        its place in the whole queue."""
        ids = set(await self.project_ids(principal, project))
        order = RunQueue.order(
            await self._store.queue(), await self._store.running_per_project()
        )
        slugs = await self._store.project_slugs({run.project_id for run in order})
        return [
            QueuedRun(
                run_id=run.run_id,
                project=slugs[run.project_id],
                workflow=run.workflow,
                position=position,
                created_at=run.created_at,
            )
            for position, run in enumerate(order, start=1)
            if run.project_id in ids
        ]

    async def get(self, run_id: str) -> RunRecord:
        """The run, with the tokens of its model calls and their cost."""
        record = await self._store.get(run_id)
        usage = UsageMeter().count(record.nodes)
        if usage is not None and self.pricing is not None:
            usage = await self.pricing.price(usage)
        record.usage = usage
        return record

    async def list(
        self,
        limit: int = 50,
        workflow_id: int | None = None,
        project_ids: list[int] | None = None,
        offset: int = 0,
    ) -> RunPage:
        return await self._store.list(limit, workflow_id, project_ids, offset)

    async def compare(self, a: str, b: str) -> RunComparison:
        return RunComparer().compare(await self._store.get(a), await self._store.get(b))

    async def version_spec(self, run_id: str) -> VersionSpecDraft:
        return VersionSpecDrafter().draft(await self._store.get(run_id))

    async def wait_idle(self) -> None:
        """Wait until every run of this process has finished."""
        await self._launcher.wait_idle()

    async def stop(self) -> None:
        await self._launcher.stop()
