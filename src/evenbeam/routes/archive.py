"""Archived agents, datasets, prompts, workflows and teams."""

from fastapi import APIRouter, Request

from evenbeam.archive import (
    ArchiveChange,
    ArchivedThing,
    ArchiveService,
    Described,
    DescriptionChange,
    DescriptionService,
)
from evenbeam.auth import Authenticator


class ArchiveRoutes:
    def __init__(
        self,
        service: ArchiveService,
        descriptions: DescriptionService,
        authenticator: Authenticator,
    ) -> None:
        self._service = service
        self._descriptions = descriptions
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["archive"])
        self.router.add_api_route(
            "/archive", self.all, methods=["GET"], response_model=list[ArchivedThing]
        )
        self.router.add_api_route(
            "/archive", self.change, methods=["PUT"], response_model=ArchivedThing
        )
        self.router.add_api_route(
            "/descriptions",
            self.describe,
            methods=["PUT"],
            response_model=Described,
        )

    async def all(
        self, request: Request, project: str | None = None
    ) -> list[ArchivedThing]:
        """What is archived in ``?project=`` (without it, in every project)."""
        return await self._service.all(await self._auth.principal(request), project)

    async def change(self, body: ArchiveChange, request: Request) -> ArchivedThing:
        """Archive one thing or bring it back. Nothing is deleted. 409: a live
        version, a gate or an open project still uses it."""
        return await self._service.change(await self._auth.principal(request), body)

    async def describe(self, body: DescriptionChange, request: Request) -> Described:
        """The description of a dataset, a corpus, a prompt or a workflow."""
        return await self._descriptions.change(
            await self._auth.principal(request), body
        )
