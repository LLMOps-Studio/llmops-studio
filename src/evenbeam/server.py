"""FastAPI application assembly.

``StudioApp`` connects the parts: database, node catalog, run service, the
route groups and one error format. ``evenbeam.app:app`` is the
instance that uvicorn serves.
"""

import asyncio
import functools
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from evenbeam_sdk.observability.instrumentation import instrument_app
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from evenbeam.auth import Authenticator
from evenbeam.config.settings import StudioConfig
from evenbeam.db import Migrator, Sealer
from evenbeam.engine import NodeCatalog
from evenbeam.errors import StudioError
from evenbeam.hardening import BodyLimit, SafeHeaders
from evenbeam.routes import (
    AdminRoutes,
    AgentDatasetRoutes,
    AgentRoutes,
    ArchiveRoutes,
    AssetRoutes,
    AuthRoutes,
    CatalogRoutes,
    FleetRoutes,
    GateRoutes,
    ImportRoutes,
    InviteRoutes,
    LabProxyRoutes,
    MessageRoutes,
    NodeRoutes,
    NoteRoutes,
    OperationRoutes,
    OwnSuiteRoutes,
    PlatformRoutes,
    ProjectRoutes,
    PromptRoutes,
    ProviderRoutes,
    QuotaRoutes,
    RevalidationRoutes,
    RunRoutes,
    SystemRoutes,
    TrialRoutes,
    WorkflowRoutes,
)
from evenbeam.runs import RunEventStream
from evenbeam.services import StudioServices

logger = logging.getLogger(__name__)


class StudioApp(StudioServices):
    """The parts of studio-core with the HTTP API on top."""

    TITLE = "Evenbeam API"
    VERSION = "1.1.0"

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
        """The production app: settings from the environment and
        Prometheus metrics on ``/metrics``."""
        app = cls().build()
        instrument_app(app)
        return app

    def build(self) -> FastAPI:
        app = FastAPI(
            title=self.TITLE,
            description="Workflow engine, run records and release gates",
            version=self.VERSION,
            lifespan=self._lifespan,
        )
        if self.config.cors_origins:
            app.add_middleware(
                CORSMiddleware,
                allow_origins=self.config.cors_origins,
                allow_credentials=True,
                allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
                expose_headers=["X-Total-Count"],
            )
        app.add_middleware(BodyLimit)
        app.add_middleware(SafeHeaders)
        app.add_exception_handler(StudioError, self._studio_error)

        for routes in (
            SystemRoutes(self.system, self.providers, self.authenticator),
            AuthRoutes(
                self.auth,
                self.accounts,
                self.password_links,
                self.authenticator,
                self.policy,
            ),
            AdminRoutes(
                self.auth,
                self.accounts,
                self.password_links,
                self.audit,
                self.authenticator,
                self.policy,
            ),
            InviteRoutes(self.invites, self.auth, self.authenticator, self.policy),
            ProjectRoutes(self.projects, self.authenticator),
            AgentRoutes(self.registry, self.authenticator),
            GateRoutes(
                self.gates,
                self.gate_settings,
                self.agreement,
                self.registry,
                self.authenticator,
            ),
            AgentDatasetRoutes(self.agent_datasets, self.registry, self.authenticator),
            FleetRoutes(self.fleet, self.authenticator),
            RevalidationRoutes(self.revalidation, self.authenticator),
            QuotaRoutes(self.quotas, self.authenticator),
            CatalogRoutes(self.datasets, self.observability, self.authenticator),
            AssetRoutes(self.assets, self.authenticator),
            ImportRoutes(self.imports, self.authenticator),
            PromptRoutes(self.prompt_store, self.prompts, self.authenticator),
            NodeRoutes(self.catalog, self.authenticator),
            RunRoutes(self.runs, self.stream, self.authenticator),
            ArchiveRoutes(self.archive, self.descriptions, self.authenticator),
            WorkflowRoutes(self.workflows, self.authenticator),
            ProviderRoutes(self.providers, self.authenticator),
            OperationRoutes(self.operation, self.queue, self.authenticator),
            TrialRoutes(self.trials, self.authenticator),
            NoteRoutes(self.notes, self.authenticator),
            OwnSuiteRoutes(self.own_suites, self.check_services, self.authenticator),
            MessageRoutes(self.messages, self.authenticator),
            PlatformRoutes(self.outbound, self.lab_power, self.authenticator),
            LabProxyRoutes(self.lab_proxy, self.authenticator),
        ):
            app.include_router(routes.router)
        app.openapi = functools.partial(self._openapi_schema, app)
        return app

    @staticmethod
    def _openapi_schema(app: FastAPI) -> dict[str, Any]:
        """The OpenAPI document with a bearer scheme, so Swagger UI has an
        Authorize button. A bearer API key needs no CSRF token; a session
        cookie still works without it."""
        if app.openapi_schema is None:
            schema = get_openapi(
                title=app.title,
                version=app.version,
                description=app.description,
                routes=app.routes,
            )
            schema.setdefault("components", {}).setdefault("securitySchemes", {})[
                "apiKey"
            ] = {
                "type": "http",
                "scheme": "bearer",
                "description": "An API key from the Access page.",
            }
            schema["security"] = [{"apiKey": []}, {}]
            app.openapi_schema = schema
        return app.openapi_schema

    @asynccontextmanager
    async def _lifespan(self, _: FastAPI) -> AsyncIterator[None]:
        # Alembic runs its own event loop, so it runs in a thread.
        await asyncio.to_thread(Migrator(self.config.database_url).upgrade)
        sealing = asyncio.create_task(self._seal())
        if self.config.admin_username and self.config.admin_password:
            await self.auth.ensure_admin(
                self.config.admin_username, self.config.admin_password
            )
        if self.inline:
            # Inline runs end with the process that executed them.
            closed = await self.runner.recover("studio-core stopped during the run")
            if closed:
                logger.warning("closed %d run(s) left by the last process", closed)
            # Queued runs of the last process start now.
            await self.queue.dispatch()
        try:
            yield
        finally:
            sealing.cancel()
            await asyncio.gather(sealing, return_exceptions=True)
            await self.close()

    async def _seal(self) -> None:
        """Encrypt the rows of an earlier release, behind the first requests."""
        try:
            await Sealer(self.database).run()
        except SQLAlchemyError:
            logger.exception("rows of an earlier release are not encrypted yet")

    @staticmethod
    async def _studio_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StudioError)
        return JSONResponse(
            status_code=exc.status, content=exc.to_body(), headers=exc.headers
        )
