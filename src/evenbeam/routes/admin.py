"""Platform administration: ``/api/v1/users``, ``/api/v1/audit``."""

from fastapi import APIRouter, Query, Request

from evenbeam.audit import AuditEntry, AuditLog
from evenbeam.auth import (
    AccessPolicy,
    Authenticator,
    AuthService,
    UserCreate,
    UserRecord,
)


class AdminRoutes:
    def __init__(
        self,
        service: AuthService,
        audit: AuditLog,
        authenticator: Authenticator,
        policy: AccessPolicy,
    ) -> None:
        self._service = service
        self._audit = audit
        self._auth = authenticator
        self._policy = policy
        self.router = APIRouter(prefix="/api/v1", tags=["admin"])
        self.router.add_api_route(
            "/users", self.list_users, methods=["GET"], response_model=list[UserRecord]
        )
        self.router.add_api_route(
            "/users",
            self.create_user,
            methods=["POST"],
            response_model=UserRecord,
            status_code=201,
        )
        self.router.add_api_route(
            "/audit", self.list_audit, methods=["GET"], response_model=list[AuditEntry]
        )

    async def list_users(self, request: Request) -> list[UserRecord]:
        self._policy.require(await self._auth.principal(request), "user.manage")
        return await self._service.list_users()

    async def create_user(self, body: UserCreate, request: Request) -> UserRecord:
        principal = await self._auth.principal(request)
        self._policy.require(principal, "user.manage")
        return await self._service.create_user(body, principal.user_id)

    async def list_audit(
        self,
        request: Request,
        limit: int = Query(default=100, ge=1, le=1000),
        action: str | None = None,
        before: int | None = Query(default=None, ge=1),
    ) -> list[AuditEntry]:
        """Newest first. ``before``: only entries older than this id, for
        the next page."""
        self._policy.require(await self._auth.principal(request), "audit.read")
        return await self._audit.list(limit, action, before=before)
