"""Rows of the fleet view: one per agent version that matters now."""

from datetime import datetime

from pydantic import BaseModel

from evenbeam.agents import AgentType, Stage
from evenbeam.gates import GateRunRecord


class FailedVersion(BaseModel):
    """The newest version of an agent when its last gate says FAIL and it is
    not a candidate: no other row of the fleet shows it."""

    ref: str
    number: int
    model: str
    gate: GateRunRecord


class FleetEntry(BaseModel):
    ref: str  # project/agent@vN
    project: str
    # The team of the project; None for a personal project.
    team: str | None
    agent: str
    agent_type: AgentType
    number: int
    stage: Stage
    model: str
    # The latest gate run of this version, finished or running.
    gate: GateRunRecord | None
    # A live version only. The last gate with a result says FAIL.
    failing: bool = False
    # It did not fail, but its last proof is too old, or the last gate could
    # not run.
    not_checked: bool = False
    # The last proof: a gate with a result, or a night that found no change.
    checked_at: datetime | None = None
    last_passed_at: datetime | None = None
    # On the first entry of an agent only.
    failed_newest: FailedVersion | None = None


class FleetFilter(BaseModel):
    """Which fleet entries to show. ``verdict``: PASS, FAIL, ERROR, or
    ``none`` for versions without a gate."""

    agent_type: AgentType | None = None
    verdict: str | None = None

    def keeps(self, entry: FleetEntry) -> bool:
        if self.agent_type is not None and entry.agent_type != self.agent_type:
            return False
        if self.verdict is None:
            return True
        verdict = entry.gate.verdict if entry.gate else None
        return (verdict or "none").upper() == self.verdict.upper()


class FleetPage(BaseModel):
    """One page of the fleet and the count of all entries that match."""

    entries: list[FleetEntry]
    total: int
