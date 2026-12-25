"""One POST to a checked address, with limits."""

import hashlib
import hmac
import json
import time
from typing import Any, ClassVar

import httpx

from .errors import OutboundError
from .models import OutboundTarget


class OutboundClient:
    """No redirects, no proxy of the environment, a time limit and a size
    limit. A request with ``secret`` has a signature, so the receiver can
    check that it comes from this Evenbeam."""

    TIMEOUT_S: ClassVar[float] = 15.0
    MAX_ANSWER_BYTES: ClassVar[int] = 64 * 1024
    SIGNATURE_HEADER: ClassVar[str] = "X-Evenbeam-Signature"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def post(
        self, target: OutboundTarget, body: dict[str, Any], secret: str | None = None
    ) -> bytes:
        content = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Host": target.key,
            "User-Agent": "evenbeam",
        }
        if secret:
            headers[self.SIGNATURE_HEADER] = self.sign(content, secret)
        try:
            async with (
                httpx.AsyncClient(
                    timeout=self.TIMEOUT_S,
                    transport=self._transport,
                    follow_redirects=False,
                    trust_env=False,
                ) as client,
                client.stream(
                    "POST",
                    target.url,
                    content=content,
                    headers=headers,
                    # The certificate must fit the name, not the IP.
                    extensions={"sni_hostname": target.host},
                ) as response,
            ):
                if not response.is_success:
                    raise OutboundError(
                        f"{target.key} answered HTTP {response.status_code}"
                    )
                return await self._read(target, response)
        except httpx.HTTPError as error:
            detail = str(error) or type(error).__name__
            raise OutboundError(f"{target.key} did not answer: {detail}") from error

    async def _read(self, target: OutboundTarget, response: httpx.Response) -> bytes:
        answer = b""
        async for part in response.aiter_bytes():
            answer += part
            if len(answer) > self.MAX_ANSWER_BYTES:
                raise OutboundError(f"the answer of {target.key} is too large")
        return answer

    @classmethod
    def sign(cls, content: bytes, secret: str, at: int | None = None) -> str:
        """``t=<seconds>,v1=<HMAC-SHA256 of "<t>.<body>">``. The time lets the
        receiver refuse an old copy of a request."""
        moment = int(time.time()) if at is None else at
        digest = hmac.new(
            secret.encode("utf-8"), f"{moment}.".encode() + content, hashlib.sha256
        ).hexdigest()
        return f"t={moment},v1={digest}"
