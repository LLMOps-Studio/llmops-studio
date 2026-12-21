"""Calls to the lab services over HTTP.

Studio does not import the labs: each lab runs as its own service, and
a lab node sends one request to its API.
"""

import os
from typing import Any, ClassVar

import httpx

from .errors import LabCallError


class LabClient:
    # lab -> (environment variable, default URL in the platform network)
    LABS: ClassVar[dict[str, tuple[str, str]]] = {
        "review": ("REVIEW_LAB_URL", "http://review-lab:8000"),
        "memory": ("MEMORY_LAB_URL", "http://memory-lab:8000"),
        "schema": ("SCHEMA_LAB_URL", "http://schema-lab:8000"),
        "prompt": ("PROMPT_LAB_URL", "http://promptops-lab:8000"),
        "rag": ("RAG_LAB_URL", "http://rag-lab:8000"),
    }

    def __init__(
        self,
        urls: dict[str, str],
        timeout_s: float = 600.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._urls = {lab: url.rstrip("/") for lab, url in urls.items()}
        self._client = httpx.AsyncClient(timeout=timeout_s, transport=transport)

    @property
    def urls(self) -> dict[str, str]:
        return dict(self._urls)

    @classmethod
    def from_env(cls) -> "LabClient":
        return cls(
            {lab: os.getenv(env, default) for lab, (env, default) in cls.LABS.items()}
        )

    async def post(self, lab: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._send(lab, path, json=body)

    async def _send(self, lab: str, path: str, **content: Any) -> dict[str, Any]:
        if lab not in self._urls:
            raise LabCallError(lab, path, "unknown lab")
        try:
            response = await self._client.post(self._urls[lab] + path, **content)
        except httpx.HTTPError as error:
            raise LabCallError(lab, path, f"{type(error).__name__}: {error}") from error
        if response.is_error:
            raise LabCallError(
                lab, path, f"HTTP {response.status_code}: {response.text[:500]}"
            )
        return response.json()

    async def upload(
        self, lab: str, path: str, filename: str, content: bytes
    ) -> dict[str, Any]:
        """Posts one file as multipart form field ``file``."""
        return await self._send(lab, path, files={"file": (filename, content)})

    async def close(self) -> None:
        await self._client.aclose()
