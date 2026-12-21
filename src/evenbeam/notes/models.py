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


class NoteCreate(BaseModel):
    target_kind: NoteTarget
    target: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)


class NoteRecord(BaseModel):
    id: int
    project: str
    target_kind: NoteTarget
    target: str
    author: str | None
    body: str
    created_at: datetime
