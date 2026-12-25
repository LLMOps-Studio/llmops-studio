"""Collects the system status: gateway, executor and run queue."""

from collections.abc import Awaitable, Callable
from typing import Literal

from evenbeam.client.gateway import GatewayChatClient
from evenbeam.client.lab_directory import LabDirectory
from evenbeam.runs import RunStore

from .models import GatewayStatus, ModelList, RunCounts, SystemStatus


class SystemStatusService:
    def __init__(
        self,
        executor: Literal["inline", "celery"],
        gateway: GatewayChatClient,
        store: RunStore,
        labs: LabDirectory | None = None,
    ) -> None:
        self._executor = executor
        self._gateway = gateway
        self._store = store
        self.labs = labs
        self.nightly_on: Callable[[], Awaitable[bool]] = self._always

    @staticmethod
    async def _always() -> bool:
        return True

    async def status(self) -> SystemStatus:
        health = await self._gateway.health()
        waiting, running = await self._store.counts()
        return SystemStatus(
            executor=self._executor,
            gateway=GatewayStatus(
                reachable=health is not None,
                egress_mode=(health or {}).get("egress_mode"),
                providers=list((health or {}).get("providers", [])),
            ),
            runs=RunCounts(waiting=waiting, running=running),
            labs=await self.labs.statuses() if self.labs is not None else [],
            nightly_on=await self.nightly_on(),
        )

    async def models(self) -> ModelList:
        names = await self._gateway.models()
        return ModelList(models=names or [], reachable=names is not None)
