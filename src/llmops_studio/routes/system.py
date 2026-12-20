"""Service health, system status and the model list of the gateway."""

from fastapi import APIRouter, Query, Request

from llmops_studio.auth import Authenticator
from llmops_studio.providers import ProviderService
from llmops_studio.system import ModelList, SystemStatus, SystemStatusService


class SystemRoutes:
    def __init__(
        self,
        service: SystemStatusService,
        providers: ProviderService,
        authenticator: Authenticator,
    ) -> None:
        self._service = service
        self._providers = providers
        self._auth = authenticator
        self.router = APIRouter(tags=["system"])
        self.router.add_api_route("/health", self.health, methods=["GET"])
        self.router.add_api_route(
            "/api/v1/system/status",
            self.status,
            methods=["GET"],
            response_model=SystemStatus,
        )
        self.router.add_api_route(
            "/api/v1/models", self.models, methods=["GET"], response_model=ModelList
        )

    async def health(self) -> dict[str, str]:
        return {"status": "healthy", "service": "llmops-studio"}

    async def status(self, request: Request) -> SystemStatus:
        """Gateway reachability and egress mode, executor and run queue."""
        await self._auth.principal(request)
        return await self._service.status()

    async def models(
        self, request: Request, project: str | None = Query(default=None)
    ) -> ModelList:
        """Models of the gateway, for model pickers in the UI. With
        ``project``: only the models of providers that it may use."""
        principal = await self._auth.principal(request)
        found = await self._service.models()
        if project is None:
            return found
        allowed = await self._providers.models_in(principal, project, found.models)
        return found.model_copy(update={"models": allowed})
