"""Models of the demo sample data."""

from typing import Any

from pydantic import BaseModel

from llmops_studio.agents import AgentType
from llmops_studio.auth.models import ProjectRole, Role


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


class DemoProject(BaseModel):
    """One more team project; the team must exist."""

    slug: str
    name: str
    team: str
    description: str = ""


class DemoPersona(BaseModel):
    """A user of the Stage 3 scenarios: a team role and project roles. A
    team member with no project role sees the project's name only."""

    username: str
    display_name: str
    team: str
    team_role: Role
    projects: dict[str, ProjectRole] = {}


class DemoData(BaseModel):
    team: DemoTeam
    users: list[DemoUser]
    agents: list[DemoAgent]
    # Stage 3: more teams, projects and the persona users.
    teams: list[DemoTeam] = []
    projects: list[DemoProject] = []
    personas: list[DemoPersona] = []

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
