import asyncio
import json

import httpx
import pytest

from llmops_studio.client.errors import StreamFailedError
from llmops_studio.client.gateway import GatewayChatClient
from llmops_studio.client.models import ChatMessage


class TestGatewayClient:
    @staticmethod
    def client(handler) -> GatewayChatClient:
        return GatewayChatClient(
            "http://gateway:8080", transport=httpx.MockTransport(handler)
        )

    def test_models_are_the_sorted_ids_of_the_openai_list(self):
        def answer(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/v1/models"
            data = [{"id": "qwen2.5:7b"}, {"id": "fast"}, {"id": "llama3.2:3b"}]
            return httpx.Response(200, json={"object": "list", "data": data})

        models = asyncio.run(self.client(answer).models())
        assert models == ["fast", "llama3.2:3b", "qwen2.5:7b"]

    def test_unreachable_gateway_gives_none(self):
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        client = self.client(refuse)
        assert asyncio.run(client.models()) is None
        assert asyncio.run(client.health()) is None

    def test_health_is_the_body_of_the_gateway(self):
        def answer(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"status": "healthy", "egress_mode": "local-only"}
            )

        health = asyncio.run(self.client(answer).health())
        assert health["egress_mode"] == "local-only"


class TestUpstreamLatency:
    """The latency is the model's time, not the gateway queue."""

    @staticmethod
    def reply_latency(headers: dict[str, str]) -> float:
        transport = httpx.MockTransport(UpstreamAnswer(headers))
        client = GatewayChatClient("http://gateway:8080", transport=transport)
        message = ChatMessage(role="user", content="hi")
        reply = asyncio.run(client.chat("mock", [message], 0.0, 8))
        return reply.latency_s

    def test_latency_is_the_upstream_seconds_header(self):
        assert self.reply_latency({"X-Upstream-Seconds": "0.2500"}) == 0.25

    def test_latency_without_header_is_the_call_time(self):
        latency = self.reply_latency({})

        assert 0 <= latency < 5


class UpstreamAnswer:
    """A gateway answer with the given headers."""

    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = {"choices": [{"message": {"content": "yes"}}], "usage": {}}
        return httpx.Response(200, json=body, headers=self.headers)


class TestStreamedChat:
    """The client streams; the gateway's times win over its own."""

    @staticmethod
    def events(*chunks: dict) -> bytes:
        lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
        return ("".join(lines) + "data: [DONE]\n\n").encode()

    def reply(self, body: bytes):
        seen = {}

        def answer(request: httpx.Request) -> httpx.Response:
            seen.update(json.loads(request.content))
            return httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            )

        client = GatewayChatClient(
            "http://gateway:8080", transport=httpx.MockTransport(answer)
        )
        message = ChatMessage(role="user", content="hi")
        return asyncio.run(client.chat("mock", [message], 0.0, 8)), seen

    def test_text_tokens_and_gateway_times(self):
        body = self.events(
            {"choices": [{"delta": {"role": "assistant", "content": ""}}]},
            {"choices": [{"delta": {"content": "Hel"}}]},
            {"choices": [{"delta": {"content": "lo"}}]},
            {
                "choices": [],
                "usage": {"prompt_tokens": 7, "completion_tokens": 2},
                "x_llmops": {"upstream_s": 0.4, "first_token_s": 0.1},
            },
        )

        reply, request = self.reply(body)

        assert request["stream"] is True
        assert request["stream_options"] == {"include_usage": True}
        assert reply.output == "Hello"
        assert (reply.latency_s, reply.ttft_s) == (0.4, 0.1)
        assert (reply.prompt_tokens, reply.completion_tokens) == (7, 2)

    def test_without_gateway_times_the_client_measures(self):
        body = self.events({"choices": [{"delta": {"content": "ok"}}]})

        reply, _ = self.reply(body)

        assert reply.output == "ok"
        assert reply.ttft_s is not None
        assert 0 <= reply.ttft_s <= reply.latency_s
        assert reply.completion_tokens is None

    def test_a_stream_that_ends_with_an_error_raises(self):
        body = self.events(
            {"choices": [{"delta": {"role": "assistant", "content": ""}}]},
            {"choices": [{"delta": {}, "finish_reason": "error"}]},
        )

        with pytest.raises(StreamFailedError, match="model 'mock'"):
            self.reply(body)

    def test_an_error_status_raises(self):
        def refuse(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"error": {"code": "rate_limited"}})

        client = GatewayChatClient(
            "http://gateway:8080", transport=httpx.MockTransport(refuse)
        )
        message = ChatMessage(role="user", content="hi")
        try:
            asyncio.run(client.chat("mock", [message], 0.0, 8))
        except httpx.HTTPStatusError as error:
            assert error.response.status_code == 429
        else:
            raise AssertionError("a 429 must raise")
