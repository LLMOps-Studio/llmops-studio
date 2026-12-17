"""Gate runs and suites: ``/api/v1/.../gates``, ``/api/v1/gates``, ``/api/v1/suites``."""

from fastapi import APIRouter, Query, Request

from llmops_studio.auth import Authenticator
from llmops_studio.gates import (
    GateComparison,
    GateRequest,
    GateRunRecord,
    GateService,
    GateSettings,
    GateSettingsService,
    GateSettingsView,
    SuiteDetail,
)

AGENT = "/teams/{team}/agents/{agent}"
VERSION = AGENT + "/versions/{number}"


class GateRoutes:
    def __init__(
        self,
        service: GateService,
        settings: GateSettingsService,
        authenticator: Authenticator,
    ) -> None:
        self._service = service
        self._settings = settings
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["gates"])
        routes = [
            (VERSION + "/gates", self.start, "POST", GateRunRecord, 202),
            (VERSION + "/gates", self.list_gates, "GET", list[GateRunRecord], 200),
            ("/gates", self.recent_gates, "GET", list[GateRunRecord], 200),
            ("/gates/compare", self.compare, "GET", GateComparison, 200),
            ("/gates/{gate_id}", self.get_gate, "GET", GateRunRecord, 200),
            (AGENT + "/gate-settings", self.get_settings, "GET", GateSettingsView, 200),
            (AGENT + "/gate-settings", self.put_settings, "PUT", GateSettingsView, 200),
            ("/suites", self.list_suites, "GET", list[str], 200),
            ("/suites/{name}", self.get_suite, "GET", SuiteDetail, 200),
        ]
        for path, endpoint, method, model, status in routes:
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def start(
        self, team: str, agent: str, number: int, body: GateRequest, request: Request
    ) -> GateRunRecord:
        """Start a gate run. A result for the same inputs returns at once
        with ``reused: true``; poll ``/gates/{id}`` or the run's events."""
        return await self._service.start(
            await self._auth.principal(request), team, agent, number, body
        )

    async def list_gates(
        self, team: str, agent: str, number: int, request: Request
    ) -> list[GateRunRecord]:
        return await self._service.history(
            await self._auth.principal(request), team, agent, number
        )

    async def recent_gates(
        self, request: Request, limit: int = Query(default=50, ge=1, le=200)
    ) -> list[GateRunRecord]:
        return await self._service.recent(await self._auth.principal(request), limit)

    async def compare(
        self, request: Request, a: int = Query(), b: int = Query()
    ) -> GateComparison:
        """Two gate runs: the version spec fields that differ, and the results
        of the nodes with the same id (rates, latency, verdict)."""
        return await self._service.compare(await self._auth.principal(request), a, b)

    async def get_gate(self, gate_id: int, request: Request) -> GateRunRecord:
        return await self._service.get(await self._auth.principal(request), gate_id)

    async def list_suites(self, request: Request) -> list[str]:
        await self._auth.principal(request)
        return self._service.suite_names()

    async def get_suite(self, name: str, request: Request) -> SuiteDetail:
        """The suite file, parsed, with the hash that gate results carry."""
        await self._auth.principal(request)
        return self._service.suite(name)

    async def get_settings(
        self, team: str, agent: str, request: Request
    ) -> GateSettingsView:
        """The dataset and thresholds that the agent's gates use."""
        return await self._settings.get(
            await self._auth.principal(request), team, agent
        )

    async def put_settings(
        self, team: str, agent: str, body: GateSettings, request: Request
    ) -> GateSettingsView:
        """Set the dataset and tighten thresholds. A value that loosens the
        suite is refused with 422."""
        return await self._settings.put(
            await self._auth.principal(request), team, agent, body
        )
