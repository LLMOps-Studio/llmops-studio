"""Message channels of teams and projects."""

from fastapi import APIRouter, Request

from evenbeam.auth import Authenticator
from evenbeam.messages import (
    MessageService,
    ProjectChannel,
    ProjectChannelSave,
    TeamChannel,
    TeamChannelSave,
)


class MessageRoutes:
    TEAM = "/teams/{team}/messages"
    PROJECT = "/projects/{project}/messages"

    def __init__(self, service: MessageService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["messages"])
        for path, endpoint, method, model in (
            (self.TEAM, self.team, "GET", TeamChannel),
            (self.TEAM, self.save_team, "PUT", TeamChannel),
            (self.TEAM + "/test", self.test_team, "POST", TeamChannel),
            (self.PROJECT, self.project, "GET", ProjectChannel),
            (self.PROJECT, self.save_project, "PUT", ProjectChannel),
            (self.PROJECT + "/test", self.test_project, "POST", ProjectChannel),
        ):
            self.router.add_api_route(
                path, endpoint, methods=[method], response_model=model
            )

    async def team(self, team: str, request: Request) -> TeamChannel:
        """The channel of the team: its host only, never the full address."""
        return await self._service.team(await self._auth.principal(request), team)

    async def save_team(
        self, team: str, body: TeamChannelSave, request: Request
    ) -> TeamChannel:
        """Change the channel (lead). An admin must allow a new host once."""
        return await self._service.save_team(
            await self._auth.principal(request), team, body
        )

    async def test_team(self, team: str, request: Request) -> TeamChannel:
        """Send a test message; ``last_error`` says why it did not arrive."""
        return await self._service.test_team(await self._auth.principal(request), team)

    async def project(self, project: str, request: Request) -> ProjectChannel:
        return await self._service.project(await self._auth.principal(request), project)

    async def save_project(
        self, project: str, body: ProjectChannelSave, request: Request
    ) -> ProjectChannel:
        """Team channel, own channel or inbox only (lead)."""
        return await self._service.save_project(
            await self._auth.principal(request), project, body
        )

    async def test_project(self, project: str, request: Request) -> ProjectChannel:
        return await self._service.test_project(
            await self._auth.principal(request), project
        )
