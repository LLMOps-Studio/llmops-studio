"""Reads the server-sent events of one streamed chat completion."""

import json
import time
from typing import Any

from .errors import StreamFailedError
from .models import ChatReply


class ChatStreamReader:
    """Collects the text, the tokens and the times of a streamed answer.

    A stream that ends with ``finish_reason: "error"`` failed: the reply
    raises StreamFailedError, so the answer does not count as an empty one.

    The gateway puts its own times in the usage chunk (``x_evenbeam``): the
    time with the provider and the time to the first token, both without
    the waits for pacing, a slot or retries. Without them (an older gateway
    or another server), the times are measured here.
    """

    DATA_PREFIX = "data:"
    DONE = "[DONE]"

    def __init__(self, started: float) -> None:
        self._started = started
        self._parts: list[str] = []
        self._first_token_s: float | None = None
        self._usage: dict[str, Any] = {}
        self._timing: dict[str, Any] = {}
        self._failed = False

    def feed(self, line: str) -> None:
        if not line.startswith(self.DATA_PREFIX):
            return
        data = line[len(self.DATA_PREFIX) :].strip()
        if not data or data == self.DONE:
            return
        chunk = json.loads(data)
        for choice in chunk.get("choices") or []:
            if choice.get("finish_reason") == "error":
                self._failed = True
            content = (choice.get("delta") or {}).get("content")
            if content:
                if self._first_token_s is None:
                    self._first_token_s = time.perf_counter() - self._started
                self._parts.append(content)
        if chunk.get("usage"):
            self._usage = chunk["usage"]
        if isinstance(chunk.get("x_evenbeam"), dict):
            self._timing = chunk["x_evenbeam"]

    def reply(self, model: str, elapsed_s: float) -> ChatReply:
        if self._failed:
            raise StreamFailedError(model)
        upstream = self._timing.get("upstream_s")
        first = self._timing.get("first_token_s")
        return ChatReply(
            output="".join(self._parts),
            latency_s=float(upstream) if upstream is not None else elapsed_s,
            ttft_s=float(first) if first is not None else self._first_token_s,
            prompt_tokens=self._usage.get("prompt_tokens"),
            completion_tokens=self._usage.get("completion_tokens"),
        )
