"""Collects the system status: gateway, executor and run queue."""

from typing import Literal

from llmops_studio.client.gateway import GatewayChatClient
from llmops_studio.runs import RunStore

from .models import GatewayStatus, ModelList, RunCounts, SystemStatus


class SystemStatusService:
    def __init__(
        self,
        executor: Literal["inline", "celery"],
        gateway: GatewayChatClient,
        store: RunStore,
    ) -> None:
        self._executor = executor
        self._gateway = gateway
        self._store = store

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
        )

    async def models(self) -> ModelList:
        names = await self._gateway.models()
        return ModelList(models=names or [], reachable=names is not None)
