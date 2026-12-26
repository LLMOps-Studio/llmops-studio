"""Models of the agent registry: teams, agents and immutable versions."""

import hashlib
import json
from datetime import datetime
from enum import Enum
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from evenbeam.auth import Role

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
    lead: str | None = Field(
        default=None, description="Username of the first lead; none: no member"
    )


class TeamUpdate(BaseModel):
    """Only the fields that change."""

    rollback_needs_gate: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)


class TeamRecord(BaseModel):
    slug: str
    name: str
    # True: a rollback to an earlier production version needs a PASS too.
    rollback_needs_gate: bool
    members: dict[str, Role]


class MemberSet(BaseModel):
    role: Role


class AgentCreate(BaseModel):
    slug: str = Field(pattern=SLUG)
    type: AgentType
    description: str = Field(default="", max_length=2000)
    owner: str | None = None
    on_call: str = Field(default="", max_length=200)


class AgentUpdate(BaseModel):
    """Only the fields that change. The slug and the type stay."""

    description: str | None = Field(default=None, max_length=2000)
    owner: str | None = None
    on_call: str | None = Field(default=None, max_length=200)


class AgentRecord(BaseModel):
    project: str
    # The team that owns the project; None for a personal project.
    team: str | None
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


class RagSpec(BaseModel):
    """Retrieval settings of a RAG agent version."""

    chunk_size: int = Field(ge=1)
    chunk_overlap: int = Field(default=0, ge=0)
    top_k: int = Field(default=2, ge=1)
    embedder: str = Field(default="chroma-default", min_length=1)


class VersionSpec(BaseModel):
    """Everything that defines the behaviour of an agent version.

    Any change here gives a new content hash and so a new version: a gate
    result always belongs to exactly one behaviour.
    """

    model: str = Field(description="Gateway model name or alias")
    prompt: PromptSpec
    tools: list[dict[str, Any]] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    prompt_ref: int | None = Field(
        default=None, description="Id of the saved prompt version of the prompt"
    )
    rag: RagSpec | None = None
    corpus_ref: str | None = Field(
        default=None,
        pattern=r"^([0-9a-f]{64}|[a-z0-9][a-z0-9._-]{0,99})$",
        description=(
            "sha256 of one corpus version, or the name of a corpus: the gate"
            " then reads its official version, else its latest"
        ),
    )
    judge: str | None = Field(
        default=None, min_length=1, description="Gateway model name of the judge"
    )

    # Added after the first versions: when empty they stay out of the hash,
    # so the hash of an older version does not change.
    OPTIONAL: ClassVar[tuple[str, ...]] = ("prompt_ref", "rag", "corpus_ref", "judge")

    def content_hash(self) -> str:
        data = self.model_dump(mode="json")
        for name in self.OPTIONAL:
            if data[name] is None:
                del data[name]
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Decision(BaseModel):
    """The latest stage change of a version, from the audit log."""

    stage: Stage
    by: str | None
    at: datetime
    reason: str
    # True when an admin promoted without a PASS.
    override: bool


class VersionRecord(BaseModel):
    ref: str  # team/agent@vN
    number: int
    content_hash: str
    stage: Stage
    spec: VersionSpec
    created_by: str | None
    created_at: datetime
    last_gate: str | None
    decision: Decision | None = None
    # A retired version that was in production before.
    can_roll_back: bool = False


class VersionCreated(VersionRecord):
    # False when the same spec already had a version; that version returns.
    created: bool


class StageChange(BaseModel):
    stage: Stage
    # Required for a rollback and for an admin override of the gate rule.
    reason: str = Field(default="", max_length=2000)
