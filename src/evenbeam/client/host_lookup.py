"""Asks if a host name of the stack exists.

Docker answers a name that does not exist only after some seconds. The
lookups have threads of their own, so they never delay the calls to the
gateway, and calls at the same time share one lookup.
"""

import asyncio
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from typing import ClassVar


class HostLookup:
    THREADS: ClassVar[int] = 5
    # A missing host is asked again after this time.
    REMEMBER_S: ClassVar[float] = 15.0

    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(self.THREADS, thread_name_prefix="host-lookup")
        self._running: dict[str, asyncio.Future[bool]] = {}
        self._missing: dict[str, float] = {}

    async def exists(self, host: str) -> bool:
        if time.monotonic() < self._missing.get(host, 0.0):
            return False
        loop = asyncio.get_running_loop()
        lookup = self._running.get(host)
        if lookup is None or lookup.done() or lookup.get_loop() is not loop:
            lookup = loop.run_in_executor(self._pool, self._resolves, host)
            self._running[host] = lookup
        # A caller that goes away must not stop the lookup of the others.
        found = await asyncio.shield(lookup)
        if found:
            self._missing.pop(host, None)
        else:
            self._missing[host] = time.monotonic() + self.REMEMBER_S
        return found

    @staticmethod
    def _resolves(host: str) -> bool:
        try:
            socket.getaddrinfo(host, None)
        except (socket.gaierror, UnicodeError):
            return False
        return True
