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
    PasswordLinkPreview,
    PasswordLinkRecord,
    PasswordLinkService,
    PasswordReset,
    ProfileUpdate,
)


class AuthRoutes:
    def __init__(
        self,
        service: AuthService,
        accounts: AccountService,
        links: PasswordLinkService,
        authenticator: Authenticator,
        policy: AccessPolicy,
    ) -> None:
        self._service = service
        self._accounts = accounts
        self._links = links
        self._auth = authenticator
        self._policy = policy
        self.router = APIRouter(prefix="/api/v1", tags=["auth"])
        routes = [
            ("/auth/login", self.login, "POST", MeResponse, 200),
            ("/auth/logout", self.logout, "POST", None, 204),
            ("/me", self.me, "GET", MeResponse, 200),
            ("/me", self.change_profile, "PATCH", MeResponse, 200),
            ("/me/password", self.change_password, "PUT", None, 204),
            ("/me/password-links", self.my_links, "GET", list[PasswordLinkRecord], 200),
            ("/me/password-links/cancel", self.cancel_link, "POST", None, 204),
            ("/me/password-links/seen", self.links_seen, "POST", None, 204),
            ("/password-links/{token}", self.link, "GET", PasswordLinkPreview, 200),
            ("/password-links/{token}", self.use_link, "POST", MeResponse, 200),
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

    async def change_profile(self, body: ProfileUpdate, request: Request) -> MeResponse:
        principal = await self._auth.principal(request)
        return self._policy.describe(
            await self._accounts.change_profile(principal, body)
        )

    async def change_password(self, body: PasswordChange, request: Request) -> None:
        """The other sessions of the user end; this one stays."""
        await self._accounts.change_password(
            await self._auth.principal(request),
            body,
            request.cookies.get(Authenticator.SESSION_COOKIE),
            self._auth.address(request),
        )

    async def my_links(self, request: Request) -> list[PasswordLinkRecord]:
        """The password links that an admin made for you, newest first."""
        return await self._links.mine(await self._auth.principal(request))

    async def cancel_link(self, request: Request) -> None:
        """Stop the open link; your password stays."""
        await self._links.cancel(await self._auth.principal(request))

    async def links_seen(self, request: Request) -> None:
        """You read that a link changed your password."""
        await self._links.seen(await self._auth.principal(request))

    async def link(self, token: str) -> PasswordLinkPreview:
        return await self._links.preview(token)

    async def use_link(
        self, token: str, body: PasswordReset, request: Request, response: Response
    ) -> MeResponse:
        """Set the own password with a link, then sign in with it."""
        address = self._auth.address(request)
        username = await self._links.use(token, body.password, address)
        grant = await self._service.login(username, body.password, address)
        self._auth.set_cookies(response, grant)
        return self._policy.describe(grant.principal)

    async def list_keys(self, request: Request) -> list[ApiKeyRecord]:
        return await self._service.list_api_keys(await self._auth.principal(request))

    async def create_key(self, body: ApiKeyCreate, request: Request) -> ApiKeyCreated:
        return await self._service.create_api_key(
            await self._auth.principal(request), body
        )

    async def revoke_key(self, prefix: str, request: Request) -> None:
        await self._service.revoke_api_key(await self._auth.principal(request), prefix)
