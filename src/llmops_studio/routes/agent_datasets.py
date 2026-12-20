"""The datasets of one agent: ``/api/v1/agents/{agent}/datasets``."""

from fastapi import APIRouter, Request

from llmops_studio.agents import RegistryService
from llmops_studio.assets.agent_datasets import AgentDatasetService
from llmops_studio.assets.models import AgentDatasetCreate, AgentDatasets
from llmops_studio.auth import Authenticator

from .project_address import ProjectAddress

PATH = "/agents/{agent}/datasets"


class AgentDatasetRoutes:
    def __init__(
        self,
        service: AgentDatasetService,
        registry: RegistryService,
        authenticator: Authenticator,
    ) -> None:
        self._service = service
        self._auth = authenticator
        self._address = ProjectAddress(registry, authenticator)
        self.router = APIRouter(prefix="/api/v1", tags=["datasets"])
        for prefix in ("", "/teams/{team}"):
            self.router.add_api_route(
                prefix + PATH,
                self.of_agent,
                methods=["GET"],
                response_model=AgentDatasets,
            )
            self.router.add_api_route(
                prefix + PATH,
                self.create,
                methods=["POST"],
                response_model=AgentDatasets,
                status_code=201,
            )

    async def of_agent(
        self, agent: str, request: Request, project: str | None = None
    ) -> AgentDatasets:
        """The dataset versions that the agent's gates read, with the number
        of gates and the last verdict of each; the current one first."""
        return await self._service.of_agent(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            agent,
        )

    async def create(
        self,
        agent: str,
        body: AgentDatasetCreate,
        request: Request,
        project: str | None = None,
    ) -> AgentDatasets:
        """A new golden set for the agent: a copy of its suite's dataset in
        the agent's project. The agent's gates read it from now on."""
        return await self._service.create(
            await self._auth.principal(request),
            await self._address.slug(request, project),
            agent,
            body,
        )
