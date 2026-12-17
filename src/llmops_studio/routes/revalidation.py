"""The nightly check: ``/api/v1/revalidation``."""

from fastapi import APIRouter, Query, Request

from llmops_studio.auth import Authenticator
from llmops_studio.revalidation import (
    NightReport,
    NightSummary,
    PendingChange,
    RevalidationService,
)


class RevalidationRoutes:
    def __init__(
        self, service: RevalidationService, authenticator: Authenticator
    ) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/revalidation", tags=["revalidation"])
        self.router.add_api_route(
            "/nights",
            self.nights,
            methods=["GET"],
            response_model=list[NightSummary],
        )
        self.router.add_api_route(
            "/nights",
            self.start,
            methods=["POST"],
            response_model=NightReport,
            status_code=201,
        )
        self.router.add_api_route(
            "/nights/{night_id}",
            self.report,
            methods=["GET"],
            response_model=NightReport,
        )
        self.router.add_api_route(
            "/preview",
            self.preview,
            methods=["GET"],
            response_model=list[PendingChange],
        )

    async def nights(
        self, request: Request, limit: int = Query(default=30, ge=1, le=365)
    ) -> list[NightSummary]:
        """The last nightly checks, newest first. The counts include only
        the projects whose gates the user reads."""
        return await self._service.nights(await self._auth.principal(request), limit)

    async def start(self, request: Request) -> NightReport:
        """Run the nightly check now (platform admin). The gates that it
        starts run in the background; their verdicts appear in the report."""
        return await self._service.night(await self._auth.principal(request))

    async def report(self, night_id: int, request: Request) -> NightReport:
        """One check: for each production version the gate that ran and
        why, or why the last result stays."""
        return await self._service.report(await self._auth.principal(request), night_id)

    async def preview(
        self, request: Request, project: str | None = None
    ) -> list[PendingChange]:
        """Production versions whose inputs differ now from their last
        gate (the next check runs them). ``?project=`` shows one project."""
        return await self._service.pending(await self._auth.principal(request), project)
