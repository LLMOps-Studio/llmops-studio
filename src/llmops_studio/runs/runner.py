"""Executes one recorded run: the same code in studio-core and in a worker."""

import asyncio
import contextlib
import logging
from datetime import timedelta

from llmops_studio.engine import (
    FanOutObserver,
    NodeCatalog,
    RunEvent,
    RunResult,
    RunStatus,
    WorkflowExecutor,
)

from .events import BrokerObserver, RunEventBroker
from .finisher import RunFinisher
from .recorder import RunRecorder
from .store import RunStore

logger = logging.getLogger(__name__)


class RunRunner:
    # The executor writes a heartbeat this often while a run executes.
    HEARTBEAT_S = 30.0

    def __init__(
        self, catalog: NodeCatalog, store: RunStore, broker: RunEventBroker
    ) -> None:
        self._catalog = catalog
        self._store = store
        self._broker = broker
        # The recorder comes first: the database has each state before
        # subscribers hear of it.
        self._observer = FanOutObserver([RunRecorder(store), BrokerObserver(broker)])
        self._finishers: list[RunFinisher] = []

    def add_finisher(self, finisher: RunFinisher) -> None:
        self._finishers.append(finisher)

    async def run(self, run_id: str) -> RunStatus:
        """Read the run from the database, execute it and record the end.

        ``run_finished`` goes out last, after the result and the finishers
        (such as the gate verdict) are in the database.
        """
        status = RunStatus.FAILED
        result = None
        owned = True
        heartbeat = asyncio.create_task(self._heartbeat(run_id))
        try:
            # A run that did not come through the queue (tests, a direct
            # call) takes its place here; a claimed run is already running.
            await self._store.claim(run_id)
            record = await self._store.get(run_id)
            executor = WorkflowExecutor(self._catalog, self._observer)
            result = await executor.execute(
                record.workflow, run_id=run_id, params=record.params
            )
            owned = await self._store.save_result(result)
            status = result.status
        except asyncio.CancelledError:
            await self._store.mark_failed(run_id, "cancelled: the executor stopped")
            raise
        except Exception as error:
            logger.exception("run %s stopped", run_id)
            owned = await self._store.mark_failed(
                run_id, f"{type(error).__name__}: {error}"
            )
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat
            if owned:
                await self.finish(run_id, result, status)
            else:
                logger.warning(
                    "run %s was closed by the reaper; result dropped", run_id
                )
        return status

    async def recover(self, message: str) -> int:
        """Close runs that a stopped process left as running (inline)."""
        return await self._close(await self._store.unfinished(), message)

    async def reap(self, silent_for: timedelta, waiting_for: timedelta) -> int:
        """Close runs whose worker is gone (Celery): no heartbeat for
        ``silent_for``, or never started in ``waiting_for``."""
        run_ids = await self._store.stale(silent_for, waiting_for)
        return await self._close(run_ids, "worker lost: no heartbeat")

    async def _close(self, run_ids: list[str], message: str) -> int:
        closed = 0
        for run_id in run_ids:
            if await self._store.mark_failed(run_id, message):
                await self.finish(run_id, None, RunStatus.FAILED)
                closed += 1
        return closed

    async def _heartbeat(self, run_id: str) -> None:
        while True:
            try:
                await self._store.beat(run_id)
            except Exception:
                logger.warning("heartbeat of run %s failed", run_id, exc_info=True)
            await asyncio.sleep(self.HEARTBEAT_S)

    async def finish(
        self, run_id: str, result: RunResult | None, status: RunStatus
    ) -> None:
        for finisher in self._finishers:
            try:
                await finisher.finished(run_id, result)
            except Exception:
                logger.exception("finisher of run %s failed", run_id)
        await self._broker.publish(
            RunEvent(run_id=run_id, kind="run_finished", status=status.value)
        )
