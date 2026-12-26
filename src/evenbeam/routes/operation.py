"""Nightly hour and run limits: ``/api/v1/admin/operation``."""

from fastapi import APIRouter, Request

from evenbeam.auth import Authenticator
from evenbeam.operation import OperationChange, OperationService, OperationSettings
from evenbeam.runs import RunQueue


class OperationRoutes:
    def __init__(
        self, service: OperationService, queue: RunQueue, authenticator: Authenticator
    ) -> None:
        self._service = service
        self._queue = queue
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
        self.router.add_api_route(
            "/operation", self.get, methods=["GET"], response_model=OperationSettings
        )
        self.router.add_api_route(
            "/operation", self.set, methods=["PUT"], response_model=OperationSettings
        )

    async def get(self, request: Request) -> OperationSettings:
        """The hour of the nightly check and the run limits."""
        return await self._service.get(await self._auth.principal(request))

    async def set(self, body: OperationChange, request: Request) -> OperationSettings:
        """Change them, without a restart (audit: operation.settings). With
        higher limits, queued runs start now."""
        settings = await self._service.set(await self._auth.principal(request), body)
        await self._queue.dispatch()
        return settings
