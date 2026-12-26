"""The lookup of lab hosts: shared, remembered and away from other calls."""

import asyncio
import socket
import time

import pytest

from evenbeam.client.host_lookup import HostLookup


class SlowNames:
    """Names that do not exist, and answer late, as in Docker."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.asked: list[str] = []
        self.known: set[str] = set()
        monkeypatch.setattr(socket, "getaddrinfo", self._answer)

    def _answer(self, host: str, port: object, *rest: object) -> list[object]:
        self.asked.append(host)
        if host in self.known:
            return []
        time.sleep(0.2)
        raise socket.gaierror("no such name")


class TestHostLookup:
    def test_calls_at_the_same_time_share_one_lookup(self, monkeypatch):
        names = SlowNames(monkeypatch)
        lookup = HostLookup()

        async def ask() -> list[bool]:
            return await asyncio.gather(*(lookup.exists("rag-lab") for _ in range(8)))

        assert asyncio.run(ask()) == [False] * 8
        assert names.asked == ["rag-lab"]

    def test_a_missing_host_is_asked_again_later(self, monkeypatch):
        names = SlowNames(monkeypatch)
        lookup = HostLookup()
        assert asyncio.run(lookup.exists("rag-lab")) is False
        names.known.add("rag-lab")
        assert asyncio.run(lookup.exists("rag-lab")) is False
        monkeypatch.setattr(HostLookup, "REMEMBER_S", 0.0)
        lookup._missing.clear()
        assert asyncio.run(lookup.exists("rag-lab")) is True

    def test_the_threads_of_other_calls_stay_free(self, monkeypatch):
        SlowNames(monkeypatch)
        lookup = HostLookup()

        async def ask() -> float:
            labs = [
                asyncio.create_task(lookup.exists(f"lab-{number}"))
                for number in range(40)
            ]
            await asyncio.sleep(0.02)
            start = time.monotonic()
            await asyncio.to_thread(int)
            waited = time.monotonic() - start
            await asyncio.gather(*labs)
            return waited

        assert asyncio.run(ask()) < 0.15
