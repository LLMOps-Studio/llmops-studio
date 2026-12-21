"""Models of the nightly check."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel

from llmops_studio.gates import InputChange


class RevalidationOutcome(str, Enum):
    # A gate ran: an input changed, or the last gate is too old.
    RAN = "ran"
    # The inputs are the same as at the last gate: its result stays.
    SKIPPED = "skipped"
    # The gate could not start (for example no suite or a missing corpus).
    ERROR = "error"


class RevalidationEntry(BaseModel):
    project: str
    version: str
    outcome: RevalidationOutcome
    reason: str
    changes: list[InputChange] | None = None
    gate_id: int | None = None
    # The verdict of the gate; None while it runs, or when no gate ran.
    verdict: str | None = None


class NightSummary(BaseModel):
    id: int
    started_at: datetime
    # None: the scheduler.
    started_by: str | None
    ran: int
    skipped: int
    errors: int


class NightReport(NightSummary):
    entries: list[RevalidationEntry]


class PendingChange(BaseModel):
    """A production version whose inputs differ now from its last gate."""

    project: str
    version: str
    suite: str
    # None: the version has no gate yet.
    changes: list[InputChange] | None


class ProductionVersion(BaseModel):
    """One production version that the nightly check looks at."""

    project_id: int
    project: str
    agent: str
    version_id: int
    number: int

    @property
    def ref(self) -> str:
        return f"{self.project}/{self.agent}@v{self.number}"
