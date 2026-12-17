"""Models of the saved workflows."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from llmops_studio.engine import Workflow


class WorkflowSave(BaseModel):
    """A workflow to save as a version."""

    workflow: Workflow
    # Node positions on the canvas, e.g. {"gen": {"x": 10, "y": 40}}. They
    # are saved with the version but are not part of its hash.
    layout: dict[str, Any] = Field(default_factory=dict)
    note: str = Field(default="", max_length=2000)


class WorkflowCreate(WorkflowSave):
    """A new saved workflow; its name is the name of the workflow."""

    description: str = Field(default="", max_length=2000)


class WorkflowVersionRecord(BaseModel):
    # Send it as ``workflow_version_id`` with a run of this version.
    id: int
    number: int
    content_hash: str
    nodes: int
    note: str
    created_by: str | None
    created_at: datetime


class WorkflowVersionDetail(WorkflowVersionRecord):
    workflow: Workflow
    yaml: str
    layout: dict[str, Any]


class WorkflowVersionCreated(WorkflowVersionRecord):
    # False: the same workflow was already a version; nothing was added.
    created: bool


class WorkflowRecord(BaseModel):
    id: int
    project: str
    name: str
    description: str
    created_at: datetime
    latest: WorkflowVersionRecord
    versions: int


class WorkflowDetail(WorkflowRecord):
    # Newest first.
    history: list[WorkflowVersionRecord]
