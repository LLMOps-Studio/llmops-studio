"""Requests to outside addresses: who allows them and what is refused."""

import asyncio
import hashlib
import hmac

import httpx
import pytest
from outside import Outside

from evenbeam.outbound import (
    AddressGuard,
    AddressRefusedError,
    OutboundClient,
    OutboundError,
    SecretBox,
)


class TestAddresses:
    @pytest.fixture
    def guard(self):
        guard = AddressGuard()
        guard.resolve = lambda host: self.found(host)
        return guard

    @staticmethod
    async def found(host: str) -> list[str]:
        return Outside.NAMES.get(host, [])

    @pytest.mark.parametrize(
        "url",
        [
            "ftp://checks.example.com",
            "checks.example.com",
            "https://user:pw@checks.example.com/",
            "http://checks.example.com/",  # the internet needs https
            "http://gateway:8080/admin/providers",
            "http://postgres:5432/",
            "https://sneaky.example.com/",  # a name for this container
            "https://cloud.example.com/",  # cloud credentials
            "http://alias.example.com/",  # another name of an own service
        ],
    )
    def test_refused_addresses(self, guard, url):
        with pytest.raises(AddressRefusedError):
            asyncio.run(guard.check(url))

    def test_own_network_may_use_http(self, guard):
        target = asyncio.run(guard.check("http://LAN.example.com:9000/check?a=1"))
        assert target.key == "lan.example.com:9000"
        assert target.url == "http://192.168.1.20:9000/check?a=1"
        assert not target.leaves_network


class TestClient:
    def post(self, answer, **more):
        seen = []

        def handle(request):
            seen.append(request)
            return answer

        guard = AddressGuard()
        guard.resolve = TestAddresses.found
        target = asyncio.run(guard.check("https://checks.example.com/v1"))
        client = OutboundClient(httpx.MockTransport(handle))
        return asyncio.run(client.post(target, {"a": 1}, **more)), seen[0]

    def test_request_goes_to_the_checked_ip_with_a_signature(self):
        _, request = self.post(httpx.Response(200, json={}), secret="key")
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == "checks.example.com"
        assert request.extensions["sni_hostname"] == "checks.example.com"
        moment, digest = (
            part.split("=")[1]
            for part in request.headers["X-Evenbeam-Signature"].split(",")
        )
        signed = f"{moment}.".encode() + request.content
        assert digest == hmac.new(b"key", signed, hashlib.sha256).hexdigest()

    @pytest.mark.parametrize(
        "answer",
        [
            httpx.Response(302, headers={"location": "http://gateway:8080/"}),
            httpx.Response(500),
            httpx.Response(200, content=b"x" * 70_000),
        ],
    )
    def test_redirect_error_and_large_answer_fail(self, answer):
        with pytest.raises(OutboundError):
            self.post(answer)


class TestSecretBox:
    def test_secret_needs_the_key_file(self, tmp_path):
        box = SecretBox(tmp_path / "a" / "key")
        locked = box.lock("https://hooks.example.com/T1")
        assert "hooks" not in locked
        assert SecretBox(tmp_path / "a" / "key").open(locked).endswith("/T1")
        assert (tmp_path / "a" / "key").stat().st_mode & 0o077 == 0
