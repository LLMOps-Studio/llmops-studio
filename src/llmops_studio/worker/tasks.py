"""Celery tasks. Each task builds the studio parts in its own event loop."""

import asyncio
import logging

from celery import Task

from llmops_studio.config.settings import StudioConfig
from llmops_studio.runs import CeleryLauncher
from llmops_studio.services import StudioServices

from .celery_app import StudioCelery

logger = logging.getLogger(__name__)


class WorkerJobs:
    """The async work of the tasks.

    A task runs ``asyncio.run``, so each task has a new event loop. Database
    pools and HTTP clients belong to one loop, so each task builds its own
    parts and closes them at the end.
    """

    def __init__(self, config: StudioConfig) -> None:
        self._config = config

    async def run_workflow(self, run_id: str) -> str:
        services = StudioServices(self._config)
        try:
            status = await services.runner.run(run_id)
        finally:
            await services.close()
        return status.value

    async def nightly_gates(self) -> list[int]:
        services = StudioServices(self._config)
        try:
            started = await services.gates.nightly()
        finally:
            await services.close()
        logger.info("nightly: %d gate run(s) queued", len(started))
        return [gate.id for gate in started]


class RunWorkflowTask(Task):
    name = CeleryLauncher.TASK

    def run(self, run_id: str) -> str:
        return asyncio.run(WorkerJobs(StudioConfig.from_env()).run_workflow(run_id))


class NightlyGatesTask(Task):
    name = StudioCelery.NIGHTLY_TASK

    def run(self) -> list[int]:
        return asyncio.run(WorkerJobs(StudioConfig.from_env()).nightly_gates())
