"""Providers page of the platform admin: ``/api/v1/admin/providers``,
``/api/v1/admin/egress`` and ``/api/v1/admin/prices``."""

from fastapi import APIRouter, Request

from llmops_studio.auth import Authenticator
from llmops_studio.providers import (
    EgressChange,
    PriceList,
    ProviderAccess,
    ProviderAccessChange,
    ProviderReport,
    ProviderService,
)


class ProviderRoutes:
    def __init__(self, service: ProviderService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
        self.router.add_api_route(
            "/providers", self.providers, methods=["GET"], response_model=ProviderReport
        )
        self.router.add_api_route(
            "/egress", self.set_egress, methods=["PUT"], response_model=ProviderReport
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
        """Replace the egress allowlist of the gateway (audit: gateway.egress)."""
        return await self._service.set_allowlist(
            await self._auth.principal(request), body
        )

    async def prices(self, request: Request) -> PriceList:
        return await self._service.prices(await self._auth.principal(request))

    async def set_prices(self, body: PriceList, request: Request) -> PriceList:
        """Set the price per 1M tokens of providers (audit: provider.prices)."""
        return await self._service.set_prices(await self._auth.principal(request), body)

    async def access(self, request: Request) -> list[ProviderAccess]:
        """The providers that only some projects may use."""
        return await self._service.access(await self._auth.principal(request))

    async def set_access(
        self, provider: str, body: ProviderAccessChange, request: Request
    ) -> list[ProviderAccess]:
        """Open a provider to some projects only, or to every project
        (``projects`` null). Audit: provider.projects."""
        return await self._service.set_access(
            await self._auth.principal(request), provider, body
        )
