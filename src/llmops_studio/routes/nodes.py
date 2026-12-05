"""Node catalog and workflow validation: ``/api/v1/nodes``, ``/api/v1/workflows``."""

from typing import Any

from fastapi import APIRouter, Request

from llmops_studio.auth import Authenticator
from llmops_studio.engine import (
    NodeCatalog,
    ValidationIssue,
    Workflow,
    WorkflowValidator,
)


class NodeRoutes:
    def __init__(
        self,
        catalog: NodeCatalog,
        authenticator: Authenticator,
    ) -> None:
        self._catalog = catalog
        self._auth = authenticator
        self._validator = WorkflowValidator(catalog)
        self.router = APIRouter(prefix="/api/v1", tags=["nodes"])
        self.router.add_api_route("/nodes", self.list_nodes, methods=["GET"])
        self.router.add_api_route(
            "/workflows/validate", self.validate_workflow, methods=["POST"]
        )

    async def list_nodes(self, request: Request) -> list[dict[str, Any]]:
        """Node specs with their ports and config JSON Schema: the palette
        and the config forms of the canvas."""
        await self._auth.principal(request)
        return self._catalog.describe()

    async def validate_workflow(
        self, workflow: Workflow, request: Request
    ) -> dict[str, Any]:
        await self._auth.principal(request)
        issues: list[ValidationIssue] = self._validator.validate(workflow)
        return {"valid": not issues, "issues": [issue.model_dump() for issue in issues]}
