"""Things that a user put away. Nothing is deleted."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ArchiveKind(StrEnum):
    AGENT = "agent"
    # A dataset or a corpus.
    ASSET = "asset"
    PROMPT = "prompt"
    WORKFLOW = "workflow"
    TEAM = "team"
    # A gate or a check service of the project, or a trace file.
    SUITE = "suite"
    CHECK_SERVICE = "check_service"
    IMPORT = "import"


class ArchivedThing(BaseModel):
    kind: ArchiveKind
    # The slug of an agent or a team, the id of the others.
    key: str
    name: str
    # None: a team.
    project: str | None
    archived_at: datetime | None


class ArchiveChange(BaseModel):
    kind: ArchiveKind
    key: str = Field(min_length=1, max_length=64)
    # The project of an agent; not used for the others.
    project: str | None = None
    archived: bool


class DescribedKind(StrEnum):
    ASSET = "asset"
    PROMPT = "prompt"
    WORKFLOW = "workflow"


class DescriptionChange(BaseModel):
    kind: DescribedKind
    key: str = Field(min_length=1, max_length=64)
    description: str = Field(max_length=2000)


class Described(DescriptionChange):
    """What is saved now."""
