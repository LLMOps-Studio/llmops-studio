"""The agent registry: teams, members, agents, versions and their stages."""

from datetime import UTC, datetime
from typing import ClassVar

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.assets.refs import AssetRefs
from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal, Role
from evenbeam.db import Database
from evenbeam.db.personal import PersonalProject
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    AssetRow,
    AssetVersionRow,
    AuditRow,
    GateRunRow,
    MembershipRow,
    ProjectMemberRow,
    ProjectRow,
    PromptRow,
    PromptVersionRow,
    TeamRow,
    UserRow,
)
from evenbeam.errors import (
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from evenbeam.projects import ProjectScope

from .models import (
    AgentCreate,
    AgentRecord,
    AgentType,
    AgentUpdate,
    Decision,
    Stage,
    StageChange,
    TeamCreate,
    TeamRecord,
    TeamUpdate,
    VersionCreated,
    VersionRecord,
    VersionSpec,
)
from .watcher import StageWatcher


class RegistryService:
    # Allowed stage changes. Any stage except retired may go to retired. A
    # retired version goes back to production only when it was there before
    # (a rollback).
    TRANSITIONS: ClassVar[dict[Stage, frozenset[Stage]]] = {
        Stage.DEV: frozenset({Stage.CANDIDATE, Stage.RETIRED}),
        Stage.CANDIDATE: frozenset({Stage.PRODUCTION, Stage.DEV, Stage.RETIRED}),
        Stage.PRODUCTION: frozenset({Stage.RETIRED}),
        Stage.RETIRED: frozenset({Stage.PRODUCTION}),
    }
    PERMISSION: ClassVar[dict[Stage, str]] = {
        Stage.DEV: "version.stage_candidate",
        Stage.CANDIDATE: "version.stage_candidate",
        Stage.PRODUCTION: "version.promote",
        Stage.RETIRED: "version.retire",
    }

    # Audit actions of a stage change; the latest one is the decision.
    STAGE_ACTIONS: ClassVar[tuple[str, ...]] = (
        "version.stage",
        "version.gate_override",
        "version.rollback",
    )

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._policy = policy
        self.scope = ProjectScope(policy)
        # Told after a stage change is saved.
        self.watcher: StageWatcher | None = None

    # ------------------------------------------------------------- teams

    async def create_team(self, principal: Principal, body: TeamCreate) -> TeamRecord:
        self._policy.require(principal, "team.create")
        async with self._database.session() as session, session.begin():
            team = TeamRow(slug=body.slug, name=body.name, created_at=self._now())
            session.add(team)
            try:
                await session.flush()
            except IntegrityError:
                raise ConflictError(f"team '{body.slug}' exists") from None
            # Each team starts with one project, named like the team.
            session.add(
                ProjectRow(
                    slug=await PersonalProject.free_slug(session, body.slug),
                    name=body.name,
                    description="",
                    team_id=team.id,
                    created_at=self._now(),
                )
            )
            if body.lead is not None:
                user = await self.find_user(session, body.lead)
                session.add(
                    MembershipRow(
                        team_id=team.id, user_id=user.id, role=Role.LEAD.value
                    )
                )
            AuditLog.add(
                session,
                principal.user_id,
                "team.create",
                f"team:{body.slug}",
                detail={"lead": body.lead} if body.lead else {},
            )
            await session.flush()
            return await self._team_record(session, team)

    async def update_team(
        self, principal: Principal, team_slug: str, body: TeamUpdate
    ) -> TeamRecord:
        self._policy.require(principal, "team.update", team_slug)
        async with self._database.session() as session, session.begin():
            team = await self.find_team(session, team_slug)
            change = {
                name: value
                for name, value in body.model_dump(exclude_none=True).items()
                if getattr(team, name) != value
            }
            for name, value in change.items():
                setattr(team, name, value)
            if change:
                AuditLog.add(
                    session,
                    principal.user_id,
                    "team.update",
                    f"team:{team_slug}",
                    detail=change,
                )
            return await self._team_record(session, team)

    async def list_teams(self, principal: Principal) -> list[TeamRecord]:
        async with self._database.session() as session:
            teams = await session.scalars(
                select(TeamRow)
                .where(TeamRow.archived_at.is_(None))
                .order_by(TeamRow.slug)
            )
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
                if role != Role.LEAD.value:
                    await self._keep_a_lead(session, team, membership)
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
            await self._keep_a_lead(session, team, membership)
            await session.delete(membership)
            # Out of the team: out of every project of the team at once.
            await session.execute(
                delete(ProjectMemberRow).where(
                    ProjectMemberRow.user_id == user.id,
                    ProjectMemberRow.project_id.in_(
                        select(ProjectRow.id).where(ProjectRow.team_id == team.id)
                    ),
                )
            )
            AuditLog.add(
                session,
                principal.user_id,
                "team.member_remove",
                f"team:{team_slug}",
                detail={"user": username},
            )

    @staticmethod
    async def _keep_a_lead(
        session: AsyncSession, team: TeamRow, membership: MembershipRow
    ) -> None:
        """A team with a lead keeps one: without a lead nobody can manage the
        members, and when everyone leaves, nobody sees the team's projects."""
        if membership.role != Role.LEAD.value:
            return
        leads = await session.scalar(
            select(func.count()).where(
                MembershipRow.team_id == team.id,
                MembershipRow.role == Role.LEAD.value,
            )
        )
        if leads <= 1:
            raise ConflictError(
                f"team '{team.slug}' needs a lead; make another member lead first"
            )

    # ------------------------------------------------------------ agents
    # ``project``: a project slug; None is the user's personal project.

    async def project_of_team(
        self, principal: Principal, team_slug: str, project: str | None
    ) -> str:
        """The project slug behind the old ``/teams/{team}/agents`` address."""
        async with self._database.session() as session:
            row = await self.scope.for_team(session, principal, team_slug, project)
            return row.slug

    async def create_agent(
        self, principal: Principal, project: str | None, body: AgentCreate
    ) -> AgentRecord:
        async with self._database.session() as session, session.begin():
            row = await self.scope.require(session, principal, project, "agent.create")
            # Read before the flush: a failed flush expires the row.
            project_slug = row.slug
            owner = await self.find_user(session, body.owner) if body.owner else None
            agent = AgentRow(
                project_id=row.id,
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
                raise ConflictError(
                    f"agent '{project_slug}/{body.slug}' exists"
                ) from None
            AuditLog.add(
                session,
                principal.user_id,
                "agent.create",
                f"agent:{row.slug}/{body.slug}",
                detail={"type": body.type.value},
                project_id=row.id,
            )
            return await self._agent_record(session, row, agent)

    async def update_agent(
        self,
        principal: Principal,
        project: str | None,
        agent_slug: str,
        body: AgentUpdate,
    ) -> AgentRecord:
        """The owner, the on-call contact and the description."""
        async with self._database.session() as session, session.begin():
            row = await self.scope.require(session, principal, project, "agent.update")
            agent = await self.find_agent(session, row, agent_slug)
            self.scope.check_open(f"agent '{agent_slug}'", agent.archived_at)
            change = body.model_dump(exclude_none=True, exclude={"owner"})
            for name, value in change.items():
                setattr(agent, name, value)
            if body.owner is not None:
                owner = await self.find_user(session, body.owner)
                if not owner.is_active:
                    raise InvalidInputError(f"the account '{body.owner}' is closed")
                agent.owner_id = owner.id
                change["owner"] = body.owner
            if change:
                AuditLog.add(
                    session,
                    principal.user_id,
                    "agent.update",
                    f"agent:{row.slug}/{agent_slug}",
                    detail=change,
                    project_id=row.id,
                )
            return await self._agent_record(session, row, agent)

    async def list_agents(
        self, principal: Principal, project: str | None
    ) -> list[AgentRecord]:
        """The agents of one project; ``*`` or None: of every project the
        user may read."""
        async with self._database.session() as session:
            ids = await self.scope.ids(session, principal, project)
            rows = await session.execute(
                select(ProjectRow, AgentRow)
                .join(AgentRow, AgentRow.project_id == ProjectRow.id)
                .where(ProjectRow.id.in_(ids), AgentRow.archived_at.is_(None))
                .order_by(ProjectRow.slug, AgentRow.slug)
            )
            records = []
            for row, agent in rows.tuples():
                team = await ProjectScope.team_of(session, row)
                if self.scope.allows(principal, row, team, "agent.read"):
                    records.append(await self._agent_record(session, row, agent))
            return records

    async def get_agent(
        self, principal: Principal, project: str | None, agent_slug: str
    ) -> AgentRecord:
        async with self._database.session() as session:
            row, agent = await self.agent_in(
                session, principal, project, agent_slug, "agent.read"
            )
            return await self._agent_record(session, row, agent)

    async def agent_in(
        self,
        session: AsyncSession,
        principal: Principal,
        project: str | None,
        agent_slug: str,
        permission: str,
        write: bool = False,
    ) -> tuple[ProjectRow, AgentRow]:
        """The project and the agent, when the principal has ``permission``."""
        row = await self.scope.require(session, principal, project, permission, write)
        agent = await self.find_agent(session, row, agent_slug)
        if write:
            self.scope.check_open(f"agent '{agent_slug}'", agent.archived_at)
        return row, agent

    # ---------------------------------------------------------- versions

    async def create_version(
        self,
        principal: Principal,
        project: str | None,
        agent_slug: str,
        spec: VersionSpec,
    ) -> VersionCreated:
        """A new dev version, or the existing one with the same content hash."""
        content_hash = spec.content_hash()
        async with self._database.session() as session, session.begin():
            row, agent = await self.agent_in(
                session, principal, project, agent_slug, "version.create", write=True
            )
            await self._check_refs(session, agent, spec)
            existing = await session.scalar(
                select(AgentVersionRow).where(
                    AgentVersionRow.agent_id == agent.id,
                    AgentVersionRow.content_hash == content_hash,
                )
            )
            if existing is not None:
                record = await self._version_record(session, row, agent, existing)
                return VersionCreated(created=False, **record.model_dump())
            number = (
                await session.scalar(
                    select(func.max(AgentVersionRow.number)).where(
                        AgentVersionRow.agent_id == agent.id
                    )
                )
                or 0
            ) + 1
            version = AgentVersionRow(
                agent_id=agent.id,
                number=number,
                content_hash=content_hash,
                spec=spec.model_dump(mode="json"),
                stage=Stage.DEV.value,
                created_by=principal.user_id,
                created_at=self._now(),
            )
            session.add(version)
            await session.flush()
            ref = self.ref(row.slug, agent_slug, number)
            AuditLog.add(
                session,
                principal.user_id,
                "version.create",
                f"version:{ref}",
                detail={"content_hash": content_hash},
                project_id=row.id,
            )
            record = await self._version_record(session, row, agent, version)
            return VersionCreated(created=True, **record.model_dump())

    async def list_versions(
        self, principal: Principal, project: str | None, agent_slug: str
    ) -> list[VersionRecord]:
        async with self._database.session() as session:
            row, agent = await self.agent_in(
                session, principal, project, agent_slug, "version.read"
            )
            versions = await session.scalars(
                select(AgentVersionRow)
                .where(AgentVersionRow.agent_id == agent.id)
                .order_by(AgentVersionRow.number.desc())
            )
            return [
                await self._version_record(session, row, agent, version)
                for version in versions
            ]

    async def get_version(
        self, principal: Principal, project: str | None, agent_slug: str, number: int
    ) -> VersionRecord:
        async with self._database.session() as session:
            row, agent = await self.agent_in(
                session, principal, project, agent_slug, "version.read"
            )
            version = await self.find_version(session, agent, number)
            return await self._version_record(session, row, agent, version)

    async def change_stage(
        self,
        principal: Principal,
        project: str | None,
        agent_slug: str,
        number: int,
        change: StageChange,
    ) -> VersionRecord:
        record = await self._change_stage(
            principal, project, agent_slug, number, change
        )
        if self.watcher is not None:
            await self.watcher.stage_changed(record.ref, principal.username)
        return record

    async def _change_stage(
        self,
        principal: Principal,
        project: str | None,
        agent_slug: str,
        number: int,
        change: StageChange,
    ) -> VersionRecord:
        async with self._database.session() as session, session.begin():
            row, agent = await self.agent_in(
                session,
                principal,
                project,
                agent_slug,
                self.PERMISSION[change.stage],
                write=True,
            )
            version = await self.find_version(session, agent, number)
            current = Stage(version.stage)
            ref = self.ref(row.slug, agent_slug, number)
            if change.stage not in self.TRANSITIONS[current]:
                raise ConflictError(
                    f"{ref}: {current.value} cannot change to {change.stage.value}"
                )
            action = "version.stage"
            if change.stage is Stage.PRODUCTION:
                rollback = current is Stage.RETIRED
                if rollback:
                    action = "version.rollback"
                    await self._check_rollback(session, ref, change)
                needs_gate = not rollback or await self._rollback_needs_gate(
                    session, row
                )
                if needs_gate and await self._check_gate(
                    session, principal, version, ref, change
                ):
                    action = "version.gate_override"
                await self._retire_production(
                    session,
                    principal,
                    agent,
                    row.slug,
                    (
                        f"rolled back to v{number}"
                        if rollback
                        else "replaced by a new production version"
                    ),
                )
            version.stage = change.stage.value
            AuditLog.add(
                session,
                principal.user_id,
                action,
                f"version:{ref}",
                reason=change.reason,
                detail={"from": current.value, "to": change.stage.value},
                project_id=row.id,
            )
            await session.flush()
            return await self._version_record(session, row, agent, version)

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
        if spec.corpus_ref is not None and AssetRefs.is_sha256(spec.corpus_ref):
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
        elif spec.corpus_ref is not None:
            current = await AssetRefs.current(
                session, agent.project_id, "corpus", spec.corpus_ref
            )
            if current is None:
                raise InvalidInputError(
                    f"corpus_ref {spec.corpus_ref}: the project has no such corpus"
                )

    @staticmethod
    async def _decision(session: AsyncSession, ref: str) -> Decision | None:
        row = await session.scalar(
            select(AuditRow)
            .where(
                AuditRow.target == f"version:{ref}",
                AuditRow.action.in_(RegistryService.STAGE_ACTIONS),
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
    def ref(project: str, agent: str, number: int) -> str:
        return f"{project}/{agent}@v{number}"

    @classmethod
    async def _was_production(cls, session: AsyncSession, ref: str) -> bool:
        details = await session.scalars(
            select(AuditRow.detail).where(
                AuditRow.target == f"version:{ref}",
                AuditRow.action.in_(cls.STAGE_ACTIONS),
            )
        )
        return any(detail.get("to") == Stage.PRODUCTION.value for detail in details)

    async def _check_rollback(
        self, session: AsyncSession, ref: str, change: StageChange
    ) -> None:
        if not await self._was_production(session, ref):
            raise ConflictError(
                f"{ref}: was never in production; a rollback needs a version that was"
            )
        if not change.reason.strip():
            raise ConflictError(f"{ref}: a rollback needs a reason")

    @staticmethod
    async def _rollback_needs_gate(session: AsyncSession, project: ProjectRow) -> bool:
        """The choice of the team lead; a personal project needs no gate."""
        if project.team_id is None:
            return False
        team = await session.get(TeamRow, project.team_id)
        return team is not None and team.rollback_needs_gate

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
        project_slug: str,
        reason: str,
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
                f"version:{self.ref(project_slug, agent.slug, previous.number)}",
                reason=reason,
                detail={"from": "production", "to": "retired"},
                project_id=agent.project_id,
            )

    @staticmethod
    async def last_gate(session: AsyncSession, version_id: int) -> str | None:
        return await session.scalar(
            select(GateRunRow.verdict)
            .where(
                GateRunRow.agent_version_id == version_id,
                GateRunRow.verdict.is_not(None),
                # A stopped gate says nothing about the version.
                GateRunRow.verdict != "STOPPED",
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
    async def find_agent(
        session: AsyncSession, project: ProjectRow, slug: str
    ) -> AgentRow:
        agent = await session.scalar(
            select(AgentRow).where(
                AgentRow.project_id == project.id, AgentRow.slug == slug
            )
        )
        if agent is None:
            raise NotFoundError(f"agent '{project.slug}/{slug}' does not exist")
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
            slug=team.slug,
            name=team.name,
            rollback_needs_gate=team.rollback_needs_gate,
            members=dict(members.tuples().all()),
        )

    @staticmethod
    async def _agent_record(
        session: AsyncSession, project: ProjectRow, agent: AgentRow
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
            project=project.slug,
            team=await ProjectScope.team_of(session, project),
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
        project: ProjectRow,
        agent: AgentRow,
        row: AgentVersionRow,
    ) -> VersionRecord:
        creator = await session.get(UserRow, row.created_by) if row.created_by else None
        ref = self.ref(project.slug, agent.slug, row.number)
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
            can_roll_back=(
                row.stage == Stage.RETIRED.value
                and await self._was_production(session, ref)
            ),
        )

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)
