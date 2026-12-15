"""Models of the demo sample data."""

from typing import Any

from pydantic import BaseModel

from llmops_studio.agents import AgentType
from llmops_studio.auth.models import Role


class DemoUser(BaseModel):
    username: str
    display_name: str
    role: Role


class DemoAgent(BaseModel):
    slug: str
    type: AgentType
    description: str = ""
    on_call: str = ""
    # Version specs in order: the first becomes v1.
    versions: list[dict[str, Any]] = []


class DemoTeam(BaseModel):
    slug: str
    name: str


class DemoData(BaseModel):
    team: DemoTeam
    users: list[DemoUser]
    agents: list[DemoAgent]

    def with_model(self, model: str) -> "DemoData":
        """A copy in which every version spec uses ``model``."""
        agents = [
            agent.model_copy(
                update={
                    "versions": [{**spec, "model": model} for spec in agent.versions]
                }
            )
            for agent in self.agents
        ]
        return self.model_copy(update={"agents": agents})
