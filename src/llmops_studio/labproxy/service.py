"""Forwards a lab call of the UI after the checks of its project."""

import json
from typing import Any, ClassVar

import httpx

from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.errors import ForbiddenError, NotFoundError
from llmops_studio.projects import ProjectScope
from llmops_studio.runs import RunService
from llmops_studio.runs.store import RunStore
from llmops_studio.runs.usage import ProviderGuard, QuotaGuard

from .models import LabReply


class LabProxyService:
    # A lab call that changes nothing (lists, health): any project role.
    READ: ClassVar[str] = "agent.read"
    # A lab call that runs a model or stores a file: engineer or more.
    USE: ClassVar[str] = "lab.use"
    SAFE_METHODS: ClassVar[frozenset[str]] = frozenset({"GET", "HEAD", "OPTIONS"})
    # Long lab calls: Prompt lab runs a prompt 5 times on a local model.
    TIMEOUT_S: ClassVar[float] = 900.0
    # Request headers that go to the lab.
    FORWARD_HEADERS: ClassVar[tuple[str, ...]] = ("content-type", "accept")

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        urls: dict[str, str],
        store: RunStore,
        guard: ProviderGuard | None = None,
        quota: QuotaGuard | None = None,
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._urls = {lab: url.rstrip("/") for lab, url in urls.items()}
        self._store = store
        self.guard = guard
        self.quota = quota
        self._client = httpx.AsyncClient(timeout=self.TIMEOUT_S)

    async def forward(
        self,
        principal: Principal,
        project: str | None,
        lab: str,
        method: str,
        path: str,
        query: str,
        headers: dict[str, str],
        body: bytes,
    ) -> LabReply:
        base = self._urls.get(lab)
        if base is None:
            raise NotFoundError(f"lab '{lab}' does not exist")
        safe = method.upper() in self.SAFE_METHODS
        async with self._database.session() as session:
            row = await self._scope.require(
                session,
                principal,
                project,
                self.READ if safe else self.USE,
                write=False,
            )
            project_id = row.id
        payload = self._json(headers, body)
        if payload is not None:
            await self._check(principal, project_id, payload)
        if self.quota is not None and not safe:
            # A lab call that does work counts as one model request.
            await self.quota.check(principal, project_id)
            await self.quota.add(project_id, 1)
        url = f"{base}/{path.lstrip('/')}" + (f"?{query}" if query else "")
        sent = {
            name: value
            for name, value in headers.items()
            if name.lower() in self.FORWARD_HEADERS
        }
        try:
            response = await self._client.request(
                method, url, headers=sent, content=body
            )
        except httpx.HTTPError as error:
            return LabReply(
                status=502,
                content=json.dumps(
                    {"detail": f"lab '{lab}' does not answer: {error}"}
                ).encode(),
                media_type="application/json",
            )
        return LabReply(
            status=response.status_code,
            content=response.content,
            media_type=response.headers.get("content-type", "application/json"),
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _check(self, principal: Principal, project_id: int, payload: Any) -> None:
        """The models and the files of the call: providers that the project
        may use, files of the project's assets only."""
        models: set[str] = set()
        files: set[str] = set()
        self._collect(payload, models, files)
        if self.guard is not None and models:
            await self.guard.check(principal, project_id, models)
        foreign = await self._store.foreign_files(project_id, files)
        if foreign:
            raise ForbiddenError(
                f"file {foreign[0][:12]}… is not an asset of the selected project"
            )

    @classmethod
    def _collect(cls, value: Any, models: set[str], files: set[str]) -> None:
        if isinstance(value, dict):
            for name, item in value.items():
                if isinstance(item, str) and item:
                    if name == "model" or name.endswith("_model"):
                        models.add(item)
                    elif name in RunService.FILE_FIELDS:
                        files.add(item)
                else:
                    cls._collect(item, models, files)
        elif isinstance(value, list):
            for item in value:
                cls._collect(item, models, files)

    @staticmethod
    def _json(headers: dict[str, str], body: bytes) -> Any:
        content_type = next(
            (
                value
                for name, value in headers.items()
                if name.lower() == "content-type"
            ),
            "",
        )
        if not body or "json" not in content_type:
            return None
        try:
            return json.loads(body)
        except ValueError:
            return None
