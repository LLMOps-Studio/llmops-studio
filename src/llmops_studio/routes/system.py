"""Service health: ``/health``; system status: ``/api/v1/system/status``."""

from fastapi import APIRouter, Request

from llmops_studio.auth import Authenticator
from llmops_studio.system import SystemStatus, SystemStatusService


class SystemRoutes:
    def __init__(
        self, service: SystemStatusService, authenticator: Authenticator
    ) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(tags=["system"])
        self.router.add_api_route("/health", self.health, methods=["GET"])
        self.router.add_api_route(
            "/api/v1/system/status",
            self.status,
            methods=["GET"],
            response_model=SystemStatus,
        )

    async def health(self) -> dict[str, str]:
        return {"status": "healthy", "service": "llmops-studio"}

    async def status(self, request: Request) -> SystemStatus:
        """Gateway reachability and egress mode, executor and run queue."""
        await self._auth.principal(request)
        return await self._service.status()
