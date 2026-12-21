"""Chat calls through evenbeam-gateway (OpenAI-compatible API)."""

import logging
import os
import time
from typing import Any

import httpx
from evenbeam_sdk.client.auth import GatewayAuth

from .models import ChatMessage, ChatReply
from .stream import ChatStreamReader

logger = logging.getLogger(__name__)


class GatewayChatClient:
    """Streams one chat completion per call and measures its latency.

    Every model call of a workflow goes through the gateway: it applies the
    API key, rate limits, token caps and the egress policy.

    The latency and the time to the first token are the gateway's: the
    time with the provider, without the wait for a rate-limit turn, a
    concurrency slot or a retry (``x_evenbeam`` of the usage chunk). An
    older gateway that does not stream gives a JSON answer; then the
    latency is its X-Upstream-Seconds header, or the time of the call.
    """

    UPSTREAM_SECONDS_HEADER = "X-Upstream-Seconds"

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout_s: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers=GatewayAuth.headers(api_key),
            timeout=timeout_s,
            transport=transport,
        )

    @classmethod
    def from_env(cls) -> "GatewayChatClient":
        # The platform sets OLLAMA_HOST to the gateway for every service.
        base_url = os.getenv("GATEWAY_URL") or os.getenv(
            "OLLAMA_HOST", "http://localhost:8080"
        )
        return cls(base_url)

    async def health(self) -> dict[str, Any] | None:
        """The gateway's /health body, or None when it does not answer."""
        try:
            response = await self._client.get("/health", timeout=3.0)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            return None

    async def metrics(self) -> str | None:
        """The gateway's Prometheus text, or None when it does not answer."""
        try:
            response = await self._client.get("/metrics", timeout=5.0)
            response.raise_for_status()
            return response.text
        except httpx.HTTPError:
            return None

    async def models(self) -> list[str] | None:
        """Model names that the gateway serves, or None when it does not
        answer. The OpenAI-compatible list includes the aliases."""
        try:
            response = await self._client.get("/v1/models", timeout=5.0)
            response.raise_for_status()
            return sorted(item["id"] for item in response.json().get("data", []))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            logger.warning("Cannot list the models of the gateway: %r", error)
            return None

    async def model_providers(self) -> dict[str, str] | None:
        """Model name -> provider of every model the gateway serves, or None
        when it does not answer."""
        try:
            response = await self._client.get("/v1/models", timeout=5.0)
            response.raise_for_status()
            return {
                item["id"]: item.get("owned_by", "")
                for item in response.json().get("data", [])
            }
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None

    async def tags(self) -> list[dict[str, Any]] | None:
        """The Ollama model list of the gateway, with digests, and the aliases
        with their upstream model; None when it does not answer."""
        try:
            response = await self._client.get("/api/tags", timeout=5.0)
            response.raise_for_status()
            models = response.json().get("models", [])
            return [item for item in models if isinstance(item, dict)]
        except (httpx.HTTPError, ValueError, AttributeError):
            return None

    async def chat(
        self,
        model: str,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
    ) -> ChatReply:
        started = time.perf_counter()
        request = {
            "model": model,
            "messages": [message.model_dump() for message in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        async with self._client.stream(
            "POST", "/v1/chat/completions", json=request
        ) as response:
            if response.is_error or not response.headers.get(
                "content-type", ""
            ).startswith("text/event-stream"):
                await response.aread()
                return self._complete(response, time.perf_counter() - started)
            reader = ChatStreamReader(started)
            async for line in response.aiter_lines():
                reader.feed(line)
        return reader.reply(model, time.perf_counter() - started)

    def _complete(self, response: httpx.Response, elapsed_s: float) -> ChatReply:
        """A complete JSON answer (a server that does not stream)."""
        latency_s = self.upstream_seconds(response, elapsed_s)
        response.raise_for_status()
        body = response.json()
        usage = body.get("usage") or {}
        return ChatReply(
            output=body["choices"][0]["message"]["content"] or "",
            latency_s=latency_s,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )

    @classmethod
    def upstream_seconds(cls, response: httpx.Response, elapsed_s: float) -> float:
        """The gateway's upstream time, or ``elapsed_s`` without the header."""
        try:
            return float(response.headers[cls.UPSTREAM_SECONDS_HEADER])
        except (KeyError, ValueError):
            return elapsed_s

    async def close(self) -> None:
        await self._client.aclose()
