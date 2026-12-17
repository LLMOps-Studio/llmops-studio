"""The fleet view: ``/api/v1/fleet``."""

from fastapi import APIRouter, Query, Request, Response

from llmops_studio.agents import AgentType
from llmops_studio.auth import Authenticator
from llmops_studio.fleet import FleetEntry, FleetFilter, FleetService


class FleetRoutes:
    # The header with the count of all matching entries, for the pages.
    TOTAL_HEADER = "X-Total-Count"

    def __init__(self, service: FleetService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["fleet"])
        self.router.add_api_route(
            "/fleet", self.fleet, methods=["GET"], response_model=list[FleetEntry]
        )

    async def fleet(
        self,
        request: Request,
        response: Response,
        project: str | None = None,
        agent_type: AgentType | None = None,
        verdict: str | None = None,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=500, ge=1, le=500),
    ) -> list[FleetEntry]:
        """Production and candidate versions of the agents the user can read,
        each with its latest gate run and its figures. ``?project=`` shows
        one project; without it (or ``*``), every project. ``agent_type``
        and ``verdict`` (PASS, FAIL, ERROR, ``none``) filter the entries;
        ``offset`` and ``limit`` give one page, and the X-Total-Count header
        the count of all matching entries."""
        page = await self._service.page(
            await self._auth.principal(request),
            project,
            FleetFilter(agent_type=agent_type, verdict=verdict),
            offset,
            limit,
        )
        response.headers[self.TOTAL_HEADER] = str(page.total)
        return page.entries
