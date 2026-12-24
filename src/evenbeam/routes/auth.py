"""Sign-in and the signed-in user: ``/api/v1/auth``, ``/api/v1/me``."""

from fastapi import APIRouter, Request, Response

from evenbeam.auth import (
    AccessPolicy,
    AccountService,
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyRecord,
    Authenticator,
    AuthService,
    LoginRequest,
    MeResponse,
    PasswordChange,
)


class AuthRoutes:
    def __init__(
        self,
        service: AuthService,
        accounts: AccountService,
        authenticator: Authenticator,
        policy: AccessPolicy,
    ) -> None:
        self._service = service
        self._accounts = accounts
        self._auth = authenticator
        self._policy = policy
        self.router = APIRouter(prefix="/api/v1", tags=["auth"])
        routes = [
            ("/auth/login", self.login, "POST", MeResponse, 200),
            ("/auth/logout", self.logout, "POST", None, 204),
            ("/me", self.me, "GET", MeResponse, 200),
            ("/me/password", self.change_password, "PUT", None, 204),
            ("/me/api-keys", self.list_keys, "GET", list[ApiKeyRecord], 200),
            ("/me/api-keys", self.create_key, "POST", ApiKeyCreated, 201),
            ("/me/api-keys/{prefix}", self.revoke_key, "DELETE", None, 204),
        ]
        for path, endpoint, method, model, status in routes:
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def login(
        self, body: LoginRequest, request: Request, response: Response
    ) -> MeResponse:
        grant = await self._service.login(
            body.username, body.password, self._auth.address(request)
        )
        self._auth.set_cookies(response, grant)
        return self._policy.describe(grant.principal)

    async def logout(self, request: Request, response: Response) -> None:
        await self._auth.principal(request)  # CSRF check for the cookie
        await self._service.logout(request.cookies[Authenticator.SESSION_COOKIE])
        self._auth.clear_cookies(response)

    async def me(self, request: Request) -> MeResponse:
        return self._policy.describe(await self._auth.principal(request))

    async def change_password(self, body: PasswordChange, request: Request) -> None:
        """The other sessions of the user end; this one stays."""
        await self._accounts.change_password(
            await self._auth.principal(request),
            body,
            request.cookies.get(Authenticator.SESSION_COOKIE),
            self._auth.address(request),
        )

    async def list_keys(self, request: Request) -> list[ApiKeyRecord]:
        return await self._service.list_api_keys(await self._auth.principal(request))

    async def create_key(self, body: ApiKeyCreate, request: Request) -> ApiKeyCreated:
        return await self._service.create_api_key(
            await self._auth.principal(request), body
        )

    async def revoke_key(self, prefix: str, request: Request) -> None:
        await self._service.revoke_api_key(await self._auth.principal(request), prefix)
