"""The fleet view: ``/api/v1/fleet``."""

from fastapi import APIRouter, Request

from llmops_studio.auth import Authenticator
from llmops_studio.fleet import FleetEntry, FleetService


class FleetRoutes:
    def __init__(self, service: FleetService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["fleet"])
        self.router.add_api_route(
            "/fleet", self.fleet, methods=["GET"], response_model=list[FleetEntry]
        )

    async def fleet(
        self, request: Request, project: str | None = None
    ) -> list[FleetEntry]:
        """Production and candidate versions of the agents the user can read,
        each with its latest gate run and its figures. ``?project=`` shows
        one project; without it (or ``*``), every project."""
        return await self._service.fleet(await self._auth.principal(request), project)
