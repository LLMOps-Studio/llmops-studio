"""Runs a validated workflow."""

import asyncio
import graphlib
import uuid
from datetime import UTC, datetime
from typing import Any

from .answers import AnswerLog
from .catalog import NodeCatalog
from .errors import NodeOutputError
from .models import (
    NodeError,
    NodeRunResult,
    NodeRunStatus,
    RunContext,
    RunEvent,
    RunResult,
    RunStatus,
    Workflow,
    WorkflowNode,
)
from .node import Node
from .observer import NullObserver, RunObserver
from .validator import WorkflowValidator


class WorkflowExecutor:
    """Runs the nodes of a workflow as soon as their upstream nodes finish.

    - Independent branches run at the same time (asyncio tasks).
    - Data moves only on edges: a node gets the outputs of the ports that
      connect to its inputs, nothing else.
    - Each attempt has the timeout of the node spec; a failed attempt is
      tried again up to ``spec.retries`` times.
    - When a node fails, the nodes downstream of it are skipped. Other
      branches continue, and the results of finished nodes stay in the
      run result.
    """

    def __init__(
        self,
        catalog: NodeCatalog,
        observer: RunObserver | None = None,
        answers: AnswerLog | None = None,
    ) -> None:
        self._catalog = catalog
        self._validator = WorkflowValidator(catalog)
        self._observer = observer or NullObserver()
        self._answers = answers or AnswerLog()

    async def execute(
        self,
        workflow: Workflow,
        run_id: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> RunResult:
        self._validator.ensure_valid(workflow)
        context = RunContext(
            run_id=run_id or uuid.uuid4().hex,
            workflow=workflow.name,
            params=params or {},
            answers=self._answers,
        )
        results = {
            node.id: NodeRunResult(node_id=node.id, node_type=node.type)
            for node in workflow.nodes
        }
        await self._emit(context, "run_started", None, RunStatus.RUNNING.value)

        sorter = graphlib.TopologicalSorter(
            {node.id: workflow.upstream(node.id) for node in workflow.nodes}
        )
        sorter.prepare()
        running: dict[asyncio.Task[None], str] = {}
        while sorter.is_active():
            for node_id in sorter.get_ready():
                if self._has_failed_upstream(workflow, node_id, results):
                    await self._skip(context, results[node_id])
                    sorter.done(node_id)
                    continue
                task = asyncio.create_task(
                    self._run_node(context, workflow, workflow.node(node_id), results)
                )
                running[task] = node_id
            if not running:
                continue
            finished, _ = await asyncio.wait(
                running, return_when=asyncio.FIRST_COMPLETED
            )
            for task in finished:
                sorter.done(running.pop(task))

        status = (
            RunStatus.SUCCEEDED
            if all(r.status is NodeRunStatus.SUCCEEDED for r in results.values())
            else RunStatus.FAILED
        )
        await self._emit(context, "run_finished", None, status.value)
        return RunResult(
            run_id=context.run_id,
            workflow=workflow.name,
            status=status,
            nodes=results,
        )

    async def _run_node(
        self,
        context: RunContext,
        workflow: Workflow,
        spec_node: WorkflowNode,
        results: dict[str, NodeRunResult],
    ) -> None:
        result = results[spec_node.id]
        node = self._catalog.create(spec_node.id, spec_node.type, spec_node.config)
        inputs = self._collect_inputs(node, workflow, spec_node.id, results)

        result.status = NodeRunStatus.RUNNING
        result.started_at = datetime.now(UTC)
        await self._emit(context, "node_started", spec_node.id, result.status.value)

        for attempt in range(1, node.spec.retries + 2):
            result.attempts = attempt
            try:
                outputs = await asyncio.wait_for(
                    node.run(inputs, context), timeout=node.spec.timeout_s
                )
                result.outputs = self._checked_outputs(node, outputs)
                result.status = NodeRunStatus.SUCCEEDED
                result.error = None
                break
            except TimeoutError:
                result.error = NodeError(
                    type="Timeout",
                    message=f"no result after {node.spec.timeout_s:g} s",
                )
            # Any error of a node is a failure of that node, not of the run.
            except Exception as error:  # noqa: BLE001
                result.error = NodeError(type=type(error).__name__, message=str(error))
            result.status = NodeRunStatus.FAILED

        result.finished_at = datetime.now(UTC)
        await self._emit(
            context,
            "node_finished",
            spec_node.id,
            result.status.value,
            {
                "attempts": result.attempts,
                "duration_s": result.duration_s,
                "error": result.error.model_dump() if result.error else None,
            },
        )

    @staticmethod
    def _collect_inputs(
        node: Node,
        workflow: Workflow,
        node_id: str,
        results: dict[str, NodeRunResult],
    ) -> dict[str, Any]:
        inputs: dict[str, Any] = {}
        for edge in workflow.edges:
            if edge.target != node_id:
                continue
            value = results[edge.source].outputs[edge.source_port]
            port = node.spec.input(edge.target_port)
            if port is not None and port.multiple:
                inputs.setdefault(edge.target_port, []).append(value)
            else:
                inputs[edge.target_port] = value
        return inputs

    @staticmethod
    def _checked_outputs(node: Node, outputs: dict[str, Any]) -> dict[str, Any]:
        declared = {port.name for port in node.spec.outputs}
        missing = declared - outputs.keys()
        extra = outputs.keys() - declared
        if missing or extra:
            raise NodeOutputError(
                f"outputs do not match the spec of '{node.spec.type}': "
                f"missing {sorted(missing)}, unexpected {sorted(extra)}"
            )
        return outputs

    @staticmethod
    def _has_failed_upstream(
        workflow: Workflow, node_id: str, results: dict[str, NodeRunResult]
    ) -> bool:
        return any(
            results[upstream].status is not NodeRunStatus.SUCCEEDED
            for upstream in workflow.upstream(node_id)
        )

    async def _skip(self, context: RunContext, result: NodeRunResult) -> None:
        result.status = NodeRunStatus.SKIPPED
        await self._emit(
            context,
            "node_finished",
            result.node_id,
            result.status.value,
            {"reason": "an upstream node did not succeed"},
        )

    async def _emit(
        self,
        context: RunContext,
        kind: str,
        node_id: str | None,
        status: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        await self._observer.on_event(
            RunEvent(
                run_id=context.run_id,
                kind=kind,
                node_id=node_id,
                status=status,
                detail=detail or {},
            )
        )
