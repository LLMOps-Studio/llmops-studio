"""Delivery of run events to live subscribers (the SSE endpoint).

The in-memory broker serves runs that execute in the studio-core process.
When runs move to Celery workers, a Valkey pub/sub broker with the same
interface carries the events from the workers to studio-core.
"""

import asyncio
from abc import ABC, abstractmethod
from collections import defaultdict

from llmops_studio.engine import RunEvent, RunObserver


class Subscription:
    """The events of one run for one subscriber, in order."""

    def __init__(self, broker: "RunEventBroker", run_id: str) -> None:
        self.run_id = run_id
        self._broker = broker
        self._queue: asyncio.Queue[RunEvent] = asyncio.Queue()

    def put(self, event: RunEvent) -> None:
        self._queue.put_nowait(event)

    async def next(self, timeout_s: float) -> RunEvent | None:
        """The next event, or None when no event comes in ``timeout_s``."""
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=timeout_s)
        except TimeoutError:
            return None

    def close(self) -> None:
        self._broker.unsubscribe(self)


class RunEventBroker(ABC):
    @abstractmethod
    async def publish(self, event: RunEvent) -> None: ...

    @abstractmethod
    def subscribe(self, run_id: str) -> Subscription: ...

    @abstractmethod
    def unsubscribe(self, subscription: Subscription) -> None: ...


class InMemoryEventBroker(RunEventBroker):
    def __init__(self) -> None:
        self._subscriptions: dict[str, set[Subscription]] = defaultdict(set)

    async def publish(self, event: RunEvent) -> None:
        for subscription in list(self._subscriptions.get(event.run_id, ())):
            subscription.put(event)

    def subscribe(self, run_id: str) -> Subscription:
        subscription = Subscription(self, run_id)
        self._subscriptions[run_id].add(subscription)
        return subscription

    def unsubscribe(self, subscription: Subscription) -> None:
        subscribers = self._subscriptions.get(subscription.run_id)
        if subscribers is None:
            return
        subscribers.discard(subscription)
        if not subscribers:
            del self._subscriptions[subscription.run_id]


class BrokerObserver(RunObserver):
    """Publishes the events of a run to the broker.

    ``run_finished`` is not passed on: RunService publishes it after the
    final result is in the database, so a subscriber that reads the run
    after this event always sees the final state.
    """

    def __init__(self, broker: RunEventBroker) -> None:
        self._broker = broker

    async def on_event(self, event: RunEvent) -> None:
        if event.kind != "run_finished":
            await self._broker.publish(event)
