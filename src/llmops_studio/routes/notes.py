"""Notes: ``/api/v1/notes``."""

from fastapi import APIRouter, Request

from llmops_studio.auth import Authenticator
from llmops_studio.notes import NoteCreate, NoteRecord, NoteService, NoteTarget


class NoteRoutes:
    def __init__(self, service: NoteService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["notes"])
        self.router.add_api_route(
            "/notes", self.list_notes, methods=["GET"], response_model=list[NoteRecord]
        )
        self.router.add_api_route(
            "/notes",
            self.add,
            methods=["POST"],
            response_model=NoteRecord,
            status_code=201,
        )

    async def list_notes(
        self,
        request: Request,
        project: str | None = None,
        target_kind: NoteTarget | None = None,
        target: str | None = None,
    ) -> list[NoteRecord]:
        """The notes of ``?project=``, oldest first; ``target_kind`` and
        ``target`` narrow them to one agent, version, gate or dataset version."""
        return await self._service.list(
            await self._auth.principal(request), project, target_kind, target
        )

    async def add(
        self, body: NoteCreate, request: Request, project: str | None = None
    ) -> NoteRecord:
        """Add a note (reviewer or more). Audit: note.create."""
        return await self._service.add(
            await self._auth.principal(request), project, body
        )
