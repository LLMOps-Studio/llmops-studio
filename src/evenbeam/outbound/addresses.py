"""Which addresses Evenbeam never sends a request to."""

import asyncio
import ipaddress
import os
import socket
from collections.abc import Awaitable, Callable
from typing import ClassVar
from urllib.parse import urlsplit

from evenbeam.client.labs import LabClient

from .errors import AddressRefusedError, OutboundError
from .models import OutboundTarget


class AddressGuard:
    """Checks an address and finds its IP.

    Refused, also when an admin allows the host: the services of Evenbeam
    itself (database, queue, gateway, labs), this container, and the
    link-local addresses where clouds keep machine credentials. An address
    in the own network is fine, because a check service often runs there;
    plain http is fine only there.
    """

    # Service names of the platform stack.
    OWN_SERVICES: ClassVar[tuple[str, ...]] = (
        "chromadb",
        "gateway",
        "grafana",
        "mlflow",
        "ollama",
        "postgres",
        "prometheus",
        "studio-beat",
        "studio-core",
        "studio-ui",
        "studio-worker",
        "valkey",
    )
    # Settings with the address of a service.
    OWN_SETTINGS: ClassVar[tuple[str, ...]] = (
        "GATEWAY_URL",
        "OLLAMA_HOST",
        "VALKEY_URL",
        "STUDIO_DATABASE_URL",
        "MLFLOW_TRACKING_URI",
    )

    def __init__(self) -> None:
        self.resolve: Callable[[str], Awaitable[list[str]]] = self._dns

    async def check(self, url: str) -> OutboundTarget:
        scheme, host, port, path = self.parse(url)
        if host in self.own_hosts():
            raise AddressRefusedError(f"'{host}' is a service of Evenbeam itself")
        ips = await self.resolve(host)
        if not ips:
            raise OutboundError(f"the name '{host}' has no address")
        own: set[str] = set()
        for name in self.own_hosts():
            own.update(await self.resolve(name))
        for ip in ips:
            self._check_ip(host, ip, own)
        if scheme == "http" and ipaddress.ip_address(ips[0]).is_global:
            raise AddressRefusedError("an address on the internet must use https")
        return OutboundTarget(scheme=scheme, host=host, port=port, path=path, ip=ips[0])

    @staticmethod
    def parse(url: str) -> tuple[str, str, int, str]:
        try:
            parts = urlsplit(url.strip())
            port = parts.port
        except ValueError:
            raise AddressRefusedError("this is not a web address") from None
        host = (parts.hostname or "").rstrip(".").lower()
        if parts.scheme not in ("http", "https") or not host:
            raise AddressRefusedError(
                "give an address that starts with https:// or http://"
            )
        if parts.username or parts.password:
            raise AddressRefusedError("an address may not have a user name")
        path = parts.path or "/"
        if parts.query:
            path += f"?{parts.query}"
        return (
            parts.scheme,
            host,
            port or (443 if parts.scheme == "https" else 80),
            path,
        )

    @classmethod
    def host_key(cls, url: str) -> str:
        """The host of ``url`` as the admin sees it in the list."""
        scheme, host, port, path = cls.parse(url)
        return OutboundTarget(
            scheme=scheme, host=host, port=port, path=path, ip="0.0.0.0"
        ).key

    @classmethod
    def own_hosts(cls) -> set[str]:
        urls = [os.getenv(name, "") for name in cls.OWN_SETTINGS]
        urls += LabClient.from_env().urls.values()
        return {
            *cls.OWN_SERVICES,
            *(host for url in urls if (host := urlsplit(url).hostname)),
        }

    @staticmethod
    def _check_ip(host: str, ip: str, own: set[str]) -> None:
        address = ipaddress.ip_address(ip)
        mapped = getattr(address, "ipv4_mapped", None)
        address = mapped or address
        if (
            address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_unspecified
            or address.is_reserved
        ):
            raise AddressRefusedError(
                f"'{host}' is an internal address of the server; for a service on "
                "this computer use host.docker.internal"
            )
        if ip in own or str(address) in own:
            raise AddressRefusedError(f"'{host}' is a service of Evenbeam itself")

    @staticmethod
    async def _dns(host: str) -> list[str]:
        try:
            found = await asyncio.get_running_loop().getaddrinfo(
                host, None, type=socket.SOCK_STREAM
            )
        except (socket.gaierror, UnicodeError):
            return []
        # IPv4 first: a container often has no IPv6 route.
        found.sort(key=lambda item: item[0] != socket.AF_INET)
        return list(dict.fromkeys(str(item[4][0]) for item in found))
