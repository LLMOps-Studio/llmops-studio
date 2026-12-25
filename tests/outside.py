"""Outside addresses for tests: no DNS and no network."""

import json

import httpx

from evenbeam.outbound import OutboundClient


class Outside:
    """Answers for every outside address, and keeps the requests."""

    NAMES = {  # noqa: RUF012
        "checks.example.com": ["93.184.216.34"],
        "hooks.example.com": ["93.184.216.35"],
        "lan.example.com": ["192.168.1.20"],
        "sneaky.example.com": ["127.0.0.1"],
        "cloud.example.com": ["169.254.169.254"],
        "alias.example.com": ["172.28.0.9"],
        "postgres": ["172.28.0.9"],
    }

    def __init__(self, studio, mode: str = "allowlist") -> None:
        self.mode = mode
        self.requests: list[httpx.Request] = []
        self.answer = lambda _: httpx.Response(200, json={"pass": True})
        studio.outbound.guard.resolve = self.resolve
        studio.outbound.gateway = self
        studio.outbound.client = OutboundClient(httpx.MockTransport(self.handle))

    async def resolve(self, host: str) -> list[str]:
        return self.NAMES.get(host, [])

    async def health(self) -> dict:
        return {"egress_mode": self.mode}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]
