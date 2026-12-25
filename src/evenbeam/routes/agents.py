"""Agent registry: ``/api/v1/agents/...?project=`` and teams.

The old addresses ``/api/v1/teams/{team}/agents/...`` stay: they go to the
team's project (or to the team project that ``?project=`` names).
"""

from fastapi import APIRouter, Request, Response

from evenbeam.agents import (
    AgentCreate,
    AgentRecord,
    AgentUpdate,
    MemberSet,
    RegistryService,
    StageChange,
    TeamCreate,
    TeamRecord,
    TeamUpdate,
    VersionCreated,
    VersionRecord,
    VersionSpec,
)
from evenbeam.auth import Authenticator

from .project_address import ProjectAddress

AGENT = "/agents/{agent}"
VERSION = AGENT + "/versions/{number}"
TEAM = "/teams/{team}"


class AgentRoutes:
    def __init__(self, service: RegistryService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self._address = ProjectAddress(service, authenticator)
        self.router = APIRouter(prefix="/api/v1", tags=["agents"])
        teams = [
            ("/teams", self.create_team, "POST", TeamRecord, 201),
            ("/teams", self.list_teams, "GET", list[TeamRecord], 200),
            (TEAM, self.update_team, "PATCH", TeamRecord, 200),
            (TEAM + "/members/{username}", self.set_member, "PUT", TeamRecord, 200),
            (TEAM + "/members/{username}", self.remove_member, "DELETE", None, 204),
        ]
        agents = [
            ("/agents", self.create_agent, "POST", AgentRecord, 201),
            ("/agents", self.list_agents, "GET", list[AgentRecord], 200),
            (AGENT, self.get_agent, "GET", AgentRecord, 200),
            (AGENT, self.update_agent, "PATCH", AgentRecord, 200),
            (AGENT + "/versions", self.create_version, "POST", VersionCreated, 201),
            (AGENT + "/versions", self.list_versions, "GET", list[VersionRecord], 200),
            (VERSION, self.get_version, "GET", VersionRecord, 200),
            (VERSION + "/stage", self.change_stage, "POST", VersionRecord, 200),
        ]
        for path, endpoint, method, model, status in teams + agents:
            self._add(path, endpoint, method, model, status)
        # The old team addresses of the agent routes.
        for path, endpoint, method, model, status in agents:
            self._add(TEAM + path, endpoint, method, model, status)

    def _add(self, path, endpoint, method, model, status) -> None:
        self.router.add_api_route(
            path, endpoint, methods=[method], response_model=model, status_code=status
        )

    async def create_team(self, body: TeamCreate, request: Request) -> TeamRecord:
        return await self._service.create_team(
            await self._auth.principal(request), body
        )

    async def list_teams(self, request: Request) -> list[TeamRecord]:
        return await self._service.list_teams(await self._auth.principal(request))

    async def update_team(
        self, team: str, body: TeamUpdate, request: Request
    ) -> TeamRecord:
        return await self._service.update_team(
            await self._auth.principal(request), team, body
        )

    async def set_member(
        self, team: str, username: str, body: MemberSet, request: Request
    ) -> TeamRecord:
        return await self._service.set_member(
            await self._auth.principal(request), team, username, body.role.value
        )

    async def remove_member(self, team: str, username: str, request: Request) -> None:
        await self._service.remove_member(
            await self._auth.principal(request), team, username
        )

    async def create_agent(
        self, body: AgentCreate, request: Request, project: str | None = None
    ) -> AgentRecord:
        return await self._service.create_agent(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            body,
        )

    async def list_agents(
        self, request: Request, project: str | None = None
    ) -> list[AgentRecord]:
        """The agents of ``?project=``; without it, of every project."""
        return await self._service.list_agents(
            await self._auth.principal(request),
            await self._address.slug(request, project),
        )

    async def update_agent(
        self,
        agent: str,
        body: AgentUpdate,
        request: Request,
        project: str | None = None,
    ) -> AgentRecord:
        return await self._service.update_agent(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            agent,
            body,
        )

    async def get_agent(
        self, agent: str, request: Request, project: str | None = None
    ) -> AgentRecord:
        return await self._service.get_agent(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            agent,
        )

    async def create_version(
        self,
        agent: str,
        body: VersionSpec,
        request: Request,
        response: Response,
        project: str | None = None,
    ) -> VersionCreated:
        """201 for a new version; 200 when the same spec already has one."""
        created = await self._service.create_version(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            agent,
            body,
        )
        if not created.created:
            response.status_code = 200
        return created

    async def list_versions(
        self, agent: str, request: Request, project: str | None = None
    ) -> list[VersionRecord]:
        return await self._service.list_versions(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            agent,
        )

    async def get_version(
        self, agent: str, number: int, request: Request, project: str | None = None
    ) -> VersionRecord:
        return await self._service.get_version(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            agent,
            number,
        )

    async def change_stage(
        self,
        agent: str,
        number: int,
        body: StageChange,
        request: Request,
        project: str | None = None,
    ) -> VersionRecord:
        return await self._service.change_stage(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            agent,
            number,
            body,
        )
