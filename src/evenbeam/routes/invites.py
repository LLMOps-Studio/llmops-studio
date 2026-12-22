"""Team invite links: ``/api/v1/teams/{team}/invites`` for leads and
``/api/v1/invites/{token}`` for the person who signs up."""

from fastapi import APIRouter, Request, Response

from evenbeam.auth import AccessPolicy, Authenticator, AuthService, MeResponse
from evenbeam.invites import (
    InviteAccept,
    InviteCreate,
    InviteCreated,
    InvitePreview,
    InviteRecord,
    InviteService,
)


class InviteRoutes:
    def __init__(
        self,
        invites: InviteService,
        auth: AuthService,
        authenticator: Authenticator,
        policy: AccessPolicy,
    ) -> None:
        self._invites = invites
        self._auth_service = auth
        self._auth = authenticator
        self._policy = policy
        self.router = APIRouter(prefix="/api/v1", tags=["invites"])
        routes = [
            (
                "/teams/{team}/invites",
                self.list_invites,
                "GET",
                list[InviteRecord],
                200,
            ),
            ("/teams/{team}/invites", self.create, "POST", InviteCreated, 201),
            ("/teams/{team}/invites/{prefix}", self.revoke, "DELETE", None, 204),
            ("/invites/{token}", self.preview, "GET", InvitePreview, 200),
            ("/invites/{token}/accept", self.accept, "POST", MeResponse, 201),
        ]
        for path, endpoint, method, model, status in routes:
            self.router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model=model,
                status_code=status,
            )

    async def list_invites(self, team: str, request: Request) -> list[InviteRecord]:
        return await self._invites.list_invites(
            await self._auth.principal(request), team
        )

    async def create(
        self, team: str, body: InviteCreate, request: Request
    ) -> InviteCreated:
        return await self._invites.create(
            await self._auth.principal(request), team, body
        )

    async def revoke(self, team: str, prefix: str, request: Request) -> None:
        await self._invites.revoke(await self._auth.principal(request), team, prefix)

    async def preview(self, token: str) -> InvitePreview:
        return await self._invites.preview(token)

    async def accept(
        self, token: str, body: InviteAccept, request: Request, response: Response
    ) -> MeResponse:
        """Sign up with the link, then sign in: the response sets the cookies."""
        address = self._auth.address(request)
        await self._invites.accept(token, body, address)
        grant = await self._auth_service.login(body.username, body.password, address)
        self._auth.set_cookies(response, grant)
        return self._policy.describe(grant.principal)
