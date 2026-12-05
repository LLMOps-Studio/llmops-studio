"""Delivery of run events to live subscribers (the SSE endpoint).

The in-memory broker serves runs that execute in the studio-core process.
With Celery workers, the Valkey broker carries the events from the
workers to studio-core.
"""

import asyncio
import contextlib
import logging
from abc import ABC, abstractmethod
from collections import defaultdict
from typing import Any

from llmops_studio.engine import RunEvent, RunObserver

logger = logging.getLogger(__name__)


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

    async def close(self) -> None:
        """Release connections."""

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


class ValkeyEventBroker(InMemoryEventBroker):
    """Carries run events between processes with Valkey pub/sub.

    Workers publish to ``studio:run:<id>``. studio-core holds one pattern
    subscription and passes each message to its local subscriptions, so
    one connection serves any number of SSE streams. Pub/sub keeps no
    history; the stream starts with a snapshot from the database, so a
    late subscriber misses nothing that matters.
    """

    PREFIX = "studio:run:"

    def __init__(self, client: Any) -> None:
        super().__init__()
        self._client = client
        self._listener: asyncio.Task[None] | None = None

    @classmethod
    def from_url(cls, url: str) -> "ValkeyEventBroker":
        from redis.asyncio import Redis

        return cls(Redis.from_url(url))

    async def publish(self, event: RunEvent) -> None:
        await self._client.publish(self.PREFIX + event.run_id, event.model_dump_json())

    def subscribe(self, run_id: str) -> Subscription:
        if self._listener is None or self._listener.done():
            self._listener = asyncio.create_task(self._listen())
        return super().subscribe(run_id)

    async def close(self) -> None:
        if self._listener is not None:
            self._listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener
        await self._client.aclose()

    async def _listen(self) -> None:
        pubsub = self._client.pubsub()
        await pubsub.psubscribe(self.PREFIX + "*")
        try:
            async for message in pubsub.listen():
                if message.get("type") != "pmessage":
                    continue
                try:
                    event = RunEvent.model_validate_json(message["data"])
                except ValueError:
                    logger.warning("dropped a malformed run event")
                    continue
                await super().publish(event)
        finally:
            await pubsub.aclose()
