"""Receivers of run events (SSE stream, database writer, tests)."""

from abc import ABC, abstractmethod

from .models import RunEvent


class RunObserver(ABC):
    @abstractmethod
    async def on_event(self, event: RunEvent) -> None: ...


class NullObserver(RunObserver):
    async def on_event(self, event: RunEvent) -> None:
        return None


class FanOutObserver(RunObserver):
    """Sends each event to several observers, in order."""

    def __init__(self, observers: list[RunObserver]) -> None:
        self._observers = observers

    async def on_event(self, event: RunEvent) -> None:
        for observer in self._observers:
            await observer.on_event(event)
