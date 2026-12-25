"""Notes: ``/api/v1/notes``."""

from fastapi import APIRouter, Request

from evenbeam.auth import Authenticator
from evenbeam.notes import (
    NoteChange,
    NoteCreate,
    NoteRecord,
    NoteService,
    NoteSolve,
    NoteTarget,
)


class NoteRoutes:
    NOTE = "/notes/{note_id}"

    def __init__(self, service: NoteService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["notes"])
        for path, endpoint, method, model, status in (
            ("/notes", self.list_notes, "GET", list[NoteRecord], 200),
            ("/notes", self.add, "POST", NoteRecord, 201),
            (self.NOTE, self.change, "PATCH", NoteRecord, 200),
            (self.NOTE, self.remove, "DELETE", None, 204),
            (self.NOTE + "/solve", self.solve, "POST", NoteRecord, 200),
        ):
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def list_notes(
        self,
        request: Request,
        project: str | None = None,
        target_kind: NoteTarget | None = None,
        target: str | None = None,
        open: bool = False,
    ) -> list[NoteRecord]:
        """The notes of ``?project=`` (``*``: every project you read), oldest
        first; ``target_kind`` and ``target`` narrow them to one agent,
        version, gate or dataset version; ``open=true``: notes that need an
        answer and have none."""
        return await self._service.list(
            await self._auth.principal(request), project, target_kind, target, open
        )

    async def add(
        self, body: NoteCreate, request: Request, project: str | None = None
    ) -> NoteRecord:
        """Add a note (reviewer or more). Audit: note.create."""
        return await self._service.add(
            await self._auth.principal(request), project, body
        )

    async def change(
        self, note_id: int, body: NoteChange, request: Request
    ) -> NoteRecord:
        """Change an own note. Audit: note.update."""
        return await self._service.change(
            await self._auth.principal(request), note_id, body
        )

    async def solve(
        self, note_id: int, body: NoteSolve, request: Request
    ) -> NoteRecord:
        """Close a note that needs an answer, or open it again."""
        return await self._service.solve(
            await self._auth.principal(request), note_id, body.solved
        )

    async def remove(self, note_id: int, request: Request) -> None:
        """Delete an own note; a lead deletes every note. Audit: note.delete."""
        await self._service.remove(await self._auth.principal(request), note_id)
