"""Data models of the workflow engine: ports, node specs, workflows, runs."""

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from .answers import AnswerLog


class PortType(str, Enum):
    """The type of the data that flows on an edge.

    An edge connects an output port to an input port of the same type. The
    validator rejects any other connection before the run starts.
    """

    DATASET = "dataset"
    MODEL = "model"
    PROMPT = "prompt"
    PREDICTIONS = "predictions"
    RATE = "rate"
    LATENCY = "latency"
    SCORES = "scores"
    COMPARISON = "comparison"
    VERDICT = "verdict"
    REPORT = "report"
    LAB_RESULT = "lab_result"


class Port(BaseModel):
    name: str
    type: PortType
    required: bool = True
    # An input with ``multiple`` takes any number of edges; the node gets a
    # list, in the order of the edges in the workflow (e.g. the rates of
    # several checks into one gate).
    multiple: bool = False
    description: str = ""


class NodeSpec(BaseModel):
    """Everything the UI and the validator need to know about a node type."""

    type: str
    title: str
    category: str
    description: str = ""
    inputs: list[Port] = []
    outputs: list[Port] = []
    timeout_s: float = 300.0
    retries: int = 0
    # The lab service that the node calls; None for a node without a lab.
    # A deployment without that lab refuses the run, and the UI hides it.
    lab: str | None = None

    def input(self, name: str) -> Port | None:
        return next((port for port in self.inputs if port.name == name), None)

    def output(self, name: str) -> Port | None:
        return next((port for port in self.outputs if port.name == name), None)


class NodeDescription(NodeSpec):
    """A node type as ``GET /api/v1/nodes`` gives it: the spec and the JSON
    Schema of its config, for the palette and the config form."""

    config_schema: dict[str, Any]


class WorkflowNode(BaseModel):
    id: str
    type: str
    config: dict[str, Any] = {}


class WorkflowEdge(BaseModel):
    """Connects ``source.source_port`` to ``target.target_port``."""

    source: str
    source_port: str
    target: str
    target_port: str


class Workflow(BaseModel):
    name: str
    nodes: list[WorkflowNode]
    edges: list[WorkflowEdge] = []

    def node(self, node_id: str) -> WorkflowNode | None:
        return next((node for node in self.nodes if node.id == node_id), None)

    def upstream(self, node_id: str) -> set[str]:
        return {edge.source for edge in self.edges if edge.target == node_id}


class ValidationIssue(BaseModel):
    """One problem in a workflow. ``node`` and ``port`` locate it for the UI."""

    code: str
    message: str
    node: str | None = None
    port: str | None = None


class ValidationResult(BaseModel):
    valid: bool
    issues: list[ValidationIssue]


class NodeRunStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class NodeError(BaseModel):
    """The one error contract of a failed node."""

    type: str
    message: str


class NodeRunResult(BaseModel):
    node_id: str
    node_type: str
    status: NodeRunStatus = NodeRunStatus.PENDING
    attempts: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    outputs: dict[str, Any] = {}
    error: NodeError | None = None

    @property
    def duration_s(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()


class RunStatus(str, Enum):
    # Recorded; waits for a free place under the run limits.
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    # A person paused it: the same run goes on later with the answers it has.
    PAUSED = "paused"
    # A person stopped it; its results are not complete.
    STOPPED = "stopped"


class RunContext(BaseModel):
    """Read-only information that every node of one run receives."""

    run_id: str
    workflow: str
    params: dict[str, Any] = {}
    # Keeps each answer as it arrives.
    answers: AnswerLog = Field(default_factory=AnswerLog, exclude=True)

    model_config = {"arbitrary_types_allowed": True}


class RunResult(BaseModel):
    run_id: str
    workflow: str
    status: RunStatus
    nodes: dict[str, NodeRunResult]


class RunEvent(BaseModel):
    """A change of state during a run. The API sends these as SSE."""

    run_id: str
    kind: str  # run_started | run_paused | node_started | node_finished | run_finished
    node_id: str | None = None
    status: str
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    detail: dict[str, Any] = {}
