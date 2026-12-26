"""Executes one recorded run: the same code in studio-core and in a worker."""

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta

from evenbeam.engine import (
    FanOutObserver,
    NodeCatalog,
    RunEvent,
    RunResult,
    RunStatus,
    WorkflowExecutor,
)

from .answers import AnswerStore
from .events import BrokerObserver, RunEventBroker
from .finisher import RunFinisher
from .recorder import RunRecorder
from .store import RunStore

logger = logging.getLogger(__name__)


class RunRunner:
    # The executor writes a heartbeat this often while a run executes.
    HEARTBEAT_S = 30.0
    # The executor looks this often if a person stopped the run.
    STOP_CHECK_S = 2.0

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
        launch = await self._store.take(run_id)
        if launch is None:
            logger.info("run %s does not wait for an executor", run_id)
            return RunStatus.STOPPED
        status = RunStatus.FAILED
        result = None
        owned = True
        heartbeat = asyncio.create_task(self._heartbeat(run_id, launch))
        work = asyncio.create_task(self._execute(run_id))
        watch = asyncio.create_task(self._watch(run_id, launch, work))
        try:
            result = await work
            owned = await self._store.save_result(result, launch)
            status = result.status
        except asyncio.CancelledError:
            if work.cancelled() and not await self._store.is_running(run_id, launch):
                # ``pause`` holds the run, or ``stop`` wrote the end of the run and called the finishers.
                owned = False
                return RunStatus.STOPPED
            work.cancel()
            await self._store.mark_failed(
                run_id, "cancelled: the executor stopped", launch
            )
            raise
        except Exception as error:
            logger.exception("run %s stopped", run_id)
            owned = await self._store.mark_failed(
                run_id, f"{type(error).__name__}: {error}", launch
            )
        finally:
            for task in (heartbeat, watch):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if owned:
                await self.finish(run_id, result, status)
            else:
                logger.warning(
                    "run %s was paused, stopped or closed before its end", run_id
                )
        return status

    async def stop(self, run_id: str, message: str) -> bool:
        """Stop a queued or running run. Its executor sees the new state and
        cancels the model calls. False: the run had already ended."""
        if not await self._store.mark_stopped(run_id, message):
            return False
        await self.finish(run_id, None, RunStatus.STOPPED)
        return True

    async def pause(self, run_id: str) -> bool:
        """Hold a queued or running run. Its executor cancels the model call
        that is open; the answers so far stay. False: it does not run."""
        if not await self._store.mark_paused(run_id):
            return False
        await self._broker.publish(
            RunEvent(run_id=run_id, kind="run_paused", status=RunStatus.PAUSED.value)
        )
        return True

    async def _execute(self, run_id: str) -> RunResult:
        record = await self._store.get(run_id)
        answers = AnswerStore(self._store.database)
        executor = WorkflowExecutor(self._catalog, self._observer, answers)
        return await executor.execute(
            record.workflow, run_id=run_id, params=record.params
        )

    async def _watch(
        self, run_id: str, launch: datetime, work: asyncio.Task[RunResult]
    ) -> None:
        """Cancel the work when the run no longer runs in this launch."""
        while not work.done():
            try:
                if not await self._store.is_running(run_id, launch):
                    work.cancel()
                    return
            except Exception:
                logger.warning("stop check of run %s failed", run_id, exc_info=True)
            await asyncio.sleep(self.STOP_CHECK_S)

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

    async def _heartbeat(self, run_id: str, launch: datetime) -> None:
        while True:
            try:
                await self._store.beat(run_id, launch)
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
