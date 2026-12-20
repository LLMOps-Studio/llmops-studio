"""Lab calls of the UI through the studio: ``/api/v1/labs/{lab}/...``."""

from typing import ClassVar
from urllib.parse import urlencode

from fastapi import APIRouter, Request, Response

from llmops_studio.auth import Authenticator
from llmops_studio.labproxy import LabProxyService


class LabProxyRoutes:
    METHODS: ClassVar[tuple[str, ...]] = ("GET", "POST", "PUT", "DELETE")

    def __init__(self, service: LabProxyService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/labs", tags=["labs"])
        # Passed to the lab as it is; each lab documents its own API at
        # /docs, so the route stays out of the studio's OpenAPI document.
        self.router.add_api_route(
            "/{lab}/{path:path}",
            self.forward,
            methods=list(self.METHODS),
            include_in_schema=False,
        )

    async def forward(
        self, lab: str, path: str, request: Request, project: str | None = None
    ) -> Response:
        """Call ``path`` of the lab for ``?project=`` (default: the personal
        project). A call that runs a model or stores a file needs the
        engineer role; the model's provider and the files must be allowed
        in the project."""
        principal = await self._auth.principal(request)
        query = urlencode(
            [
                (name, value)
                for name, value in request.query_params.multi_items()
                if name != "project"
            ]
        )
        reply = await self._service.forward(
            principal,
            project,
            lab,
            request.method,
            path,
            query,
            dict(request.headers),
            await request.body(),
        )
        return Response(
            content=reply.content, status_code=reply.status, media_type=reply.media_type
        )
