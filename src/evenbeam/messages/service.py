"""Sends a message when a person must act, and one each morning.

The inbox shows the same things and more: a message only says "look now".
A message that cannot go out never stops the work that it is about; the
page of the team shows the error.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.agents import RegistryService, Stage
from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    GateRunRow,
    MessageChannelRow,
    OutboundHostRow,
    ProjectRow,
)
from evenbeam.engine import RunResult
from evenbeam.errors import ConflictError, InvalidInputError, StudioError
from evenbeam.fleet import FleetEntry, FleetService
from evenbeam.gates import GateTrigger
from evenbeam.outbound import HostState, OutboundService, SecretBox
from evenbeam.projects import ProjectScope
from evenbeam.runs import RunFinisher

from .format import MessageFormat
from .models import (
    Channel,
    ChannelSave,
    ChannelWay,
    ProjectChannel,
    ProjectChannelSave,
    TeamChannel,
    TeamChannelSave,
)

logger = logging.getLogger(__name__)


class MessageService(RunFinisher):
    READ_TEAM = "team.read"
    WRITE_TEAM = "team.update"
    READ = "agent.read"
    WRITE = "agent.update"

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        outbound: OutboundService,
        box: SecretBox,
        fleet: FleetService,
        public_url: Callable[[], Awaitable[str]],
    ) -> None:
        self._database = database
        self._policy = policy
        self._scope = ProjectScope(policy)
        self._outbound = outbound
        self._box = box
        self._fleet = fleet
        self._public_url = public_url
        self._sending: set[asyncio.Task[None]] = set()

    # ---------------------------------------------------------- settings

    async def team(self, principal: Principal, slug: str) -> TeamChannel:
        self._policy.require(principal, self.READ_TEAM, slug)
        async with self._database.session() as session:
            team = await RegistryService.find_team(session, slug)
            row = await self._team_row(session, team.id)
            return TeamChannel(team=slug, **await self._channel(session, row))

    async def save_team(
        self, principal: Principal, slug: str, body: TeamChannelSave
    ) -> TeamChannel:
        """Audit: messages.team."""
        self._policy.require(principal, self.WRITE_TEAM, slug)
        async with self._database.session() as session, session.begin():
            team = await RegistryService.find_team(session, slug)
            row = await self._team_row(session, team.id)
            if row is None:
                row = MessageChannelRow(
                    team_id=team.id,
                    way=ChannelWay.OWN.value,
                    updated_at=datetime.now(UTC),
                )
                session.add(row)
            await self._save(session, principal, row, body)
            AuditLog.add(
                session,
                principal.user_id,
                "messages.team",
                f"team:{slug}",
                detail=self._detail(row),
            )
            return TeamChannel(team=slug, **await self._channel(session, row))

    async def project(self, principal: Principal, slug: str) -> ProjectChannel:
        async with self._database.session() as session:
            project = await self._scope.require(
                session, principal, slug, self.READ, write=False
            )
            return await self._project_channel(session, project)

    async def save_project(
        self, principal: Principal, slug: str, body: ProjectChannelSave
    ) -> ProjectChannel:
        """Audit: messages.project."""
        async with self._database.session() as session, session.begin():
            project = await self._scope.require(session, principal, slug, self.WRITE)
            if body.way is ChannelWay.TEAM and project.team_id is None:
                raise InvalidInputError("a personal project has no team")
            row = await self._project_row(session, project.id)
            if row is None:
                row = MessageChannelRow(
                    project_id=project.id, updated_at=datetime.now(UTC)
                )
                session.add(row)
            row.way = body.way.value
            row.also_team = body.also_team and body.way is ChannelWay.OWN
            await self._save(session, principal, row, body)
            AuditLog.add(
                session,
                principal.user_id,
                "messages.project",
                f"project:{slug}",
                detail={**self._detail(row), "way": row.way},
                project_id=project.id,
            )
            return await self._project_channel(session, project)

    async def test_team(self, principal: Principal, slug: str) -> TeamChannel:
        self._policy.require(principal, self.WRITE_TEAM, slug)
        async with self._database.session() as session:
            team = await RegistryService.find_team(session, slug)
            row = await self._team_row(session, team.id)
        await self._test(row, f"Evenbeam: test message for team {team.name}")
        return await self.team(principal, slug)

    async def test_project(self, principal: Principal, slug: str) -> ProjectChannel:
        async with self._database.session() as session:
            project = await self._scope.require(session, principal, slug, self.WRITE)
            row = await self._project_row(session, project.id)
        await self._test(row, f"Evenbeam: test message for project {project.name}")
        return await self.project(principal, slug)

    async def _test(self, row: MessageChannelRow | None, text: str) -> None:
        if row is None or not row.url:
            raise ConflictError("there is no address yet")
        await self._send(row.id, text)

    # ------------------------------------------------------------ events

    async def finished(self, run_id: str, result: RunResult | None) -> None:
        """A gate ended: a live version that fails, or a candidate that a
        lead can put live now."""
        async with self._database.session() as session:
            found = (
                await session.execute(
                    select(GateRunRow, AgentVersionRow, AgentRow, ProjectRow)
                    .join(
                        AgentVersionRow,
                        AgentVersionRow.id == GateRunRow.agent_version_id,
                    )
                    .join(AgentRow, AgentRow.id == AgentVersionRow.agent_id)
                    .join(ProjectRow, ProjectRow.id == AgentRow.project_id)
                    .where(GateRunRow.run_id == run_id)
                )
            ).first()
            if found is None:
                return
            gate, version, agent, project = found
            passes = await session.scalar(
                select(func.count()).where(
                    GateRunRow.agent_version_id == version.id,
                    GateRunRow.verdict == "PASS",
                )
            )
        ref = RegistryService.ref(project.slug, agent.slug, version.number)
        nightly = gate.trigger == GateTrigger.NIGHTLY.value
        if version.stage == Stage.PRODUCTION.value and nightly:
            if gate.verdict not in ("PASS", "STOPPED"):
                await self.tell(
                    project.id,
                    f"{ref} is live and its nightly gate says {gate.verdict}.",
                    f"/gates/{gate.id}",
                )
        # Only the first PASS: a second gate does not ask again.
        elif (
            version.stage == Stage.CANDIDATE.value
            and gate.verdict == "PASS"
            and passes == 1
        ):
            await self.tell(
                project.id,
                f"{ref} passed its gate and waits for a lead to put it live.",
                f"/gates/{gate.id}",
            )

    async def stage_changed(self, ref: str, by: str) -> None:
        """A version that already passed became a candidate."""
        project_slug, _, rest = ref.partition("/")
        agent_slug, _, number = rest.partition("@v")
        async with self._database.session() as session:
            found = (
                await session.execute(
                    select(AgentVersionRow, ProjectRow.id)
                    .join(AgentRow, AgentRow.id == AgentVersionRow.agent_id)
                    .join(ProjectRow, ProjectRow.id == AgentRow.project_id)
                    .where(
                        ProjectRow.slug == project_slug,
                        AgentRow.slug == agent_slug,
                        AgentVersionRow.number == int(number),
                    )
                )
            ).first()
            if found is None or found[0].stage != Stage.CANDIDATE.value:
                return
            version, project_id = found
            gate = await session.scalar(
                select(GateRunRow)
                .where(
                    GateRunRow.agent_version_id == version.id,
                    GateRunRow.verdict.is_not(None),
                )
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                .limit(1)
            )
            if gate is None or gate.verdict != "PASS":
                return
        self.tell_later(
            project_id,
            f"{ref} passed its gate and waits for a lead to put it live ({by}).",
            f"/gates/{gate.id}",
        )

    async def not_checked(self, project_id: int, version: str, reason: str) -> None:
        """The nightly check could not start the gate of a live version."""
        await self.tell(
            project_id, f"{version} is live and was not checked: {reason}", "/inbox"
        )

    # -------------------------------------------------------------- send

    def tell_later(self, project_id: int, text: str, path: str) -> None:
        """Send after the answer to the user: a slow channel must not hold
        their click."""
        task = asyncio.create_task(self.tell(project_id, text, path))
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)

    async def close(self) -> None:
        if self._sending:
            await asyncio.wait(self._sending, timeout=20)

    async def tell(self, project_id: int, text: str, path: str) -> None:
        """One message about the project, to each address that wants it."""
        try:
            async with self._database.session() as session:
                rows = await self._targets(session, project_id)
            link = await self._public_url()
            message = f"{text}\n{link.rstrip('/')}{path}" if link else text
            for row in rows:
                if row.on_action:
                    await self._send(row.id, message)
        # A message is never a reason to fail a gate.
        except Exception:
            logger.exception("message of project %d was not sent", project_id)

    async def morning(self) -> int:
        """The morning message of each address; how many went out."""
        entries: dict[str, list[FleetEntry]] = {}
        for entry in await self._fleet.fleet(Principal.system()):
            entries.setdefault(entry.project, []).append(entry)
        texts: dict[int, list[str]] = {}
        async with self._database.session() as session:
            projects = await session.scalars(
                select(ProjectRow)
                .where(ProjectRow.archived_at.is_(None))
                .order_by(ProjectRow.name)
            )
            for project in projects.all():
                line = self._line(project.name, entries.get(project.slug, []))
                for row in await self._targets(session, project.id):
                    if row.morning:
                        texts.setdefault(row.id, []).append(line)
        sent = 0
        for row_id, lines in texts.items():
            sent += await self._send(row_id, "\n".join(["Good morning.", *lines]))
        return sent

    @staticmethod
    def _line(name: str, entries: list[FleetEntry]) -> str:
        live = [e for e in entries if e.stage is Stage.PRODUCTION]
        failing = [e.agent for e in live if e.failing]
        late = [e.agent for e in live if e.not_checked]
        waiting = [
            e.agent
            for e in entries
            if e.stage is Stage.CANDIDATE and e.gate and e.gate.verdict == "PASS"
        ]
        parts = [f"{len(live)} live"]
        if failing:
            parts.append(f"FAILS: {', '.join(failing)}")
        if late:
            parts.append(f"not checked: {', '.join(late)}")
        if waiting:
            parts.append(f"waits for approval: {', '.join(waiting)}")
        if live and not failing and not late:
            parts.append("all checked")
        return f"{name}: {'; '.join(parts)}"

    async def _send(self, row_id: int, text: str) -> bool:
        async with self._database.session() as session:
            row = await session.get(MessageChannelRow, row_id)
            if row is None or not row.url:
                return False
            locked, host = row.url, row.host
        error = ""
        try:
            await self._outbound.post(
                self._box.open(locked), MessageFormat.body(host, text)
            )
        except StudioError as failed:
            error = str(failed)
            logger.warning("message to %s was not sent: %s", host, error)
        async with self._database.session() as session, session.begin():
            row = await session.get(MessageChannelRow, row_id)
            if row is not None:
                row.last_error = error
                if not error:
                    row.last_sent_at = datetime.now(UTC)
        return not error

    async def _targets(
        self, session: AsyncSession, project_id: int
    ) -> list[MessageChannelRow]:
        """The addresses that hear about the project."""
        project = await session.get_one(ProjectRow, project_id)
        own = await self._project_row(session, project_id)
        way = ChannelWay(own.way) if own else self._usual(project)
        rows = []
        if own is not None and way is ChannelWay.OWN:
            rows.append(own)
        if project.team_id is not None and (
            way is ChannelWay.TEAM
            or (own is not None and way is ChannelWay.OWN and own.also_team)
        ):
            team = await self._team_row(session, project.team_id)
            if team is not None:
                rows.append(team)
        return [row for row in rows if row.url]

    # ----------------------------------------------------------- helpers

    @staticmethod
    def _usual(project: ProjectRow) -> ChannelWay:
        return ChannelWay.INBOX if project.team_id is None else ChannelWay.TEAM

    async def _save(
        self,
        session: AsyncSession,
        principal: Principal,
        row: MessageChannelRow,
        body: ChannelSave,
    ) -> None:
        if body.url is not None:
            url = body.url.strip()
            if url:
                await self._outbound.ask(session, principal, url, "messages")
            row.host = self._outbound.guard.host_key(url) if url else ""
            # The old address got the last message, not this one.
            row.last_sent_at = None
            row.url = self._box.lock(url) if url else None
            row.last_error = ""
        row.on_action = body.on_action
        row.morning = body.morning
        row.updated_by = principal.user_id
        row.updated_at = datetime.now(UTC)
        await session.flush()

    @staticmethod
    def _detail(row: MessageChannelRow) -> dict[str, str | bool]:
        return {
            "host": row.host,
            "on_action": row.on_action,
            "morning": row.morning,
        }

    @staticmethod
    async def _team_row(
        session: AsyncSession, team_id: int
    ) -> MessageChannelRow | None:
        return await session.scalar(
            select(MessageChannelRow).where(MessageChannelRow.team_id == team_id)
        )

    @staticmethod
    async def _project_row(
        session: AsyncSession, project_id: int
    ) -> MessageChannelRow | None:
        return await session.scalar(
            select(MessageChannelRow).where(MessageChannelRow.project_id == project_id)
        )

    async def _project_channel(
        self, session: AsyncSession, project: ProjectRow
    ) -> ProjectChannel:
        row = await self._project_row(session, project.id)
        return ProjectChannel(
            project=project.slug,
            way=ChannelWay(row.way) if row else self._usual(project),
            also_team=row.also_team if row else False,
            **await self._channel(session, row),
        )

    @staticmethod
    async def _channel(
        session: AsyncSession, row: MessageChannelRow | None
    ) -> dict[str, object]:
        if row is None:
            return Channel().model_dump()
        host = await session.get(OutboundHostRow, row.host) if row.host else None
        return Channel(
            host=row.host,
            state=HostState(host.state) if host else None,
            on_action=row.on_action,
            morning=row.morning,
            last_sent_at=row.last_sent_at,
            last_error=row.last_error,
        ).model_dump()
