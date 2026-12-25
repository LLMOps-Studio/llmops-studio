"""The check services of the projects."""

import builtins
import secrets
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import CheckServiceRow, OutboundHostRow, RunRow, UserRow
from evenbeam.errors import NotFoundError
from evenbeam.outbound import HostState, OutboundService, SecretBox
from evenbeam.projects import ProjectScope

from .judge import ServiceJudge
from .models import (
    CheckServiceCreated,
    CheckServiceRecord,
    JudgedAnswer,
    ServiceTrial,
    Verdict,
)


class ServiceDirectory:
    """A lead registers a service; an admin allows its address. The address
    and the signing key are encrypted in the database."""

    READ = "agent.read"
    WRITE = "agent.update"

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        outbound: OutboundService,
        box: SecretBox,
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._outbound = outbound
        self._box = box

    async def list(
        self, principal: Principal, project: str
    ) -> list[CheckServiceRecord]:
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, self.READ, write=False
            )
            services = await session.scalars(
                select(CheckServiceRow)
                .where(
                    CheckServiceRow.project_id == row.id,
                    CheckServiceRow.archived_at.is_(None),
                )
                .order_by(CheckServiceRow.name)
            )
            return [await self._record(session, row.slug, s) for s in services.all()]

    async def save(
        self, principal: Principal, project: str, name: str, url: str
    ) -> CheckServiceCreated:
        """Add a service or change its address. Audit: check_service.save."""
        async with self._database.session() as session, session.begin():
            row = await self._scope.require(session, principal, project, self.WRITE)
            await self._outbound.ask(session, principal, url, "checks")
            service = await self._find(session, row.id, name)
            secret = None
            if service is None:
                secret = f"evs_{secrets.token_urlsafe(24)}"
                service = CheckServiceRow(
                    project_id=row.id,
                    name=name,
                    secret=self._box.lock(secret),
                    created_by=principal.user_id,
                    created_at=datetime.now(UTC),
                )
                session.add(service)
            self._scope.check_open(f"the service '{name}'", service.archived_at)
            service.host = self._outbound.guard.host_key(url)
            service.url = self._box.lock(url.strip())
            await session.flush()
            AuditLog.add(
                session,
                principal.user_id,
                "check_service.save",
                f"check_service:{row.slug}/{name}",
                detail={"host": service.host},
                project_id=row.id,
            )
            record = await self._record(session, row.slug, service)
            return CheckServiceCreated(**record.model_dump(), secret=secret)

    async def remove(
        self, principal: Principal, project: str, name: str
    ) -> builtins.list[CheckServiceRecord]:
        async with self._database.session() as session, session.begin():
            row = await self._scope.require(session, principal, project, self.WRITE)
            service = await self._find(session, row.id, name)
            if service is None or service.archived_at is not None:
                raise NotFoundError(f"project '{row.slug}' has no service '{name}'")
            service.archived_at = datetime.now(UTC)
            AuditLog.add(
                session,
                principal.user_id,
                "check_service.remove",
                f"check_service:{row.slug}/{name}",
                project_id=row.id,
            )
        return await self.list(principal, project)

    async def trial(
        self, principal: Principal, project: str, name: str, body: ServiceTrial
    ) -> Verdict:
        """Send one made-up answer to the service."""
        async with self._database.session() as session:
            row = await self._scope.require(session, principal, project, self.WRITE)
            judge = await self._judge(session, row.id, name)
        return await judge.ask(
            JudgedAnswer(
                item_id="test",
                fields={"question": body.question} if body.question else {},
                expected=body.expected,
                answer=body.answer,
            )
        )

    async def judge(self, run_id: str, name: str) -> ServiceJudge:
        """The service of the run's project; a run cannot name another one."""
        async with self._database.session() as session:
            run = await session.get(RunRow, run_id)
            if run is None:
                raise NotFoundError(f"run '{run_id}' does not exist")
            return await self._judge(session, run.project_id, name)

    async def _judge(
        self, session: AsyncSession, project_id: int, name: str
    ) -> ServiceJudge:
        service = await self._find(session, project_id, name)
        if service is None or service.archived_at is not None:
            raise NotFoundError(f"the project has no check service '{name}'")
        return ServiceJudge(
            self._outbound,
            f"service {name}",
            self._box.open(service.url),
            self._box.open(service.secret),
        )

    @staticmethod
    async def _find(
        session: AsyncSession, project_id: int, name: str
    ) -> CheckServiceRow | None:
        return await session.scalar(
            select(CheckServiceRow).where(
                CheckServiceRow.project_id == project_id, CheckServiceRow.name == name
            )
        )

    @staticmethod
    async def _record(
        session: AsyncSession, project: str, row: CheckServiceRow
    ) -> CheckServiceRecord:
        host = await session.get(OutboundHostRow, row.host)
        creator = await session.get(UserRow, row.created_by) if row.created_by else None
        return CheckServiceRecord(
            project=project,
            name=row.name,
            host=row.host,
            state=HostState(host.state) if host else HostState.ASKED,
            created_by=creator.username if creator else None,
            created_at=row.created_at,
        )
