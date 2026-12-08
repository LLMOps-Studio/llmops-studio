import asyncio

import httpx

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
