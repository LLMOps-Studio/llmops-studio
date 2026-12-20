"""Trace imports of a project: ``/api/v1/imports`` and ``/api/v1/candidates``."""

from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, UploadFile

from llmops_studio.auth import Authenticator
from llmops_studio.imports import (
    AcceptCandidates,
    AcceptResult,
    CandidateRecord,
    CandidateStatus,
    CandidateUpdate,
    FieldMapping,
    ImportDetail,
    ImportMapped,
    ImportRecord,
    TraceFormat,
)
from llmops_studio.imports.service import TraceImportService
from llmops_studio.uploads import UploadReader


class ImportRoutes:
    def __init__(
        self, service: TraceImportService, authenticator: Authenticator
    ) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["imports"])
        routes = [
            ("/imports", self.list_imports, "GET", list[ImportRecord], 200),
            ("/imports", self.create, "POST", ImportDetail, 201),
            ("/imports/{import_id}", self.get_import, "GET", ImportDetail, 200),
            ("/imports/{import_id}/mapping", self.map, "PUT", ImportMapped, 200),
            (
                "/imports/{import_id}/candidates",
                self.candidates,
                "GET",
                list[CandidateRecord],
                200,
            ),
            ("/imports/{import_id}/accept", self.accept, "POST", AcceptResult, 201),
            ("/candidates/{candidate_id}", self.update, "PATCH", CandidateRecord, 200),
        ]
        for path, endpoint, method, model, status in routes:
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def list_imports(
        self, request: Request, project: str | None = None
    ) -> list[ImportRecord]:
        """The imports of ``?project=``; without it, of every project."""
        return await self._service.all(await self._auth.principal(request), project)

    async def create(
        self,
        request: Request,
        format: Annotated[TraceFormat, Form()],
        file: Annotated[UploadFile, File()],
        project: str | None = None,
    ) -> ImportDetail:
        """Upload a trace file: JSONL, a Langfuse export or OTLP JSON. The
        answer has the paths of the records and the first records, for the
        mapping."""
        return await self._service.create(
            await self._auth.principal(request),
            project,
            format,
            file.filename or "traces",
            await UploadReader.read(file),
        )

    async def get_import(self, import_id: int, request: Request) -> ImportDetail:
        return await self._service.get(await self._auth.principal(request), import_id)

    async def map(
        self, import_id: int, body: FieldMapping, request: Request
    ) -> ImportMapped:
        """Map record paths to dataset fields; this makes the candidates.
        A record that already is a candidate in the project is left out."""
        return await self._service.map(
            await self._auth.principal(request), import_id, body
        )

    async def candidates(
        self,
        import_id: int,
        request: Request,
        status: CandidateStatus | None = None,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    ) -> list[CandidateRecord]:
        return await self._service.candidates(
            await self._auth.principal(request), import_id, status, offset, limit
        )

    async def update(
        self, candidate_id: int, body: CandidateUpdate, request: Request
    ) -> CandidateRecord:
        """Edit the fields of a pending candidate, or reject it."""
        return await self._service.update(
            await self._auth.principal(request), candidate_id, body
        )

    async def accept(
        self, import_id: int, body: AcceptCandidates, request: Request
    ) -> AcceptResult:
        """Add candidates to a dataset of the project as one new version.
        A candidate with an empty field is refused with 422."""
        return await self._service.accept(
            await self._auth.principal(request), import_id, body
        )
