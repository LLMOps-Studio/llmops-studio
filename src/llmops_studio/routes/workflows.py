"""Saved Studio workflows of the project: ``/api/v1/workflows``."""

from fastapi import APIRouter, Request

from llmops_studio.auth import Authenticator
from llmops_studio.workflows import (
    WorkflowCreate,
    WorkflowDetail,
    WorkflowRecord,
    WorkflowSave,
    WorkflowStore,
    WorkflowVersionCreated,
    WorkflowVersionDetail,
)


class WorkflowRoutes:
    def __init__(self, store: WorkflowStore, authenticator: Authenticator) -> None:
        self._store = store
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])
        routes = [
            ("", self.list_workflows, "GET", list[WorkflowRecord], 200),
            ("", self.create, "POST", WorkflowDetail, 201),
            ("/{workflow_id}", self.get_workflow, "GET", WorkflowDetail, 200),
            (
                "/{workflow_id}/versions",
                self.add_version,
                "POST",
                WorkflowVersionCreated,
                201,
            ),
            (
                "/{workflow_id}/versions/{number}",
                self.version,
                "GET",
                WorkflowVersionDetail,
                200,
            ),
        ]
        for path, endpoint, method, model, status in routes:
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def list_workflows(
        self, request: Request, project: str | None = None
    ) -> list[WorkflowRecord]:
        """The saved workflows of ``?project=`` (without it, of every
        project) with their newest version."""
        return await self._store.all(await self._auth.principal(request), project)

    async def create(
        self, body: WorkflowCreate, request: Request, project: str | None = None
    ) -> WorkflowDetail:
        """A new saved workflow, named after the workflow, as version 1, in
        ``?project=`` (default: the user's personal project)."""
        return await self._store.create(
            await self._auth.principal(request), body, project
        )

    async def get_workflow(self, workflow_id: int, request: Request) -> WorkflowDetail:
        return await self._store.get(await self._auth.principal(request), workflow_id)

    async def add_version(
        self, workflow_id: int, body: WorkflowSave, request: Request
    ) -> WorkflowVersionCreated:
        """A new version; the same workflow returns the existing one with
        ``created: false``. The layout alone does not make a version."""
        return await self._store.add_version(
            await self._auth.principal(request), workflow_id, body
        )

    async def version(
        self, workflow_id: int, number: int, request: Request
    ) -> WorkflowVersionDetail:
        """One version: the workflow, its YAML and the node positions."""
        return await self._store.version(
            await self._auth.principal(request), workflow_id, number
        )
