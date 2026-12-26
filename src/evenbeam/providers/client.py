"""Calls to the admin API of evenbeam-gateway with the admin key of studio-core."""

import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from evenbeam_sdk.client.auth import GatewayAuth

from evenbeam.errors import StudioError

from .errors import GatewayAdminError, GatewayRefusedError
from .models import OllamaReport, ProviderReport, UpstreamModels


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

    async def set_egress(
        self, mode: str | None, hosts: list[str] | None
    ) -> ProviderReport:
        body = {"mode": mode, "allowlist": hosts}
        changes = {name: value for name, value in body.items() if value is not None}
        return await self._change("PUT", "/admin/egress", changes)

    async def set_key(self, provider: str, key: str | None) -> ProviderReport:
        """None: forget the key of the app."""
        path = f"/admin/providers/{self._quote(provider)}/key"
        if key is None:
            return await self._change("DELETE", path)
        return await self._change("PUT", path, {"key": key})

    async def add_provider(self, name: str, base_url: str) -> ProviderReport:
        path = f"/admin/providers/{self._quote(name)}"
        return await self._change("PUT", path, {"base_url": base_url})

    async def remove_provider(self, name: str) -> ProviderReport:
        return await self._change("DELETE", f"/admin/providers/{self._quote(name)}")

    async def upstream_models(self, provider: str) -> UpstreamModels:
        path = f"/admin/providers/{self._quote(provider)}/models"
        return UpstreamModels.model_validate(await self._call("GET", path))

    async def add_model(self, name: str, provider: str, model: str) -> ProviderReport:
        body = {"provider": provider, "model": model}
        return await self._change("PUT", f"/admin/models/{self._quote(name)}", body)

    async def remove_model(self, name: str) -> ProviderReport:
        return await self._change("DELETE", f"/admin/models/{self._quote(name)}")

    async def ollama(self) -> OllamaReport:
        return OllamaReport.model_validate(await self._call("GET", "/admin/ollama"))

    async def set_ollama(self, url: str | None) -> OllamaReport:
        body = await self._call("PUT", "/admin/ollama", {"url": url})
        return OllamaReport.model_validate(body)

    async def _change(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> ProviderReport:
        return ProviderReport.model_validate(await self._call(method, path, body))

    @staticmethod
    def _quote(name: str) -> str:
        return quote(name, safe="")

    @staticmethod
    def _refused(response: httpx.Response) -> StudioError:
        """The reason that the gateway gives."""
        try:
            error = response.json()["error"]
            return GatewayRefusedError(
                response.status_code, str(error["code"]), str(error["message"])
            )
        except (ValueError, KeyError, TypeError):
            return GatewayAdminError(
                f"the gateway refused the call: HTTP {response.status_code}"
            )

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
            raise self._refused(response)
        return response.json()

    async def close(self) -> None:
        await self._client.aclose()
