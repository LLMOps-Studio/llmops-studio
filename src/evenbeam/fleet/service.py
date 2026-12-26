"""The fleet: production and candidate versions with their latest gate."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import ClassVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.agents import AgentType, RegistryService, Stage
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    GateRunRow,
    ProjectRow,
    RevalidationNightRow,
    RevalidationRow,
)
from evenbeam.gates import GateService
from evenbeam.projects import ProjectScope

from .models import FailedVersion, FleetEntry, FleetFilter, FleetPage


class FleetService:
    """Per visible agent: its production version and its candidates. An
    agent with neither shows its latest version, so new agents appear."""

    SHOWN: ClassVar[frozenset[Stage]] = frozenset({Stage.PRODUCTION, Stage.CANDIDATE})
    # A gate that ended like this says nothing about the version.
    NO_RESULT: ClassVar[tuple[str, ...]] = ("ERROR", "STOPPED")
    ORDER: ClassVar[dict[Stage, int]] = {
        Stage.PRODUCTION: 0,
        Stage.CANDIDATE: 1,
        Stage.DEV: 2,
        Stage.RETIRED: 3,
    }

    def __init__(
        self, database: Database, policy: AccessPolicy, gates: GateService
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._gates = gates
        # How long a proof of a live version is good.
        self.proof_for: Callable[[], Awaitable[timedelta]] = self._usual_proof

    async def fleet(
        self, principal: Principal, project: str | None = None
    ) -> list[FleetEntry]:
        """The agents of ``project``; None or ``*``: of every project that
        the user sees."""
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            rows = await session.execute(
                select(ProjectRow, AgentRow)
                .join(AgentRow, AgentRow.project_id == ProjectRow.id)
                .where(ProjectRow.id.in_(ids), AgentRow.archived_at.is_(None))
                .order_by(ProjectRow.slug, AgentRow.slug)
            )
            entries: list[FleetEntry] = []
            for row, agent in rows.tuples():
                team = await ProjectScope.team_of(session, row)
                if self._scope.allows(principal, row, team, "agent.read"):
                    entries.extend(await self._agent_entries(session, row, team, agent))
            return entries

    async def page(
        self,
        principal: Principal,
        project: str | None,
        query: FleetFilter,
        offset: int = 0,
        limit: int = 50,
    ) -> FleetPage:
        """The entries that match ``query``, from ``offset``; ``total``
        counts all of them."""
        entries = [e for e in await self.fleet(principal, project) if query.keeps(e)]
        return FleetPage(entries=entries[offset : offset + limit], total=len(entries))

    async def _agent_entries(
        self,
        session: AsyncSession,
        project: ProjectRow,
        team: str | None,
        agent: AgentRow,
    ) -> list[FleetEntry]:
        versions = list(
            await session.scalars(
                select(AgentVersionRow)
                .where(AgentVersionRow.agent_id == agent.id)
                .order_by(AgentVersionRow.number.desc())
            )
        )
        shown = [v for v in versions if Stage(v.stage) in self.SHOWN] or versions[:1]
        shown.sort(key=lambda v: (self.ORDER[Stage(v.stage)], -v.number))
        entries = [await self._entry(session, project, team, agent, v) for v in shown]
        if entries:
            entries[0].failed_newest = await self._failed(
                session, project, agent, versions[0]
            )
        return entries

    async def _failed(
        self,
        session: AsyncSession,
        project: ProjectRow,
        agent: AgentRow,
        newest: AgentVersionRow,
    ) -> FailedVersion | None:
        if Stage(newest.stage) is not Stage.DEV:
            return None
        gate = await self._gates.latest(session, newest.id)
        if gate is None or gate.verdict != "FAIL":
            return None
        return FailedVersion(
            ref=RegistryService.ref(project.slug, agent.slug, newest.number),
            number=newest.number,
            model=str(newest.spec.get("model", "")),
            gate=gate,
        )

    async def _entry(
        self,
        session: AsyncSession,
        project: ProjectRow,
        team: str | None,
        agent: AgentRow,
        version: AgentVersionRow,
    ) -> FleetEntry:
        entry = FleetEntry(
            ref=RegistryService.ref(project.slug, agent.slug, version.number),
            project=project.slug,
            team=team,
            agent=agent.slug,
            agent_type=AgentType(agent.type),
            number=version.number,
            stage=Stage(version.stage),
            model=str(version.spec.get("model", "")),
            gate=await self._gates.latest(session, version.id),
        )
        if entry.stage is Stage.PRODUCTION:
            await self._proof(session, version.id, entry)
        return entry

    async def _proof(
        self, session: AsyncSession, version_id: int, entry: FleetEntry
    ) -> None:
        """How fresh the result of a live version is."""
        gates = list(
            await session.scalars(
                select(GateRunRow)
                .where(
                    GateRunRow.agent_version_id == version_id,
                    GateRunRow.verdict.is_not(None),
                )
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                .limit(50)
            )
        )
        result = next((g for g in gates if g.verdict not in self.NO_RESULT), None)
        passed = next((g for g in gates if g.verdict == "PASS"), None)
        entry.last_passed_at = passed.created_at if passed else None
        entry.failing = result is not None and result.verdict != "PASS"
        if result is not None:
            same = await session.scalar(
                select(func.max(RevalidationNightRow.started_at))
                .join(
                    RevalidationRow, RevalidationRow.night_id == RevalidationNightRow.id
                )
                .where(
                    RevalidationRow.agent_version_id == version_id,
                    RevalidationRow.outcome == "skipped",
                )
            )
            entry.checked_at = max(result.created_at, same or result.created_at)
        broken = bool(gates) and gates[0].verdict == "ERROR"
        late = (
            entry.checked_at is None
            or datetime.now(UTC) - entry.checked_at > await self.proof_for()
        )
        entry.not_checked = not entry.failing and (late or broken)

    @staticmethod
    async def _usual_proof() -> timedelta:
        return timedelta(hours=26)
