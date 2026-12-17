"""Rows of the fleet view: one per agent version that matters now."""

from pydantic import BaseModel

from llmops_studio.agents import AgentType, Stage
from llmops_studio.gates import GateRunRecord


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
