"""Which labs this deployment runs.

A lab of a compose profile that is not started has no container, so its
service name does not resolve: the lab is not installed. An installed lab
is healthy when its /health answers.
"""

import asyncio
import socket
from collections.abc import Awaitable, Callable
from typing import ClassVar
from urllib.parse import urlparse

import httpx

from .labs import LabClient
from .models import LabStatus


class LabDirectory:
    # lab -> the compose profile that starts it (evenbeam-platform)
    PROFILES: ClassVar[dict[str, str]] = {
        "prompt": "lab-prompt",
        "schema": "lab-schema",
        "review": "lab-review",
        "memory": "lab-memory",
        "rag": "lab-rag",
    }

    def __init__(
        self,
        urls: dict[str, str],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._urls = {lab: url.rstrip("/") for lab, url in urls.items()}
        self._transport = transport
        # The labs that an admin turned off in the app.
        self.off: Callable[[], Awaitable[set[str]]] | None = None

    @classmethod
    def from_env(cls) -> "LabDirectory":
        return cls(LabClient.from_env().urls)

    async def installed(self, lab: str) -> bool:
        host = urlparse(self._urls.get(lab, "")).hostname
        if not host:
            return False
        try:
            await asyncio.get_running_loop().getaddrinfo(host, None)
        except (socket.gaierror, UnicodeError):
            return False
        return True

    async def missing(self, labs: set[str]) -> list[str]:
        """The labs of ``labs`` that are not installed, sorted."""
        return sorted([lab for lab in labs if not await self.installed(lab)])

    async def turned_off(self, labs: set[str]) -> list[str]:
        """The labs of ``labs`` that an admin turned off, sorted."""
        return sorted(labs & await self.off()) if self.off and labs else []

    @staticmethod
    def off_message(labs: list[str]) -> str:
        return (
            f"turned off: the {' and the '.join(labs)} lab; an admin can turn it on"
            " (Operate, Labs)"
        )

    async def statuses(self) -> list[LabStatus]:
        off = await self.off() if self.off else set()
        async with httpx.AsyncClient(timeout=2.0, transport=self._transport) as client:
            found = list(
                await asyncio.gather(
                    *(self._status(client, lab) for lab in sorted(self._urls))
                )
            )
        return [
            (
                status.model_copy(update={"off": True, "healthy": False})
                if status.name in off
                else status
            )
            for status in found
        ]

    async def _status(self, client: httpx.AsyncClient, lab: str) -> LabStatus:
        installed = await self.installed(lab)
        healthy = False
        if installed:
            try:
                response = await client.get(self._urls[lab] + "/health")
                healthy = response.is_success
            except httpx.HTTPError:
                healthy = False
        return LabStatus(
            name=lab,
            profile=self.PROFILES.get(lab, ""),
            installed=installed,
            healthy=healthy,
        )

    @classmethod
    def not_installed_message(cls, labs: list[str]) -> str:
        names = ", ".join(
            f"the {lab} lab (profile {cls.PROFILES.get(lab, '?')})" for lab in labs
        )
        return f"not installed in this deployment: {names}; start it with make up"
