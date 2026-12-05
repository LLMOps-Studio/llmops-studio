"""Agent registry: ``/api/v1/teams/...``."""

from fastapi import APIRouter, Request, Response

from llmops_studio.agents import (
    AgentCreate,
    AgentRecord,
    MemberSet,
    RegistryService,
    StageChange,
    TeamCreate,
    TeamRecord,
    VersionCreated,
    VersionRecord,
    VersionSpec,
)
from llmops_studio.auth import Authenticator

AGENT = "/teams/{team}/agents/{agent}"
VERSION = AGENT + "/versions/{number}"


class AgentRoutes:
    def __init__(self, service: RegistryService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["agents"])
        routes = [
            ("/teams", self.create_team, "POST", TeamRecord, 201),
            ("/teams", self.list_teams, "GET", list[TeamRecord], 200),
            (
                "/teams/{team}/members/{username}",
                self.set_member,
                "PUT",
                TeamRecord,
                200,
            ),
            (
                "/teams/{team}/members/{username}",
                self.remove_member,
                "DELETE",
                None,
                204,
            ),
            ("/teams/{team}/agents", self.create_agent, "POST", AgentRecord, 201),
            ("/teams/{team}/agents", self.list_agents, "GET", list[AgentRecord], 200),
            (AGENT, self.get_agent, "GET", AgentRecord, 200),
            (AGENT + "/versions", self.create_version, "POST", VersionCreated, 201),
            (AGENT + "/versions", self.list_versions, "GET", list[VersionRecord], 200),
            (VERSION, self.get_version, "GET", VersionRecord, 200),
            (VERSION + "/stage", self.change_stage, "POST", VersionRecord, 200),
        ]
        for path, endpoint, method, model, status in routes:
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def create_team(self, body: TeamCreate, request: Request) -> TeamRecord:
        return await self._service.create_team(
            await self._auth.principal(request), body
        )

    async def list_teams(self, request: Request) -> list[TeamRecord]:
        return await self._service.list_teams(await self._auth.principal(request))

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
        self, team: str, body: AgentCreate, request: Request
    ) -> AgentRecord:
        return await self._service.create_agent(
            await self._auth.principal(request), team, body
        )

    async def list_agents(self, team: str, request: Request) -> list[AgentRecord]:
        return await self._service.list_agents(
            await self._auth.principal(request), team
        )

    async def get_agent(self, team: str, agent: str, request: Request) -> AgentRecord:
        return await self._service.get_agent(
            await self._auth.principal(request), team, agent
        )

    async def create_version(
        self,
        team: str,
        agent: str,
        body: VersionSpec,
        request: Request,
        response: Response,
    ) -> VersionCreated:
        """201 for a new version; 200 when the same spec already has one."""
        created = await self._service.create_version(
            await self._auth.principal(request), team, agent, body
        )
        if not created.created:
            response.status_code = 200
        return created

    async def list_versions(
        self, team: str, agent: str, request: Request
    ) -> list[VersionRecord]:
        return await self._service.list_versions(
            await self._auth.principal(request), team, agent
        )

    async def get_version(
        self, team: str, agent: str, number: int, request: Request
    ) -> VersionRecord:
        return await self._service.get_version(
            await self._auth.principal(request), team, agent, number
        )

    async def change_stage(
        self, team: str, agent: str, number: int, body: StageChange, request: Request
    ) -> VersionRecord:
        return await self._service.change_stage(
            await self._auth.principal(request), team, agent, number, body
        )
