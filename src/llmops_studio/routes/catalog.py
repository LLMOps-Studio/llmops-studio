"""Datasets, prompts and observability: ``/api/v1/datasets`` and more."""

from fastapi import APIRouter, Query, Request

from llmops_studio.auth import Authenticator
from llmops_studio.catalog import (
    DatasetCatalog,
    DatasetSample,
    DatasetSummary,
    PromptCatalog,
    PromptEntry,
)
from llmops_studio.observability import ObservabilityReport, ObservabilityService


class CatalogRoutes:
    def __init__(
        self,
        datasets: DatasetCatalog,
        prompts: PromptCatalog,
        observability: ObservabilityService,
        authenticator: Authenticator,
    ) -> None:
        self._datasets = datasets
        self._prompts = prompts
        self._observability = observability
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["catalog"])
        self.router.add_api_route(
            "/datasets",
            self.datasets,
            methods=["GET"],
            response_model=list[DatasetSummary],
        )
        self.router.add_api_route(
            "/datasets/sample",
            self.sample,
            methods=["GET"],
            response_model=DatasetSample,
        )
        self.router.add_api_route(
            "/prompts", self.prompts, methods=["GET"], response_model=list[PromptEntry]
        )
        self.router.add_api_route(
            "/observability",
            self.observability,
            methods=["GET"],
            response_model=ObservabilityReport,
        )

    async def datasets(self, request: Request) -> list[DatasetSummary]:
        """The JSONL files under the datasets directory, with their hash and
        the suites that read them."""
        await self._auth.principal(request)
        return self._datasets.all()

    async def sample(
        self,
        request: Request,
        path: str = Query(description="Path under the datasets directory"),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> DatasetSample:
        """The first rows of one dataset."""
        await self._auth.principal(request)
        return self._datasets.sample(path, limit)

    async def prompts(self, request: Request) -> list[PromptEntry]:
        """The prompts of the agent versions the user can read."""
        return await self._prompts.all(await self._auth.principal(request))

    async def observability(self, request: Request) -> ObservabilityReport:
        """Gateway latency percentiles by key and model, token counts,
        rejections and the run queue."""
        await self._auth.principal(request)
        return await self._observability.report()
