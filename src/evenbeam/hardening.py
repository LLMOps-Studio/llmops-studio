"""Limits and headers that every request of the API gets."""

import json
from typing import ClassVar

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class BodyLimit:
    """Refuses a request body over the limit, also one that does not tell
    its size, before it fills the memory."""

    # An upload of 10 MB with its form fields.
    MAX_BYTES: ClassVar[int] = 12 * 1024 * 1024

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        told = Headers(scope=scope).get("content-length", "0")
        if not told.isdigit() or int(told) > self.MAX_BYTES:
            await self._refuse(send)
            return
        counted = _CountedBody(receive, send, self.MAX_BYTES)
        try:
            await self._app(scope, counted.receive, counted.send)
        except BodyTooLargeError:
            pass
        if counted.over and not counted.answered:
            await self._refuse(send)

    async def _refuse(self, send: Send) -> None:
        error = {
            "code": "too_large",
            "message": f"the request is over {self.MAX_BYTES // 1024 // 1024} MB",
            "details": [],
        }
        body = json.dumps({"error": error}).encode()
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"connection", b"close"),
        ]
        await send({"type": "http.response.start", "status": 413, "headers": headers})
        await send({"type": "http.response.body", "body": body})


class BodyTooLargeError(Exception):
    """More bytes came than the request may have."""


class _CountedBody:
    def __init__(self, receive: Receive, send: Send, limit: int) -> None:
        self._receive = receive
        self._send = send
        self._left = limit
        self.over = False
        self.answered = False

    async def receive(self) -> Message:
        message = await self._receive()
        self._left -= len(message.get("body", b""))
        if self._left < 0:
            self.over = True
            raise BodyTooLargeError
        return message

    async def send(self, message: Message) -> None:
        # FastAPI makes a 400 of the error above; BodyLimit says 413 instead.
        if self.over and not self.answered:
            return
        self.answered = True
        await self._send(message)


class SafeHeaders:
    """An answer of the API is data: a browser never runs it as a page, no
    site shows it in a frame, and no cache keeps it."""

    HEADERS: ClassVar[dict[str, str]] = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
    }
    # Only under /api: /docs is a page with scripts.
    API_HEADERS: ClassVar[dict[str, str]] = {
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; sandbox",
        "Cache-Control": "no-store",
    }

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        api = scope["path"].startswith("/api/")
        extra = {**self.HEADERS, **(self.API_HEADERS if api else {})}
        await self._app(scope, receive, _HeaderSender(send, extra))


class _HeaderSender:
    def __init__(self, send: Send, extra: dict[str, str]) -> None:
        self._send = send
        self._extra = extra

    async def __call__(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            for name, value in self._extra.items():
                headers.setdefault(name, value)
        await self._send(message)
