"""Where a recorded run executes: in this process, or on a Celery worker."""

import asyncio
from abc import ABC, abstractmethod
from typing import Any

from .runner import RunRunner


class RunLauncher(ABC):
    @abstractmethod
    def launch(self, run_id: str) -> None:
        """Start a recorded run; it continues after this call returns."""

    async def wait_idle(self) -> None:
        """Wait for the runs of this process (none for a queue)."""

    async def stop(self) -> None:
        """Stop the runs of this process (none for a queue)."""


class InlineLauncher(RunLauncher):
    """Runs execute as tasks of the API process: no extra services.

    A run ends when the process stops; ``RunRunner.recover`` closes such
    runs at the next start.
    """

    def __init__(self, runner: RunRunner) -> None:
        self._runner = runner
        self._tasks: set[asyncio.Task[Any]] = set()

    def launch(self, run_id: str) -> None:
        task = asyncio.create_task(self._runner.run(run_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await self.wait_idle()


class CeleryLauncher(RunLauncher):
    """Runs go to the queue; a worker executes them with the same runner."""

    TASK = "studio.run_workflow"

    def __init__(self, celery: Any) -> None:
        self._celery = celery

    def launch(self, run_id: str) -> None:
        self._celery.send_task(self.TASK, args=[run_id])
