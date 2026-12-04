"""API models of workflow runs."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel

from llmops_studio.engine import NodeRunStatus, RunStatus, Workflow


class RunRequest(BaseModel):
    workflow: Workflow
    params: dict[str, Any] = {}


class RunAccepted(BaseModel):
    run_id: str
    status: RunStatus


class NodeRunRecord(BaseModel):
    node_id: str
    node_type: str
    status: NodeRunStatus
    attempts: int
    started_at: datetime | None
    finished_at: datetime | None
    duration_s: float | None
    outputs: dict[str, Any] | None
    error_type: str | None
    error_message: str | None


class RunSummary(BaseModel):
    id: str
    workflow_name: str
    status: RunStatus
    created_at: datetime
    finished_at: datetime | None


class RunRecord(RunSummary):
    error: str | None
    workflow: Workflow
    params: dict[str, Any]
    nodes: list[NodeRunRecord]
