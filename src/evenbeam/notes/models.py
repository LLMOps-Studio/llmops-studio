"""Models of notes."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class NoteTarget(StrEnum):
    AGENT = "agent"
    # "agent@number"
    VERSION = "version"
    # The gate run id.
    GATE = "gate"
    # The dataset version id.
    DATASET_VERSION = "dataset_version"
    # The name of an own gate.
    SUITE = "suite"


class NoteCreate(BaseModel):
    target_kind: NoteTarget
    target: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)
    # Open in the inbox until somebody solves it.
    needs_answer: bool = False


class NoteChange(BaseModel):
    """A field that is left out does not change."""

    body: str | None = Field(default=None, min_length=1, max_length=5000)
    needs_answer: bool | None = None


class NoteSolve(BaseModel):
    solved: bool = True


class NoteRecord(BaseModel):
    id: int
    project: str
    target_kind: NoteTarget
    target: str
    author: str | None
    body: str
    created_at: datetime
    edited_at: datetime | None
    needs_answer: bool
    solved_by: str | None
    solved_at: datetime | None
    # What the reader of this record may do with it.
    can_edit: bool
    can_delete: bool
