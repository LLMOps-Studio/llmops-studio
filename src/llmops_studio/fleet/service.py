"""The fleet: production and candidate versions with their latest gate."""

from typing import ClassVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.agents import AgentType, RegistryService, Stage
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import AgentRow, AgentVersionRow, TeamRow
from llmops_studio.gates import GateService

from .models import FleetEntry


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
        self._policy = policy
        self._gates = gates

    async def fleet(self, principal: Principal) -> list[FleetEntry]:
        async with self._database.session() as session:
            rows = await session.execute(
                select(TeamRow, AgentRow)
                .join(AgentRow, AgentRow.team_id == TeamRow.id)
                .order_by(TeamRow.slug, AgentRow.slug)
            )
            entries: list[FleetEntry] = []
            for team, agent in rows:
                if self._policy.allows(principal, "agent.read", team.slug):
                    entries.extend(await self._agent_entries(session, team, agent))
            return entries

    async def _agent_entries(
        self, session: AsyncSession, team: TeamRow, agent: AgentRow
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
        return [await self._entry(session, team, agent, v) for v in shown]

    async def _entry(
        self,
        session: AsyncSession,
        team: TeamRow,
        agent: AgentRow,
        version: AgentVersionRow,
    ) -> FleetEntry:
        return FleetEntry(
            ref=RegistryService.ref(team.slug, agent.slug, version.number),
            team=team.slug,
            agent=agent.slug,
            agent_type=AgentType(agent.type),
            number=version.number,
            stage=Stage(version.stage),
            model=str(version.spec.get("model", "")),
            gate=await self._gates.latest(session, version.id),
        )
