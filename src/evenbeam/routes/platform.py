"""Outside addresses and lab switches of the platform admin."""

from fastapi import APIRouter, Request

from evenbeam.auth import Authenticator
from evenbeam.labpower import LabPowerChange, LabPowerReport, LabPowerService
from evenbeam.outbound import HostDecision, OutboundHost, OutboundService


class PlatformRoutes:
    def __init__(
        self,
        outbound: OutboundService,
        labs: LabPowerService,
        authenticator: Authenticator,
    ) -> None:
        self._outbound = outbound
        self._labs = labs
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
        for path, endpoint, method, model in (
            ("/outbound", self.hosts, "GET", list[OutboundHost]),
            ("/outbound/{host}", self.decide, "PUT", list[OutboundHost]),
            ("/labs", self.labs, "GET", LabPowerReport),
            ("/labs", self.set_labs, "PUT", LabPowerReport),
        ):
            self.router.add_api_route(
                path, endpoint, methods=[method], response_model=model
            )

    async def hosts(self, request: Request) -> list[OutboundHost]:
        """Addresses that checks and messages want to use."""
        return await self._outbound.list(await self._auth.principal(request))

    async def decide(
        self, host: str, body: HostDecision, request: Request
    ) -> list[OutboundHost]:
        """Allow or refuse one. Audit: outbound.allowed, outbound.refused."""
        return await self._outbound.decide(
            await self._auth.principal(request), host, body
        )

    async def labs(self, request: Request) -> LabPowerReport:
        """Each lab: when it runs, and if it runs now."""
        return await self._labs.report(await self._auth.principal(request))

    async def set_labs(self, body: LabPowerChange, request: Request) -> LabPowerReport:
        """Always, when needed or off. It works at once. Audit: labs.power."""
        return await self._labs.change(await self._auth.principal(request), body)
