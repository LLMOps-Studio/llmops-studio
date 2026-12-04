"""FastAPI application assembly.

``StudioApp`` connects the parts: database, node catalog, run service, the
route groups and one error format. ``llmops_studio.app:app`` is the
instance that uvicorn serves.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from llmops_studio.agents import RegistryService
from llmops_studio.audit import AuditLog
from llmops_studio.auth import AccessPolicy, Authenticator, AuthService
from llmops_studio.client.gateway import GatewayChatClient
from llmops_studio.config.settings import StudioConfig
from llmops_studio.db import Database, Migrator
from llmops_studio.engine import NodeCatalog
from llmops_studio.errors import StudioError
from llmops_studio.gates import GateService, SuiteStore
from llmops_studio.nodes import StudioCatalog
from llmops_studio.routes import (
    AdminRoutes,
    AgentRoutes,
    AuthRoutes,
    GateRoutes,
    NodeRoutes,
    RunRoutes,
    SystemRoutes,
)
from llmops_studio.runs import (
    InMemoryEventBroker,
    RunEventStream,
    RunService,
    RunStore,
)


class StudioApp:
    TITLE = "LLMOps Studio API"
    VERSION = "1.0.0"

    def __init__(
        self,
        config: StudioConfig | None = None,
        catalog: NodeCatalog | None = None,
    ) -> None:
        self.config = config or StudioConfig.from_env()
        self.chat_client = GatewayChatClient.from_env()
        self.catalog = catalog or StudioCatalog.build(
            {"chat_client": self.chat_client, "datasets_dir": self.config.datasets_dir}
        )
        self.database = Database(self.config.database_url)
        self.audit = AuditLog(self.database)
        self.auth = AuthService(self.database, self.audit)
        self.policy = AccessPolicy.load()
        self.authenticator = Authenticator(self.auth, self.config.cookie_secure)
        self.registry = RegistryService(self.database, self.policy)
        store = RunStore(self.database)
        broker = InMemoryEventBroker()
        self.runs = RunService(self.catalog, store, broker)
        self.stream = RunEventStream(broker, store)
        self.gates = GateService(
            self.database,
            self.policy,
            SuiteStore(self.config.suites_dir, self.config.datasets_dir),
            self.runs,
        )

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
            SystemRoutes(),
            AuthRoutes(self.auth, self.authenticator, self.policy),
            AdminRoutes(self.auth, self.audit, self.authenticator, self.policy),
            AgentRoutes(self.registry, self.authenticator),
            GateRoutes(self.gates, self.authenticator),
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
        try:
            yield
        finally:
            await self.runs.stop()
            await self.chat_client.close()
            await self.database.close()

    @staticmethod
    async def _studio_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StudioError)
        return JSONResponse(
            status_code=exc.status, content=exc.to_body(), headers=exc.headers
        )
