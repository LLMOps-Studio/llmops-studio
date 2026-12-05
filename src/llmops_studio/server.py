"""FastAPI application assembly.

``StudioApp`` connects the parts: database, node catalog, run service, the
route groups and one error format. ``llmops_studio.app:app`` is the
instance that uvicorn serves.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from llmops_studio.auth import Authenticator
from llmops_studio.config.settings import StudioConfig
from llmops_studio.db import Migrator
from llmops_studio.engine import NodeCatalog
from llmops_studio.errors import StudioError
from llmops_studio.routes import (
    AdminRoutes,
    AgentRoutes,
    AuthRoutes,
    FleetRoutes,
    GateRoutes,
    NodeRoutes,
    RunRoutes,
    SystemRoutes,
)
from llmops_studio.runs import RunEventStream
from llmops_studio.services import StudioServices

logger = logging.getLogger(__name__)


class StudioApp(StudioServices):
    """The parts of studio-core with the HTTP API on top."""

    TITLE = "LLMOps Studio API"
    VERSION = "1.0.0"

    def __init__(
        self,
        config: StudioConfig | None = None,
        catalog: NodeCatalog | None = None,
    ) -> None:
        super().__init__(config, catalog)
        self.authenticator = Authenticator(self.auth, self.config.cookie_secure)
        self.stream = RunEventStream(self.broker, self.store)

    @classmethod
    def create(cls) -> FastAPI:
        """The production app: settings from the environment, with the
        routes of the old engine that the current UI still calls."""
        return cls().build(legacy=True)

    def build(self, legacy: bool = False) -> FastAPI:
        app = FastAPI(
            title=self.TITLE,
            description="Workflow engine, run records and release gates",
            version=self.VERSION,
            lifespan=self._lifespan,
        )
        app.add_middleware(
            CORSMiddleware,
            allow_origins=self.config.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        app.add_exception_handler(StudioError, self._studio_error)

        legacy_node_types: list[str] = []
        if legacy:
            legacy_node_types = self._include_legacy(app)
        for routes in (
            SystemRoutes(self.system, self.authenticator),
            AuthRoutes(self.auth, self.authenticator, self.policy),
            AdminRoutes(self.auth, self.audit, self.authenticator, self.policy),
            AgentRoutes(self.registry, self.authenticator),
            GateRoutes(self.gates, self.authenticator),
            FleetRoutes(self.fleet, self.authenticator),
            NodeRoutes(self.catalog, self.authenticator, legacy_node_types),
            RunRoutes(self.runs, self.stream, self.authenticator, self.policy),
        ):
            app.include_router(routes.router)
        return app

    @staticmethod
    def _include_legacy(app: FastAPI) -> list[str]:
        """Old engine routes (/run-dag, /projects, /models, /dashboard) and
        Prometheus metrics. Imported here because they load every lab
        package; they move to the new engine in phase C."""
        from llmops_common.observability.instrumentation import instrument_app

        from llmops_studio import api as legacy_api

        instrument_app(app)
        app.include_router(legacy_api.router)
        return list(legacy_api.engine.node_registry)

    @asynccontextmanager
    async def _lifespan(self, _: FastAPI) -> AsyncIterator[None]:
        # Alembic runs its own event loop, so it runs in a thread.
        await asyncio.to_thread(Migrator(self.config.database_url).upgrade)
        if self.config.admin_username and self.config.admin_password:
            await self.auth.ensure_admin(
                self.config.admin_username, self.config.admin_password
            )
        if self.inline:
            # Inline runs end with the process that executed them.
            closed = await self.runner.recover("studio-core stopped during the run")
            if closed:
                logger.warning("closed %d run(s) left by the last process", closed)
        try:
            yield
        finally:
            await self.close()

    @staticmethod
    async def _studio_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StudioError)
        return JSONResponse(
            status_code=exc.status, content=exc.to_body(), headers=exc.headers
        )
