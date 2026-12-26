"""The list of outside addresses. A request goes only to an allowed one."""

import builtins
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.client.gateway import GatewayChatClient
from evenbeam.db import Database
from evenbeam.db.tables import OutboundHostRow, UserRow
from evenbeam.errors import NotFoundError

from .addresses import AddressGuard
from .client import OutboundClient
from .errors import OutboundError
from .models import HostDecision, HostState, OutboundHost


class OutboundService:
    """A lead names an address; an admin allows its host once.

    In local-only mode a request to the internet is refused, whatever the
    list says: that mode promises that no text leaves the network.
    """

    PERMISSION = "platform.admin"
    LOCAL_ONLY = "local-only"

    def __init__(
        self, database: Database, policy: AccessPolicy, gateway: GatewayChatClient
    ) -> None:
        self._database = database
        self._policy = policy
        self.gateway = gateway
        self.guard = AddressGuard()
        self.client = OutboundClient()

    # -------------------------------------------------------------- list

    async def list(self, principal: Principal) -> list[OutboundHost]:
        self._policy.require(principal, self.PERMISSION)
        async with self._database.session() as session:
            rows = await session.scalars(
                select(OutboundHostRow).order_by(OutboundHostRow.host)
            )
            return [await self._record(session, row) for row in rows.all()]

    async def ask(
        self, session: AsyncSession, principal: Principal, url: str, purpose: str
    ) -> HostState:
        """Name the host of ``url`` for the admin. An admin who names it
        allows it in the same step."""
        target = await self.guard.check(url)
        row = await session.get(OutboundHostRow, target.key)
        if row is None:
            row = OutboundHostRow(
                host=target.key,
                state=HostState.ASKED.value,
                purpose=purpose,
                asked_by=principal.user_id,
                asked_at=datetime.now(UTC),
            )
            session.add(row)
        elif purpose not in row.purpose.split(", "):
            row.purpose = f"{row.purpose}, {purpose}"
        if principal.is_admin and row.state == HostState.ASKED.value:
            row.state = HostState.ALLOWED.value
            row.decided_by = principal.user_id
            self._audit(session, principal, row, "")
        await session.flush()
        return HostState(row.state)

    async def decide(
        self, principal: Principal, host: str, decision: HostDecision
    ) -> builtins.list[OutboundHost]:
        """Allow or refuse a host. Audit: outbound.allowed, outbound.refused."""
        self._policy.require(principal, self.PERMISSION)
        async with self._database.session() as session, session.begin():
            row = await session.get(OutboundHostRow, host)
            if row is None:
                raise NotFoundError(f"nobody asked for the address '{host}'")
            row.state = decision.state.value
            row.decided_by = principal.user_id
            self._audit(session, principal, row, decision.reason)
        return await self.list(principal)

    # -------------------------------------------------------------- send

    async def post(
        self, url: str, body: dict[str, Any], secret: str | None = None
    ) -> bytes:
        """The answer of the address. The checks run for each request: a
        name can get another IP at any time."""
        target = await self.guard.check(url)
        async with self._database.session() as session:
            row = await session.get(OutboundHostRow, target.key)
        if row is None or row.state != HostState.ALLOWED.value:
            raise OutboundError(
                f"an admin did not allow requests to {target.key} "
                "(Operate, Providers, Other addresses)"
            )
        if target.leaves_network and await self._local_only():
            raise OutboundError(
                f"{target.key} is on the internet and the egress mode is local-only"
            )
        return await self.client.post(target, body, secret)

    async def _local_only(self) -> bool:
        """An unknown mode counts as local-only: no text leaves by mistake."""
        health = await self.gateway.health()
        return (health or {}).get("egress_mode", self.LOCAL_ONLY) == self.LOCAL_ONLY

    @staticmethod
    def _audit(
        session: AsyncSession, principal: Principal, row: OutboundHostRow, reason: str
    ) -> None:
        AuditLog.add(
            session,
            principal.user_id,
            f"outbound.{row.state}",
            f"host:{row.host}",
            reason=reason,
            detail={"purpose": row.purpose},
        )

    @staticmethod
    async def _record(session: AsyncSession, row: OutboundHostRow) -> OutboundHost:
        asked = await session.get(UserRow, row.asked_by) if row.asked_by else None
        decided = await session.get(UserRow, row.decided_by) if row.decided_by else None
        return OutboundHost(
            host=row.host,
            state=HostState(row.state),
            purpose=row.purpose,
            asked_by=asked.username if asked else None,
            asked_at=row.asked_at,
            decided_by=decided.username if decided else None,
        )
