"""The prompt store of the project: ``/api/v1/prompts``."""

from fastapi import APIRouter, Query, Request

from llmops_studio.auth import Authenticator
from llmops_studio.catalog import PromptCatalog, PromptEntry
from llmops_studio.prompts import (
    PromptCreate,
    PromptDetail,
    PromptDiff,
    PromptRecord,
    PromptStore,
    PromptText,
    PromptVersionCreated,
)


class PromptRoutes:
    def __init__(
        self, store: PromptStore, in_use: PromptCatalog, authenticator: Authenticator
    ) -> None:
        self._store = store
        self._in_use = in_use
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/prompts", tags=["prompts"])
        routes = [
            ("", self.list_prompts, "GET", list[PromptRecord], 200),
            ("", self.create, "POST", PromptDetail, 201),
            ("/in-use", self.in_use, "GET", list[PromptEntry], 200),
            ("/{prompt_id}", self.get_prompt, "GET", PromptDetail, 200),
            ("/{prompt_id}/diff", self.diff, "GET", PromptDiff, 200),
            (
                "/{prompt_id}/versions",
                self.add_version,
                "POST",
                PromptVersionCreated,
                201,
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

    async def list_prompts(
        self, request: Request, project: str | None = None
    ) -> list[PromptRecord]:
        """The saved prompts of ``?project=`` (without it, of every project)
        with their newest version."""
        return await self._store.all(await self._auth.principal(request), project)

    async def create(
        self, body: PromptCreate, request: Request, project: str | None = None
    ) -> PromptDetail:
        """A new prompt with its first version, in ``?project=`` (default:
        the user's personal project)."""
        return await self._store.create(
            await self._auth.principal(request), body, project
        )

    async def in_use(
        self, request: Request, project: str | None = None
    ) -> list[PromptEntry]:
        """The prompts in the specs of the agent versions the user can read."""
        return await self._in_use.all(await self._auth.principal(request), project)

    async def get_prompt(self, prompt_id: int, request: Request) -> PromptDetail:
        return await self._store.get(await self._auth.principal(request), prompt_id)

    async def diff(
        self,
        prompt_id: int,
        request: Request,
        base: int = Query(ge=1),
        head: int = Query(ge=1),
    ) -> PromptDiff:
        """Line diff of the system text and the template of two versions."""
        return await self._store.diff(
            await self._auth.principal(request), prompt_id, base, head
        )

    async def add_version(
        self, prompt_id: int, body: PromptText, request: Request
    ) -> PromptVersionCreated:
        """A new version; the same text returns the existing one with
        ``created: false``."""
        return await self._store.add_version(
            await self._auth.principal(request), prompt_id, body
        )
