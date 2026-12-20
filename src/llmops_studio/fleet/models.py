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
