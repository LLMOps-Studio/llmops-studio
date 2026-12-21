"""Models of the project assets: datasets and corpora with versions."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

ASSET_NAME = r"^[a-z0-9][a-z0-9._-]{0,99}$"


class AssetKind(StrEnum):
    # A JSONL golden set: one JSON object per line.
    DATASET = "dataset"
    # A document for retrieval: PDF or plain text.
    CORPUS = "corpus"


class MediaType(StrEnum):
    JSONL = "jsonl"
    PDF = "pdf"
    TXT = "txt"
    # A trace file of an import (a JSON list or object).
    JSON = "json"


class CheckedFile(BaseModel):
    """An upload that passed the rules, ready to store."""

    media_type: MediaType
    content: bytes
    rows: int | None
    fields: list[str]


class AssetVersionRecord(BaseModel):
    # The id that gate settings take as dataset_version_id.
    id: int
    number: int
    sha256: str
    media_type: MediaType
    size_bytes: int
    rows: int | None
    fields: list[str]
    note: str
    created_by: str | None
    created_at: datetime
    # "team/agent" of each agent whose gate settings use this version.
    used_by: list[str] = Field(default_factory=list)


class AssetRecord(BaseModel):
    id: int
    project: str
    kind: AssetKind
    name: str
    description: str
    created_at: datetime
    latest: AssetVersionRecord | None
    versions: int
    # The number of the official version of a golden set; None: none.
    official: int | None = None


class OfficialMark(BaseModel):
    """Mark one version of a golden set official, or none (null)."""

    version: int | None = Field(default=None, ge=1)
    reason: str = Field(default="", max_length=500)


class AssetDetail(AssetRecord):
    # Newest first.
    history: list[AssetVersionRecord]


class AssetVersionCreated(AssetVersionRecord):
    # False: the same content was already a version; nothing was added.
    created: bool


class AssetRows(BaseModel):
    number: int
    total: int
    offset: int
    rows: list[dict[str, Any]]


class AppendRows(BaseModel):
    """Rows to add at the end of the latest version, e.g. bad turns of a
    memory chat that go into the golden set."""

    rows: list[dict[str, Any]] = Field(min_length=1, max_length=1000)
    note: str = Field(default="", max_length=2000)


class RowsVersion(BaseModel):
    """A new dataset version from rows, e.g. a golden set edited in the UI."""

    rows: list[dict[str, Any]] = Field(min_length=1)
    note: str = Field(default="", max_length=2000)
    # Rows must have the fields of this suite, when it is set.
    suite: str | None = None


class DatasetSource(StrEnum):
    # The suite's own file in git.
    SUITE = "suite"
    # A dataset version that was uploaded or edited in Studio.
    UPLOADED = "uploaded"


class AgentDatasetUse(BaseModel):
    """One dataset version that the gates of an agent read."""

    sha256: str
    source: DatasetSource
    # "name@number" of an uploaded version; the file path of a suite file.
    label: str
    asset_id: int | None = None
    number: int | None = None
    rows: int | None = None
    # The dataset that the agent's next gate reads.
    current: bool
    gates: int
    last_gate_id: int | None = None
    last_verdict: str | None = None
    last_at: datetime | None = None


class AgentDatasets(BaseModel):
    agent: str
    project: str
    suite: str
    versions: list[AgentDatasetUse]


class AgentDatasetCreate(BaseModel):
    """A new golden set of an agent: a copy of its suite's dataset, then
    the dataset of its gates."""

    name: str = Field(pattern=ASSET_NAME)
    description: str = Field(default="", max_length=2000)
