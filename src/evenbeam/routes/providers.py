"""Providers page of the platform admin: ``/api/v1/admin/providers``,
``/api/v1/admin/models``, ``/api/v1/admin/ollama``, ``/api/v1/admin/egress``
and ``/api/v1/admin/prices``."""

from fastapi import APIRouter, Request

from evenbeam.auth import Authenticator
from evenbeam.providers import (
    EgressChange,
    ModelAdd,
    OllamaChange,
    OllamaReport,
    PriceList,
    ProjectName,
    ProviderAccess,
    ProviderAccessChange,
    ProviderAdd,
    ProviderKeyChange,
    ProviderReport,
    ProviderService,
    UpstreamModels,
)


class ProviderRoutes:
    def __init__(self, service: ProviderService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
        changes = [
            ("/providers", self.providers, "GET", ProviderReport),
            ("/egress", self.set_egress, "PUT", ProviderReport),
            ("/providers/{name}", self.add_provider, "PUT", ProviderReport),
            ("/providers/{name}", self.remove_provider, "DELETE", ProviderReport),
            ("/providers/{name}/key", self.set_key, "PUT", ProviderReport),
            ("/providers/{name}/key", self.remove_key, "DELETE", ProviderReport),
            ("/providers/{name}/models", self.upstream_models, "GET", UpstreamModels),
            ("/models", self.add_model, "POST", ProviderReport),
            ("/models/{name:path}", self.remove_model, "DELETE", ProviderReport),
            ("/ollama", self.ollama, "GET", OllamaReport),
            ("/ollama", self.set_ollama, "PUT", OllamaReport),
        ]
        for path, endpoint, method, model in changes:
            self.router.add_api_route(
                path, endpoint, methods=[method], response_model=model
            )
        self.router.add_api_route(
            "/prices", self.prices, methods=["GET"], response_model=PriceList
        )
        self.router.add_api_route(
            "/provider-access",
            self.access,
            methods=["GET"],
            response_model=list[ProviderAccess],
        )
        self.router.add_api_route(
            "/provider-projects",
            self.project_names,
            methods=["GET"],
            response_model=list[ProjectName],
        )
        self.router.add_api_route(
            "/provider-access/{provider}",
            self.set_access,
            methods=["PUT"],
            response_model=list[ProviderAccess],
        )
        self.router.add_api_route(
            "/prices", self.set_prices, methods=["PUT"], response_model=PriceList
        )

    async def providers(self, request: Request) -> ProviderReport:
        """Providers of the gateway: key set or not (never the key), egress."""
        return await self._service.report(await self._auth.principal(request))

    async def set_egress(self, body: EgressChange, request: Request) -> ProviderReport:
        """Change the egress mode or the allowlist of the gateway (audit:
        gateway.egress). It applies to the next request."""
        return await self._service.set_egress(await self._auth.principal(request), body)

    async def set_key(
        self, name: str, body: ProviderKeyChange, request: Request
    ) -> ProviderReport:
        """Enter the key of a provider. The gateway stores it encrypted; no
        answer shows it again (audit: provider.key.set)."""
        return await self._service.set_key(
            await self._auth.principal(request), name, body.key.get_secret_value()
        )

    async def remove_key(self, name: str, request: Request) -> ProviderReport:
        """Forget the key of the app. A key of the .env file is used again."""
        return await self._service.set_key(
            await self._auth.principal(request), name, None
        )

    async def add_provider(
        self, name: str, body: ProviderAdd, request: Request
    ) -> ProviderReport:
        """Add an OpenAI-compatible server, for example vLLM or LM Studio."""
        return await self._service.add_provider(
            await self._auth.principal(request), name, body.base_url
        )

    async def remove_provider(self, name: str, request: Request) -> ProviderReport:
        """Remove an added server, with its key and its models."""
        return await self._service.remove_provider(
            await self._auth.principal(request), name
        )

    async def upstream_models(self, name: str, request: Request) -> UpstreamModels:
        """The models that a provider offers; this tests its key too."""
        return await self._service.upstream_models(
            await self._auth.principal(request), name
        )

    async def add_model(self, body: ModelAdd, request: Request) -> ProviderReport:
        """Give a model of a provider a name that agents can use."""
        return await self._service.add_model(await self._auth.principal(request), body)

    async def remove_model(self, name: str, request: Request) -> ProviderReport:
        return await self._service.remove_model(
            await self._auth.principal(request), name
        )

    async def ollama(self, request: Request) -> OllamaReport:
        """The Ollama in use, and the ones found on this computer."""
        return await self._service.ollama(await self._auth.principal(request))

    async def set_ollama(self, body: OllamaChange, request: Request) -> OllamaReport:
        """Use the Ollama at an address, without a restart (audit:
        gateway.ollama)."""
        return await self._service.set_ollama(
            await self._auth.principal(request), body.url
        )

    async def prices(self, request: Request) -> PriceList:
        return await self._service.prices(await self._auth.principal(request))

    async def set_prices(self, body: PriceList, request: Request) -> PriceList:
        """Set the price per 1M tokens of providers (audit: provider.prices)."""
        return await self._service.set_prices(await self._auth.principal(request), body)

    async def access(self, request: Request) -> list[ProviderAccess]:
        """The providers that only some projects may use."""
        return await self._service.access(await self._auth.principal(request))

    async def project_names(self, request: Request) -> list[ProjectName]:
        """The names of all projects, to choose who may use a provider."""
        return await self._service.project_names(await self._auth.principal(request))

    async def set_access(
        self, provider: str, body: ProviderAccessChange, request: Request
    ) -> list[ProviderAccess]:
        """Open a provider to some projects only, or to every project
        (``projects`` null). Audit: provider.projects."""
        return await self._service.set_access(
            await self._auth.principal(request), provider, body
        )
