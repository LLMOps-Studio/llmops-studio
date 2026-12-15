"""Models of projects."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

SLUG = r"^[a-z0-9][a-z0-9-]{1,63}$"


class ProjectKind(str, Enum):
    # Owned by one user; nobody else sees it.
    PERSONAL = "personal"
    # Owned by a team; its members see it, with their team role.
    TEAM = "team"


class ProjectCreate(BaseModel):
    slug: str = Field(pattern=SLUG)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    # None: a personal project of the user.
    team: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    archived: bool | None = None


class ProjectCounts(BaseModel):
    agents: int
    datasets: int
    corpora: int
    prompts: int
    workflows: int


class ProjectRecord(BaseModel):
    slug: str
    name: str
    description: str
    kind: ProjectKind
    team: str | None
    owner: str | None
    archived: bool
    created_at: datetime
    counts: ProjectCounts
