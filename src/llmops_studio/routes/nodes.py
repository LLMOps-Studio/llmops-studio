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
        legacy_node_types: list[str] | None = None,
    ) -> None:
        self._catalog = catalog
        self._auth = authenticator
        self._validator = WorkflowValidator(catalog)
        self._legacy_node_types = legacy_node_types or []
        self.router = APIRouter(prefix="/api/v1", tags=["nodes"])
        self.router.add_api_route("/nodes", self.list_nodes, methods=["GET"])
        self.router.add_api_route(
            "/workflows/validate", self.validate_workflow, methods=["POST"]
        )

    async def list_nodes(self) -> dict[str, Any]:
        """Node specs with ports and config JSON Schema. Open: the catalog
        holds no data, and the current UI reads it before sign-in exists.

        ``nodes`` keeps the type names of the old engine for the current UI
        canvas; it goes away when the UI uses ``specs`` (phase C).
        """
        return {"nodes": self._legacy_node_types, "specs": self._catalog.describe()}

    async def validate_workflow(
        self, workflow: Workflow, request: Request
    ) -> dict[str, Any]:
        await self._auth.principal(request)
        issues: list[ValidationIssue] = self._validator.validate(workflow)
        return {"valid": not issues, "issues": [issue.model_dump() for issue in issues]}
