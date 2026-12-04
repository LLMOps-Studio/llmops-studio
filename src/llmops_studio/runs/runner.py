"""Executes one recorded run: the same code in studio-core and in a worker."""

import asyncio
import logging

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
        try:
            record = await self._store.get(run_id)
            executor = WorkflowExecutor(self._catalog, self._observer)
            result = await executor.execute(
                record.workflow, run_id=run_id, params=record.params
            )
            await self._store.save_result(result)
            status = result.status
        except asyncio.CancelledError:
            await self._store.mark_failed(run_id, "cancelled: the executor stopped")
            raise
        except Exception as error:
            logger.exception("run %s stopped", run_id)
            await self._store.mark_failed(run_id, f"{type(error).__name__}: {error}")
        finally:
            await self.finish(run_id, result, status)
        return status

    async def recover(self, message: str) -> int:
        """Close runs that a stopped process left as running."""
        run_ids = await self._store.unfinished()
        for run_id in run_ids:
            await self._store.mark_failed(run_id, message)
            await self.finish(run_id, None, RunStatus.FAILED)
        return len(run_ids)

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
