"""The fleet: production and candidate versions with their latest gate."""

from typing import ClassVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.agents import AgentType, RegistryService, Stage
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import AgentRow, AgentVersionRow, ProjectRow
from llmops_studio.gates import GateService
from llmops_studio.projects import ProjectScope

from .models import FleetEntry, FleetFilter, FleetPage


class FleetService:
    """Per visible agent: its production version and its candidates. An
    agent with neither shows its latest version, so new agents appear."""

    SHOWN: ClassVar[frozenset[Stage]] = frozenset({Stage.PRODUCTION, Stage.CANDIDATE})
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
                .where(ProjectRow.id.in_(ids))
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
        return [await self._entry(session, project, team, agent, v) for v in shown]

    async def _entry(
        self,
        session: AsyncSession,
        project: ProjectRow,
        team: str | None,
        agent: AgentRow,
        version: AgentVersionRow,
    ) -> FleetEntry:
        return FleetEntry(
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
