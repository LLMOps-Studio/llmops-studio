"""Finds the principal of a request: bearer API key or session cookie."""

from fastapi import Request, Response

from llmops_studio.errors import CsrfError, UnauthenticatedError

from .credentials import Tokens
from .models import Principal, SessionGrant
from .service import AuthService


class Authenticator:
    """Bearer keys (CI, service accounts) need no CSRF token: a browser does
    not add them by itself. A session cookie is sent by the browser on any
    request to this site, so every state-changing request with a cookie
    must also carry the CSRF token in a header (double submit). A page on
    another site cannot read the token, so it cannot forge the header.
    """

    SESSION_COOKIE = "studio_session"
    CSRF_COOKIE = "studio_csrf"
    CSRF_HEADER = "X-CSRF-Token"
    SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

    def __init__(self, service: AuthService, secure_cookies: bool) -> None:
        self._service = service
        self._secure = secure_cookies

    async def principal(self, request: Request) -> Principal:
        header = request.headers.get("authorization", "")
        scheme, _, credential = header.partition(" ")
        if scheme.lower() == "bearer" and credential.strip():
            return await self._service.from_api_key(credential.strip())

        token = request.cookies.get(self.SESSION_COOKIE)
        if not token:
            raise UnauthenticatedError()
        principal = await self._service.from_session(token)
        if request.method not in self.SAFE_METHODS:
            sent = request.headers.get(self.CSRF_HEADER, "")
            if not sent or not Tokens.same(sent, principal.csrf_token or ""):
                raise CsrfError()
        return principal

    def set_cookies(self, response: Response, grant: SessionGrant) -> None:
        max_age = int(AuthService.SESSION_TTL.total_seconds())
        response.set_cookie(
            self.SESSION_COOKIE,
            grant.token,
            max_age=max_age,
            httponly=True,
            secure=self._secure,
            samesite="strict",
            path="/",
        )
        # Readable by the UI script, which copies it into the header.
        response.set_cookie(
            self.CSRF_COOKIE,
            grant.csrf_token,
            max_age=max_age,
            httponly=False,
            secure=self._secure,
            samesite="strict",
            path="/",
        )

    def clear_cookies(self, response: Response) -> None:
        for name in (self.SESSION_COOKIE, self.CSRF_COOKIE):
            response.delete_cookie(
                name, path="/", secure=self._secure, samesite="strict"
            )

    @staticmethod
    def address(request: Request) -> str:
        # uvicorn --proxy-headers sets this from the trusted nginx proxy.
        return request.client.host if request.client else "unknown"
