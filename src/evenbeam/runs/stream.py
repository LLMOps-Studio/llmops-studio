"""Server-sent events of one run."""

import json
from collections.abc import AsyncIterator

from evenbeam.engine import RunStatus

from .events import RunEventBroker
from .store import RunStore


class RunEventStream:
    """Streams the state of a run as SSE.

    1. A ``snapshot`` event with the current run record, so a client that
       connects late (or reconnects) starts from the correct state.
    2. Each live event as it happens.
    3. The stream ends after ``run_finished``.

    A comment line goes out when the run is quiet, so proxies do not close
    the connection.
    """

    KEEPALIVE_S = 15.0
    OPEN = (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED)

    def __init__(self, broker: RunEventBroker, store: RunStore) -> None:
        self._broker = broker
        self._store = store

    async def events(self, run_id: str) -> AsyncIterator[str]:
        # Subscribe before the snapshot: no event is lost between the two.
        subscription = self._broker.subscribe(run_id)
        try:
            record = await self._store.get(run_id)
            yield self._format("snapshot", record.model_dump_json())
            # A queued or paused run keeps the stream open: its events come later.
            if record.status not in self.OPEN:
                return
            while True:
                event = await subscription.next(self.KEEPALIVE_S)
                if event is None:
                    yield ": keepalive\n\n"
                    continue
                yield self._format(event.kind, event.model_dump_json())
                if event.kind == "run_finished":
                    return
        finally:
            subscription.close()

    @staticmethod
    def _format(kind: str, data: str) -> str:
        # One "data:" line per line of the payload, as the SSE format needs.
        lines = "".join(f"data: {line}\n" for line in data.splitlines() or [""])
        return f"event: {kind}\n{lines}\n"

    @staticmethod
    def parse(text: str) -> list[tuple[str, dict]]:
        """Split an SSE body into (event, data) pairs. Used by tests and the CLI."""
        messages = []
        for block in text.strip().split("\n\n"):
            kind, data = "message", []
            for line in block.splitlines():
                if line.startswith("event: "):
                    kind = line[len("event: ") :]
                elif line.startswith("data: "):
                    data.append(line[len("data: ") :])
            if data:
                messages.append((kind, json.loads("\n".join(data))))
        return messages
