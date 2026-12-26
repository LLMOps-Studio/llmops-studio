"""Outside addresses and the decision of the admin about each."""

import ipaddress
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class HostState(StrEnum):
    # Somebody wants to use it; no request goes there yet.
    ASKED = "asked"
    ALLOWED = "allowed"
    REFUSED = "refused"


class OutboundHost(BaseModel):
    host: str
    state: HostState
    # What it is for: checks or messages.
    purpose: str
    asked_by: str | None
    asked_at: datetime
    decided_by: str | None = None


class HostDecision(BaseModel):
    state: Literal[HostState.ALLOWED, HostState.REFUSED]
    reason: str = Field(default="", max_length=500)


class OutboundTarget(BaseModel):
    """A checked address, with the IP that the check saw. The request goes to
    this IP, so a second DNS answer cannot send it to another place."""

    scheme: str
    host: str
    port: int
    # Path and query.
    path: str
    ip: str

    @property
    def key(self) -> str:
        """The host as the admin sees it; the port only when it is unusual."""
        usual = {"https": 443, "http": 80}[self.scheme]
        name = f"[{self.host}]" if ":" in self.host else self.host
        return name if self.port == usual else f"{name}:{self.port}"

    @property
    def leaves_network(self) -> bool:
        return ipaddress.ip_address(self.ip).is_global

    @property
    def url(self) -> str:
        name = f"[{self.ip}]" if ":" in self.ip else self.ip
        return f"{self.scheme}://{name}:{self.port}{self.path}"
