"""Limits sign-in attempts per client address and per username."""

import math
import time
from collections import defaultdict, deque

from llmops_studio.errors import TooManyAttemptsError


class LoginThrottle:
    """Sliding window over failed sign-ins.

    Both keys count: one address cannot try many usernames, and many
    addresses cannot try one username. A success clears the username key.
    The counts live in this process; studio-core runs as one API process.
    """

    def __init__(self, max_failures: int = 5, window_s: float = 300.0) -> None:
        self.max_failures = max_failures
        self.window_s = window_s
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def check(self, address: str, username: str) -> None:
        now = time.monotonic()
        waits = [
            self._wait_s(key, now)
            for key in (self._address_key(address), self._user_key(username))
        ]
        wait = max(waits)
        if wait > 0:
            raise TooManyAttemptsError(math.ceil(wait))

    def failed(self, address: str, username: str) -> None:
        now = time.monotonic()
        for key in (self._address_key(address), self._user_key(username)):
            self._failures[key].append(now)

    def succeeded(self, username: str) -> None:
        self._failures.pop(self._user_key(username), None)

    def _wait_s(self, key: str, now: float) -> float:
        failures = self._failures.get(key)
        if not failures:
            return 0.0
        while failures and now - failures[0] > self.window_s:
            failures.popleft()
        if len(failures) < self.max_failures:
            return 0.0
        return self.window_s - (now - failures[0])

    @staticmethod
    def _address_key(address: str) -> str:
        return f"ip:{address}"

    @staticmethod
    def _user_key(username: str) -> str:
        return f"user:{username.lower()}"
