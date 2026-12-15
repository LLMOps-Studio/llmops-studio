import asyncio

import httpx

from llmops_studio.client.gateway import GatewayChatClient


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
