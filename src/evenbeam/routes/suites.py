"""Own gates and check services: ``/api/v1/projects/{project}/...``."""

from fastapi import APIRouter, Request

from evenbeam.auth import Authenticator
from evenbeam.gates import (
    OwnSuite,
    OwnSuiteReturn,
    OwnSuiteSave,
    OwnSuiteService,
    SuiteTrialRow,
)
from evenbeam.judging import (
    CheckServiceCreated,
    CheckServiceRecord,
    CheckServiceSave,
    ServiceDirectory,
    ServiceTrial,
    Verdict,
)


class OwnSuiteRoutes:
    SUITE = "/projects/{project}/suites/{name}"
    SERVICE = "/projects/{project}/check-services/{name}"

    def __init__(
        self,
        suites: OwnSuiteService,
        services: ServiceDirectory,
        authenticator: Authenticator,
    ) -> None:
        self._suites = suites
        self._services = services
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["gates"])
        for path, endpoint, method, model, status in (
            ("/projects/{project}/suites", self.suites, "GET", list[OwnSuite], 200),
            (self.SUITE, self.suite, "GET", OwnSuite, 200),
            (self.SUITE, self.save_suite, "PUT", OwnSuite, 200),
            (self.SUITE, self.remove_suite, "DELETE", None, 204),
            (self.SUITE + "/trial", self.trial, "GET", list[SuiteTrialRow], 200),
            (self.SUITE + "/propose", self.propose, "POST", OwnSuite, 200),
            (self.SUITE + "/return", self.give_back, "POST", OwnSuite, 200),
            (self.SUITE + "/publish", self.publish, "POST", OwnSuite, 200),
            (
                "/projects/{project}/check-services",
                self.services,
                "GET",
                list[CheckServiceRecord],
                200,
            ),
            (self.SERVICE, self.save_service, "PUT", CheckServiceCreated, 200),
            (
                self.SERVICE,
                self.remove_service,
                "DELETE",
                list[CheckServiceRecord],
                200,
            ),
            (self.SERVICE + "/test", self.test_service, "POST", Verdict, 200),
        ):
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def suites(self, project: str, request: Request) -> list[OwnSuite]:
        """The gates that the project made; ``*``: of every project you read."""
        return await self._suites.list(await self._auth.principal(request), project)

    async def suite(self, project: str, name: str, request: Request) -> OwnSuite:
        return await self._suites.get(
            await self._auth.principal(request), project, name
        )

    async def save_suite(
        self, project: str, name: str, body: OwnSuiteSave, request: Request
    ) -> OwnSuite:
        """Make or change a draft (engineer or more). Audit: suite.save."""
        return await self._suites.save(
            await self._auth.principal(request), project, name, body
        )

    async def remove_suite(self, project: str, name: str, request: Request) -> None:
        """Delete a gate that no agent uses (lead). Audit: suite.remove."""
        await self._suites.remove(await self._auth.principal(request), project, name)

    async def trial(
        self, project: str, name: str, request: Request
    ) -> list[SuiteTrialRow]:
        """The verdict of the last versions with the limits of the draft."""
        return await self._suites.trial(
            await self._auth.principal(request), project, name
        )

    async def propose(self, project: str, name: str, request: Request) -> OwnSuite:
        """Ask a lead to publish the draft. Audit: suite.propose."""
        return await self._suites.propose(
            await self._auth.principal(request), project, name
        )

    async def give_back(
        self, project: str, name: str, body: OwnSuiteReturn, request: Request
    ) -> OwnSuite:
        """Give a proposal back with a comment (lead). Audit: suite.give_back."""
        return await self._suites.give_back(
            await self._auth.principal(request), project, name, body.reason
        )

    async def publish(self, project: str, name: str, request: Request) -> OwnSuite:
        """Publish the draft as the next version (lead). Audit: suite.publish."""
        return await self._suites.publish(
            await self._auth.principal(request), project, name
        )

    async def services(
        self, project: str, request: Request
    ) -> list[CheckServiceRecord]:
        return await self._services.list(await self._auth.principal(request), project)

    async def save_service(
        self, project: str, name: str, body: CheckServiceSave, request: Request
    ) -> CheckServiceCreated:
        """Add a check service (lead). The answer has the signing key, once.
        No request goes out before an admin allows the address."""
        return await self._services.save(
            await self._auth.principal(request), project, name, body.url
        )

    async def remove_service(
        self, project: str, name: str, request: Request
    ) -> list[CheckServiceRecord]:
        return await self._services.remove(
            await self._auth.principal(request), project, name
        )

    async def test_service(
        self, project: str, name: str, body: ServiceTrial, request: Request
    ) -> Verdict:
        """Send one made-up answer to the service."""
        return await self._services.trial(
            await self._auth.principal(request), project, name, body
        )
