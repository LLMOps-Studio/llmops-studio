"""Calls to the admin API of evenbeam-gateway with the admin key of studio-core."""

import os
from pathlib import Path
from typing import Any

import httpx
from evenbeam_sdk.client.auth import GatewayAuth

from .errors import GatewayAdminError
from .models import ProviderReport


class GatewayAdminClient:
    """The key comes from a file (GATEWAY_ADMIN_KEY_FILE, a .env line
    ``LLM_API_KEY=...``); only studio-core has it, not the workers."""

    KEY_VARIABLE = "LLM_API_KEY"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers=GatewayAuth.headers(api_key) if api_key else {},
            timeout=10.0,
            transport=transport,
        )

    @classmethod
    def from_env(cls) -> "GatewayAdminClient":
        base_url = os.getenv("GATEWAY_URL") or os.getenv(
            "OLLAMA_HOST", "http://localhost:8080"
        )
        return cls(base_url, cls.read_key(os.getenv("GATEWAY_ADMIN_KEY_FILE", "")))

    @classmethod
    def read_key(cls, path: str) -> str | None:
        if not path or not Path(path).is_file():
            return None
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{cls.KEY_VARIABLE}="):
                return line.split("=", 1)[1].strip() or None
        return None

    async def providers(self) -> ProviderReport:
        return ProviderReport.model_validate(
            await self._call("GET", "/admin/providers")
        )

    async def set_allowlist(self, hosts: list[str]) -> ProviderReport:
        body = await self._call("PUT", "/admin/egress", {"allowlist": hosts})
        return ProviderReport.model_validate(body)

    async def _call(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not self._api_key:
            raise GatewayAdminError(
                "studio-core has no gateway admin key (GATEWAY_ADMIN_KEY_FILE); "
                "run make keys and restart the stack"
            )
        try:
            response = await self._client.request(method, path, json=body)
        except httpx.HTTPError as error:
            raise GatewayAdminError(f"the gateway does not answer: {error}") from error
        if response.is_error:
            raise GatewayAdminError(
                f"the gateway refused {method} {path}: HTTP {response.status_code}"
            )
        return response.json()

    async def close(self) -> None:
        await self._client.aclose()
