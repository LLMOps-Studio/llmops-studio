"""Writes run events to the database while a run is in progress."""

from llmops_studio.engine import RunEvent, RunObserver

from .store import RunStore


class RunRecorder(RunObserver):
    def __init__(self, store: RunStore) -> None:
        self._store = store

    async def on_event(self, event: RunEvent) -> None:
        await self._store.apply_event(event)
