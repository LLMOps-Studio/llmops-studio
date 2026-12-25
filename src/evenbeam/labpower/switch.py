"""Talks to the switch in the container of a lab.

The switch (evenbeam-platform, scripts/lab_switch.py) is a small process
that starts and stops the lab next to it. So Evenbeam needs no access to
Docker.
"""

import os
from typing import Any
from urllib.parse import urlsplit

import httpx

from evenbeam.client.labs import LabClient

from .models import LabMode


class LabSwitch:
    TIMEOUT_S = 3.0

    def __init__(
        self,
        urls: dict[str, str],
        port: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._urls = urls
        self._port = port
        self._transport = transport

    @classmethod
    def from_env(cls) -> "LabSwitch":
        port = int(os.getenv("LAB_SWITCH_PORT", "8010"))
        return cls(LabClient.from_env().urls, port)

    @property
    def labs(self) -> list[str]:
        return sorted(self._urls)

    async def state(self, lab: str) -> dict[str, Any] | None:
        """None: the lab has no switch."""
        return await self._send("GET", lab)

    async def set(self, lab: str, mode: LabMode, sleep_after_min: int) -> None:
        await self._send(
            "PUT", lab, {"mode": mode.value, "sleep_after_s": sleep_after_min * 60}
        )

    async def _send(
        self, method: str, lab: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        host = urlsplit(self._urls[lab]).hostname
        try:
            async with httpx.AsyncClient(
                timeout=self.TIMEOUT_S, transport=self._transport
            ) as client:
                answer = await client.request(
                    method, f"http://{host}:{self._port}/switch", json=body
                )
                return answer.json() if answer.is_success else None
        except (httpx.HTTPError, ValueError):
            return None
