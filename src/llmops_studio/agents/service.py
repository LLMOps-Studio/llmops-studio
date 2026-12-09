"""The agent registry: teams, members, agents, versions and their stages."""

from datetime import UTC, datetime
from typing import ClassVar

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.audit import AuditLog
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import (
    AgentRow,
    AgentVersionRow,
    AssetRow,
    AssetVersionRow,
    AuditRow,
    GateRunRow,
    MembershipRow,
    PromptRow,
    PromptVersionRow,
    TeamRow,
    UserRow,
)
from llmops_studio.errors import (
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from llmops_studio.projects import ProjectDirectory

from .models import (
    AgentCreate,
    AgentRecord,
    AgentType,
    Decision,
    Stage,
    StageChange,
    TeamCreate,
    TeamRecord,
    VersionCreated,
    VersionRecord,
    VersionSpec,
)


class RegistryService:
    # Allowed stage changes. Any stage except retired may go to retired.
    TRANSITIONS: ClassVar[dict[Stage, frozenset[Stage]]] = {
        Stage.DEV: frozenset({Stage.CANDIDATE, Stage.RETIRED}),
        Stage.CANDIDATE: frozenset({Stage.PRODUCTION, Stage.DEV, Stage.RETIRED}),
        Stage.PRODUCTION: frozenset({Stage.RETIRED}),
        Stage.RETIRED: frozenset(),
    }
    PERMISSION: ClassVar[dict[Stage, str]] = {
        Stage.DEV: "version.stage_candidate",
        Stage.CANDIDATE: "version.stage_candidate",
        Stage.PRODUCTION: "version.promote",
        Stage.RETIRED: "version.retire",
    }

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._policy = policy

    # ------------------------------------------------------------- teams

    async def create_team(self, principal: Principal, body: TeamCreate) -> TeamRecord:
        self._policy.require(principal, "team.create")
        async with self._database.session() as session, session.begin():
            session.add(TeamRow(slug=body.slug, name=body.name, created_at=self._now()))
            try:
                await session.flush()
            except IntegrityError:
                raise ConflictError(f"team '{body.slug}' exists") from None
            AuditLog.add(session, principal.user_id, "team.create", f"team:{body.slug}")
        return TeamRecord(slug=body.slug, name=body.name, members={})

    async def list_teams(self, principal: Principal) -> list[TeamRecord]:
        async with self._database.session() as session:
            teams = await session.scalars(select(TeamRow).order_by(TeamRow.slug))
            visible = [
                team
                for team in teams
                if self._policy.allows(principal, "team.read", team.slug)
            ]
            return [await self._team_record(session, team) for team in visible]

    async def set_member(
        self, principal: Principal, team_slug: str, username: str, role: str
    ) -> TeamRecord:
        self._policy.require(principal, "team.members", team_slug)
        async with self._database.session() as session, session.begin():
            team = await self.find_team(session, team_slug)
            user = await self.find_user(session, username)
            membership = await session.scalar(
                select(MembershipRow).where(
                    MembershipRow.team_id == team.id, MembershipRow.user_id == user.id
                )
            )
            if membership is None:
                session.add(MembershipRow(team_id=team.id, user_id=user.id, role=role))
            else:
                membership.role = role
            AuditLog.add(
                session,
                principal.user_id,
                "team.member_set",
                f"team:{team_slug}",
                detail={"user": username, "role": role},
            )
            await session.flush()
            return await self._team_record(session, team)

    async def remove_member(
        self, principal: Principal, team_slug: str, username: str
    ) -> None:
        self._policy.require(principal, "team.members", team_slug)
        async with self._database.session() as session, session.begin():
            team = await self.find_team(session, team_slug)
            user = await self.find_user(session, username)
            membership = await session.scalar(
                select(MembershipRow).where(
                    MembershipRow.team_id == team.id, MembershipRow.user_id == user.id
                )
            )
            if membership is None:
                raise NotFoundError(f"'{username}' is not in team '{team_slug}'")
            await session.delete(membership)
            AuditLog.add(
                session,
                principal.user_id,
                "team.member_remove",
                f"team:{team_slug}",
                detail={"user": username},
            )

    # ------------------------------------------------------------ agents

    async def create_agent(
        self, principal: Principal, team_slug: str, body: AgentCreate
    ) -> AgentRecord:
        self._policy.require(principal, "agent.create", team_slug)
        async with self._database.session() as session, session.begin():
            team = await self.find_team(session, team_slug)
            owner = await self.find_user(session, body.owner) if body.owner else None
            project = await ProjectDirectory.personal(session)
            agent = AgentRow(
                team_id=team.id,
                project_id=project.id,
                slug=body.slug,
                type=body.type.value,
                description=body.description,
                owner_id=owner.id if owner else principal.user_id,
                on_call=body.on_call,
                created_at=self._now(),
            )
            session.add(agent)
            try:
                await session.flush()
            except IntegrityError:
                raise ConflictError(f"agent '{team_slug}/{body.slug}' exists") from None
            AuditLog.add(
                session,
                principal.user_id,
                "agent.create",
                f"agent:{team_slug}/{body.slug}",
                detail={"type": body.type.value},
            )
            return await self._agent_record(session, team, agent)

    async def list_agents(
        self, principal: Principal, team_slug: str
    ) -> list[AgentRecord]:
        self._policy.require(principal, "agent.read", team_slug)
        async with self._database.session() as session:
            team = await self.find_team(session, team_slug)
            agents = await session.scalars(
                select(AgentRow)
                .where(AgentRow.team_id == team.id)
                .order_by(AgentRow.slug)
            )
            return [await self._agent_record(session, team, agent) for agent in agents]

    async def get_agent(
        self, principal: Principal, team_slug: str, agent_slug: str
    ) -> AgentRecord:
        self._policy.require(principal, "agent.read", team_slug)
        async with self._database.session() as session:
            team = await self.find_team(session, team_slug)
            agent = await self.find_agent(session, team, agent_slug)
            return await self._agent_record(session, team, agent)

    # ---------------------------------------------------------- versions

    async def create_version(
        self, principal: Principal, team_slug: str, agent_slug: str, spec: VersionSpec
    ) -> VersionCreated:
        """A new dev version, or the existing one with the same content hash."""
        self._policy.require(principal, "version.create", team_slug)
        content_hash = spec.content_hash()
        async with self._database.session() as session, session.begin():
            team = await self.find_team(session, team_slug)
            agent = await self.find_agent(session, team, agent_slug)
            await self._check_refs(session, agent, spec)
            existing = await session.scalar(
                select(AgentVersionRow).where(
                    AgentVersionRow.agent_id == agent.id,
                    AgentVersionRow.content_hash == content_hash,
                )
            )
            if existing is not None:
                record = await self._version_record(session, team, agent, existing)
                return VersionCreated(created=False, **record.model_dump())
            number = (
                await session.scalar(
                    select(func.max(AgentVersionRow.number)).where(
                        AgentVersionRow.agent_id == agent.id
                    )
                )
                or 0
            ) + 1
            row = AgentVersionRow(
                agent_id=agent.id,
                number=number,
                content_hash=content_hash,
                spec=spec.model_dump(mode="json"),
                stage=Stage.DEV.value,
                created_by=principal.user_id,
                created_at=self._now(),
            )
            session.add(row)
            await session.flush()
            ref = self.ref(team_slug, agent_slug, number)
            AuditLog.add(
                session,
                principal.user_id,
                "version.create",
                f"version:{ref}",
                detail={"content_hash": content_hash},
            )
            record = await self._version_record(session, team, agent, row)
            return VersionCreated(created=True, **record.model_dump())

    async def list_versions(
        self, principal: Principal, team_slug: str, agent_slug: str
    ) -> list[VersionRecord]:
        self._policy.require(principal, "version.read", team_slug)
        async with self._database.session() as session:
            team = await self.find_team(session, team_slug)
            agent = await self.find_agent(session, team, agent_slug)
            rows = await session.scalars(
                select(AgentVersionRow)
                .where(AgentVersionRow.agent_id == agent.id)
                .order_by(AgentVersionRow.number.desc())
            )
            return [
                await self._version_record(session, team, agent, row) for row in rows
            ]

    async def get_version(
        self, principal: Principal, team_slug: str, agent_slug: str, number: int
    ) -> VersionRecord:
        self._policy.require(principal, "version.read", team_slug)
        async with self._database.session() as session:
            team = await self.find_team(session, team_slug)
            agent = await self.find_agent(session, team, agent_slug)
            row = await self.find_version(session, agent, number)
            return await self._version_record(session, team, agent, row)

    async def change_stage(
        self,
        principal: Principal,
        team_slug: str,
        agent_slug: str,
        number: int,
        change: StageChange,
    ) -> VersionRecord:
        self._policy.require(principal, self.PERMISSION[change.stage], team_slug)
        async with self._database.session() as session, session.begin():
            team = await self.find_team(session, team_slug)
            agent = await self.find_agent(session, team, agent_slug)
            row = await self.find_version(session, agent, number)
            current = Stage(row.stage)
            ref = self.ref(team_slug, agent_slug, number)
            if change.stage not in self.TRANSITIONS[current]:
                raise ConflictError(
                    f"{ref}: {current.value} cannot change to {change.stage.value}"
                )
            override = False
            if change.stage is Stage.PRODUCTION:
                override = await self._check_gate(session, principal, row, ref, change)
                await self._retire_production(session, principal, agent, team_slug)
            row.stage = change.stage.value
            AuditLog.add(
                session,
                principal.user_id,
                "version.gate_override" if override else "version.stage",
                f"version:{ref}",
                reason=change.reason,
                detail={"from": current.value, "to": change.stage.value},
            )
            await session.flush()
            return await self._version_record(session, team, agent, row)

    # ----------------------------------------------------------- helpers

    @staticmethod
    async def _check_refs(
        session: AsyncSession, agent: AgentRow, spec: VersionSpec
    ) -> None:
        """The saved prompt and the corpus of a spec are in the agent's project."""
        if spec.prompt_ref is not None:
            found = await session.scalar(
                select(PromptVersionRow.id)
                .join(PromptRow, PromptRow.id == PromptVersionRow.prompt_id)
                .where(
                    PromptVersionRow.id == spec.prompt_ref,
                    PromptRow.project_id == agent.project_id,
                )
            )
            if found is None:
                raise InvalidInputError(
                    f"prompt_ref {spec.prompt_ref}: no such saved prompt version"
                )
        if spec.corpus_ref is not None:
            found = await session.scalar(
                select(AssetVersionRow.id)
                .join(AssetRow, AssetRow.id == AssetVersionRow.asset_id)
                .where(
                    AssetVersionRow.sha256 == spec.corpus_ref,
                    AssetRow.kind == "corpus",
                    AssetRow.project_id == agent.project_id,
                )
                .limit(1)
            )
            if found is None:
                raise InvalidInputError(
                    f"corpus_ref {spec.corpus_ref[:12]}: no such corpus version"
                )

    @staticmethod
    async def _decision(session: AsyncSession, ref: str) -> Decision | None:
        row = await session.scalar(
            select(AuditRow)
            .where(
                AuditRow.target == f"version:{ref}",
                AuditRow.action.in_(("version.stage", "version.gate_override")),
            )
            .order_by(AuditRow.at.desc(), AuditRow.id.desc())
            .limit(1)
        )
        if row is None:
            return None
        actor = await session.get(UserRow, row.actor_id) if row.actor_id else None
        return Decision(
            stage=Stage(row.detail["to"]),
            by=actor.username if actor else None,
            at=row.at,
            reason=row.reason,
            override=row.action == "version.gate_override",
        )

    @staticmethod
    def ref(team: str, agent: str, number: int) -> str:
        return f"{team}/{agent}@v{number}"

    async def _check_gate(
        self,
        session: AsyncSession,
        principal: Principal,
        row: AgentVersionRow,
        ref: str,
        change: StageChange,
    ) -> bool:
        """Production needs a PASS of the latest gate run of this version.
        Returns True when an admin overrides a missing PASS."""
        verdict = await self.last_gate(session, row.id)
        if verdict == "PASS":
            return False
        if not self._policy.allows(principal, "gate.override", None):
            raise ForbiddenError(
                f"{ref}: the latest gate result is {verdict or 'missing'}; "
                "production needs PASS"
            )
        if not change.reason.strip():
            raise ConflictError(f"{ref}: a gate override needs a reason")
        return True

    async def _retire_production(
        self,
        session: AsyncSession,
        principal: Principal,
        agent: AgentRow,
        team_slug: str,
    ) -> None:
        current = await session.scalars(
            select(AgentVersionRow).where(
                AgentVersionRow.agent_id == agent.id,
                AgentVersionRow.stage == Stage.PRODUCTION.value,
            )
        )
        for previous in current:
            previous.stage = Stage.RETIRED.value
            AuditLog.add(
                session,
                principal.user_id,
                "version.stage",
                f"version:{self.ref(team_slug, agent.slug, previous.number)}",
                reason="replaced by a new production version",
                detail={"from": "production", "to": "retired"},
            )

    @staticmethod
    async def last_gate(session: AsyncSession, version_id: int) -> str | None:
        return await session.scalar(
            select(GateRunRow.verdict)
            .where(
                GateRunRow.agent_version_id == version_id,
                GateRunRow.verdict.is_not(None),
            )
            .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
            .limit(1)
        )

    @staticmethod
    async def find_team(session: AsyncSession, slug: str) -> TeamRow:
        team = await session.scalar(select(TeamRow).where(TeamRow.slug == slug))
        if team is None:
            raise NotFoundError(f"team '{slug}' does not exist")
        return team

    @staticmethod
    async def find_user(session: AsyncSession, username: str) -> UserRow:
        user = await session.scalar(select(UserRow).where(UserRow.username == username))
        if user is None:
            raise NotFoundError(f"user '{username}' does not exist")
        return user

    @staticmethod
    async def find_agent(session: AsyncSession, team: TeamRow, slug: str) -> AgentRow:
        agent = await session.scalar(
            select(AgentRow).where(AgentRow.team_id == team.id, AgentRow.slug == slug)
        )
        if agent is None:
            raise NotFoundError(f"agent '{team.slug}/{slug}' does not exist")
        return agent

    @staticmethod
    async def find_version(
        session: AsyncSession, agent: AgentRow, number: int
    ) -> AgentVersionRow:
        row = await session.scalar(
            select(AgentVersionRow).where(
                AgentVersionRow.agent_id == agent.id, AgentVersionRow.number == number
            )
        )
        if row is None:
            raise NotFoundError(f"agent '{agent.slug}' has no version {number}")
        return row

    @staticmethod
    async def _team_record(session: AsyncSession, team: TeamRow) -> TeamRecord:
        members = await session.execute(
            select(UserRow.username, MembershipRow.role)
            .join(UserRow, UserRow.id == MembershipRow.user_id)
            .where(MembershipRow.team_id == team.id)
            .order_by(UserRow.username)
        )
        return TeamRecord(
            slug=team.slug, name=team.name, members=dict(members.tuples().all())
        )

    @staticmethod
    async def _agent_record(
        session: AsyncSession, team: TeamRow, agent: AgentRow
    ) -> AgentRecord:
        owner = await session.get(UserRow, agent.owner_id) if agent.owner_id else None
        numbers = await session.execute(
            select(AgentVersionRow.number, AgentVersionRow.stage).where(
                AgentVersionRow.agent_id == agent.id
            )
        )
        stages = dict(numbers.tuples().all())
        production = [
            n for n, stage in stages.items() if stage == Stage.PRODUCTION.value
        ]
        return AgentRecord(
            team=team.slug,
            slug=agent.slug,
            type=AgentType(agent.type),
            description=agent.description,
            owner=owner.username if owner else None,
            on_call=agent.on_call,
            production=production[0] if production else None,
            latest=max(stages) if stages else None,
        )

    async def _version_record(
        self,
        session: AsyncSession,
        team: TeamRow,
        agent: AgentRow,
        row: AgentVersionRow,
    ) -> VersionRecord:
        creator = await session.get(UserRow, row.created_by) if row.created_by else None
        ref = self.ref(team.slug, agent.slug, row.number)
        return VersionRecord(
            ref=ref,
            number=row.number,
            content_hash=row.content_hash,
            stage=Stage(row.stage),
            spec=VersionSpec.model_validate(row.spec),
            created_by=creator.username if creator else None,
            created_at=row.created_at,
            last_gate=await self.last_gate(session, row.id),
            decision=await self._decision(session, ref),
        )

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)
