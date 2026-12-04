"""Models of the agent registry: teams, agents and immutable versions."""

import hashlib
import json
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from llmops_studio.auth import Role

SLUG = r"^[a-z0-9][a-z0-9-]{0,62}$"


class AgentType(str, Enum):
    """The type sets the default gate profile of an agent."""

    EXTRACTION = "extraction"
    RAG = "rag"
    CHAT = "chat"
    TOOL = "tool"
    CODE = "code"
    BATCH = "batch"


class Stage(str, Enum):
    DEV = "dev"
    CANDIDATE = "candidate"
    PRODUCTION = "production"
    RETIRED = "retired"


class TeamCreate(BaseModel):
    slug: str = Field(pattern=SLUG)
    name: str = Field(min_length=1, max_length=200)


class TeamRecord(BaseModel):
    slug: str
    name: str
    members: dict[str, Role]


class MemberSet(BaseModel):
    role: Role


class AgentCreate(BaseModel):
    slug: str = Field(pattern=SLUG)
    type: AgentType
    description: str = Field(default="", max_length=2000)
    owner: str | None = None
    on_call: str = Field(default="", max_length=200)


class AgentRecord(BaseModel):
    team: str
    slug: str
    type: AgentType
    description: str
    owner: str | None
    on_call: str
    production: int | None
    latest: int | None


class PromptSpec(BaseModel):
    name: str
    version: str = "1"
    system: str = ""
    template: str


class VersionSpec(BaseModel):
    """Everything that defines the behaviour of an agent version.

    Any change here gives a new content hash and so a new version: a gate
    result always belongs to exactly one behaviour.
    """

    model: str = Field(description="Gateway model name or alias")
    prompt: PromptSpec
    tools: list[dict[str, Any]] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)

    def content_hash(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class VersionRecord(BaseModel):
    ref: str  # team/agent@vN
    number: int
    content_hash: str
    stage: Stage
    spec: VersionSpec
    created_by: str | None
    created_at: datetime
    last_gate: str | None


class VersionCreated(VersionRecord):
    # False when the same spec already had a version; that version returns.
    created: bool


class StageChange(BaseModel):
    stage: Stage
    # Required for an admin override of the gate rule.
    reason: str = Field(default="", max_length=2000)
