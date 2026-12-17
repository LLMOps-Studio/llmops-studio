"""Models of the prompt store: named prompts with immutable versions."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from llmops_studio.assets import ASSET_NAME


class PromptText(BaseModel):
    system: str = Field(default="", max_length=20_000)
    # Python format fields name dataset fields, e.g. "Q: {question}".
    template: str = Field(min_length=1, max_length=20_000)
    note: str = Field(default="", max_length=2000)


class PromptCreate(PromptText):
    name: str = Field(pattern=ASSET_NAME)
    description: str = Field(default="", max_length=2000)


class PromptVersionRecord(BaseModel):
    # Send it as ``prompt_ref`` in an agent version spec.
    id: int
    number: int
    system: str
    template: str
    variables: list[str]
    content_hash: str
    note: str
    created_by: str | None
    created_at: datetime
    # Agent versions whose spec has this prompt text, e.g. "support/bot@v2".
    used_by: list[str] = Field(default_factory=list)


class PromptRecord(BaseModel):
    id: int
    project: str
    name: str
    description: str
    created_at: datetime
    latest: PromptVersionRecord
    versions: int


class PromptDetail(PromptRecord):
    # Newest first.
    history: list[PromptVersionRecord]


class PromptVersionCreated(PromptVersionRecord):
    # False: the same text was already a version; nothing was added.
    created: bool


class DiffLine(BaseModel):
    op: Literal[" ", "-", "+"]
    text: str


class PromptDiff(BaseModel):
    """Line diff of two versions of one prompt: base → head."""

    base: int
    head: int
    system: list[DiffLine]
    template: list[DiffLine]
