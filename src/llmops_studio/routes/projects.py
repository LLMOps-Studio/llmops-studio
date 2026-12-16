"""Projects: ``/api/v1/projects``."""

from fastapi import APIRouter, Request

from llmops_studio.auth import Authenticator
from llmops_studio.projects import (
    ProjectCreate,
    ProjectMember,
    ProjectMemberSet,
    ProjectRecord,
    ProjectService,
    ProjectUpdate,
)


class ProjectRoutes:
    def __init__(self, service: ProjectService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["projects"])
        routes = [
            ("/projects", self.list_projects, "GET", list[ProjectRecord], 200),
            ("/projects", self.create, "POST", ProjectRecord, 201),
            ("/projects/{slug}", self.get, "GET", ProjectRecord, 200),
            ("/projects/{slug}", self.update, "PATCH", ProjectRecord, 200),
            ("/projects/{slug}/members", self.members, "GET", list[ProjectMember], 200),
            (
                "/projects/{slug}/members/{username}",
                self.set_member,
                "PUT",
                list[ProjectMember],
                200,
            ),
            (
                "/projects/{slug}/members/{username}",
                self.remove_member,
                "DELETE",
                None,
                204,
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

    async def list_projects(
        self, request: Request, archived: bool = False
    ) -> list[ProjectRecord]:
        """The personal projects of the user and the projects of their teams."""
        return await self._service.all(await self._auth.principal(request), archived)

    async def create(self, body: ProjectCreate, request: Request) -> ProjectRecord:
        return await self._service.create(await self._auth.principal(request), body)

    async def get(self, slug: str, request: Request) -> ProjectRecord:
        return await self._service.get(await self._auth.principal(request), slug)

    async def update(
        self, slug: str, body: ProjectUpdate, request: Request
    ) -> ProjectRecord:
        return await self._service.update(
            await self._auth.principal(request), slug, body
        )

    async def members(self, slug: str, request: Request) -> list[ProjectMember]:
        """The team leads (a lead in every project of the team) and the
        members of a team project."""
        return await self._service.members(await self._auth.principal(request), slug)

    async def set_member(
        self, slug: str, username: str, body: ProjectMemberSet, request: Request
    ) -> list[ProjectMember]:
        """Give a member of the project's team a role in the project."""
        return await self._service.set_member(
            await self._auth.principal(request), slug, username, body.role
        )

    async def remove_member(self, slug: str, username: str, request: Request) -> None:
        """Remove the user's project role; the user stays in the team."""
        await self._service.remove_member(
            await self._auth.principal(request), slug, username
        )
