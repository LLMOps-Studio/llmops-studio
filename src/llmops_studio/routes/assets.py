"""Datasets and corpora of the project: ``/api/v1/assets``."""

from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile

from llmops_studio.assets import (
    ASSET_NAME,
    AppendRows,
    AssetDetail,
    AssetKind,
    AssetRecord,
    AssetRows,
    AssetVersionCreated,
    OfficialMark,
    RowsVersion,
    UploadRules,
)
from llmops_studio.assets.service import AssetService
from llmops_studio.auth import Authenticator
from llmops_studio.errors import InvalidInputError


class AssetRoutes:
    def __init__(self, service: AssetService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/assets", tags=["assets"])
        routes = [
            ("", self.list_assets, "GET", list[AssetRecord], 200),
            ("", self.create, "POST", AssetDetail, 201),
            ("/{asset_id}", self.get_asset, "GET", AssetDetail, 200),
            ("/{asset_id}/versions", self.add_file, "POST", AssetVersionCreated, 201),
            ("/{asset_id}/rows", self.add_rows, "POST", AssetVersionCreated, 201),
            ("/{asset_id}/official", self.mark_official, "PUT", AssetDetail, 200),
            (
                "/{asset_id}/rows:append",
                self.append_rows,
                "POST",
                AssetVersionCreated,
                201,
            ),
            ("/{asset_id}/versions/{number}/rows", self.rows, "GET", AssetRows, 200),
        ]
        self.router.add_api_route(
            "/{asset_id}/versions/{number}/file",
            self.file,
            methods=["GET"],
            response_class=Response,
            responses={200: {"content": {"application/octet-stream": {}}}},
        )
        for path, endpoint, method, model, status in routes:
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def list_assets(
        self,
        request: Request,
        kind: AssetKind | None = None,
        project: str | None = None,
    ) -> list[AssetRecord]:
        """The assets of ``?project=``; without it, of every project."""
        return await self._service.all(
            await self._auth.principal(request), kind, project
        )

    async def create(
        self,
        request: Request,
        kind: Annotated[AssetKind, Form()],
        name: Annotated[str, Form(pattern=ASSET_NAME)],
        file: Annotated[UploadFile, File()],
        description: Annotated[str, Form(max_length=2000)] = "",
        suite: Annotated[str | None, Form()] = None,
        project: str | None = None,
    ) -> AssetDetail:
        """Upload a JSONL dataset or a PDF/TXT corpus as version 1 into
        ``?project=`` (default: the user's personal project). With ``suite``,
        every row must have the fields of that suite."""
        principal = await self._auth.principal(request)
        content = await self.read(file)
        return await self._service.create(
            principal,
            kind,
            name,
            description,
            file.filename or "",
            content,
            suite,
            project,
        )

    async def get_asset(self, asset_id: int, request: Request) -> AssetDetail:
        return await self._service.get(await self._auth.principal(request), asset_id)

    async def mark_official(
        self, asset_id: int, body: OfficialMark, request: Request
    ) -> AssetDetail:
        """Mark the official version of a golden set, or none (``version``
        null). Project lead; audit: asset.official."""
        return await self._service.mark_official(
            await self._auth.principal(request), asset_id, body
        )

    async def add_file(
        self,
        asset_id: int,
        request: Request,
        file: Annotated[UploadFile, File()],
        note: Annotated[str, Form(max_length=2000)] = "",
        suite: Annotated[str | None, Form()] = None,
    ) -> AssetVersionCreated:
        """A new version from a file. The same content returns the existing
        version with ``created: false``."""
        principal = await self._auth.principal(request)
        content = await self.read(file)
        return await self._service.add_file(
            principal, asset_id, file.filename or "", content, note, suite
        )

    async def add_rows(
        self, asset_id: int, body: RowsVersion, request: Request
    ) -> AssetVersionCreated:
        """A new dataset version from rows: a golden set edited in the UI."""
        return await self._service.add_rows(
            await self._auth.principal(request), asset_id, body
        )

    async def append_rows(
        self, asset_id: int, body: AppendRows, request: Request
    ) -> AssetVersionCreated:
        """A new dataset version with ``rows`` after the rows of the latest
        version, e.g. bad turns of a memory chat for the golden set."""
        return await self._service.append_rows(
            await self._auth.principal(request), asset_id, body
        )

    async def rows(
        self,
        asset_id: int,
        number: int,
        request: Request,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> AssetRows:
        return await self._service.rows(
            await self._auth.principal(request), asset_id, number, offset, limit
        )

    async def file(self, asset_id: int, number: int, request: Request) -> Response:
        """The stored file of one version, e.g. a corpus for the RAG lab."""
        content, media_type, filename = await self._service.file(
            await self._auth.principal(request), asset_id, number
        )
        return Response(
            content,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @staticmethod
    async def read(file: UploadFile) -> bytes:
        """The upload, refused as soon as it passes the size limit."""
        content = await file.read(UploadRules.MAX_BYTES + 1)
        if len(content) > UploadRules.MAX_BYTES:
            raise InvalidInputError(
                f"the file is over the limit of {UploadRules.MAX_BYTES} bytes"
            )
        return content
