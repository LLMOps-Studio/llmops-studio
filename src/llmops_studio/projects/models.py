"""Models of projects."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

from llmops_studio.auth import ProjectRole

SLUG = r"^[a-z0-9][a-z0-9-]{1,63}$"


class ProjectKind(str, Enum):
    # Owned by one user; nobody else sees it.
    PERSONAL = "personal"
    # Owned by a team; its members see its name. The project role of a
    # member (or team lead) opens its contents.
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
    # The user reads the contents (False: a team project without a role).
    member: bool = True
    # The user's role in a team project; None in a personal project.
    role: ProjectRole | None = None


class ProjectMemberSet(BaseModel):
    role: ProjectRole


class ProjectMember(BaseModel):
    username: str
    display_name: str
    role: ProjectRole
    # True: the role comes from the team lead role, not from the project.
    team_lead: bool = False
