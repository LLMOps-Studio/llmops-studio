"""Put an agent, a dataset, a prompt, a workflow or a team away, and back.

An archived thing leaves the lists and takes no change. Its page, its
versions and its gate results stay, so an old proof can still be read.
"""

from datetime import UTC, datetime
from typing import ClassVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.agents import RegistryService, Stage
from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    AssetRow,
    AssetVersionRow,
    CheckServiceRow,
    OwnSuiteRow,
    ProjectRow,
    PromptRow,
    TeamRow,
    TraceImportRow,
    WorkflowRow,
)
from evenbeam.errors import ConflictError, NotFoundError
from evenbeam.gates.own import OwnSuiteService
from evenbeam.projects import ProjectScope

from .models import ArchiveChange, ArchivedThing, ArchiveKind, DescriptionChange

Row = (
    AgentRow
    | AssetRow
    | PromptRow
    | WorkflowRow
    | OwnSuiteRow
    | CheckServiceRow
    | TraceImportRow
)


class ArchiveService:
    ROWS: ClassVar[dict[ArchiveKind, type[Row]]] = {
        ArchiveKind.AGENT: AgentRow,
        ArchiveKind.ASSET: AssetRow,
        ArchiveKind.PROMPT: PromptRow,
        ArchiveKind.WORKFLOW: WorkflowRow,
        ArchiveKind.SUITE: OwnSuiteRow,
        ArchiveKind.CHECK_SERVICE: CheckServiceRow,
        ArchiveKind.IMPORT: TraceImportRow,
    }
    WRITE: ClassVar[dict[ArchiveKind, str]] = {
        ArchiveKind.AGENT: "agent.update",
        ArchiveKind.ASSET: "asset.write",
        ArchiveKind.PROMPT: "asset.write",
        ArchiveKind.WORKFLOW: "run.create",
        ArchiveKind.SUITE: "agent.update",
        ArchiveKind.CHECK_SERVICE: "agent.update",
        ArchiveKind.IMPORT: "asset.write",
    }
    TEAM = "team.create"

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._policy = policy
        self._scope = ProjectScope(policy)

    async def all(
        self, principal: Principal, project: str | None = None
    ) -> list[ArchivedThing]:
        """What is archived in ``project`` (None or ``*``: in every project
        that the user reads), newest first. An admin also sees teams."""
        found: list[ArchivedThing] = []
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            for kind, table in self.ROWS.items():
                rows = await session.execute(
                    select(table, ProjectRow.slug)
                    .join(ProjectRow, ProjectRow.id == table.project_id)
                    .where(table.project_id.in_(ids), table.archived_at.is_not(None))
                )
                found += [self._thing(kind, row, slug) for row, slug in rows.tuples()]
            if self._policy.allows(principal, self.TEAM, None):
                teams = await session.scalars(
                    select(TeamRow).where(TeamRow.archived_at.is_not(None))
                )
                found += [self._team(team) for team in teams]
        return sorted(found, key=lambda thing: thing.archived_at, reverse=True)

    async def change(self, principal: Principal, body: ArchiveChange) -> ArchivedThing:
        """Audit: <kind>.archive or <kind>.restore."""
        async with self._database.session() as session, session.begin():
            if body.kind is ArchiveKind.TEAM:
                return await self._change_team(session, principal, body)
            row, project = await self._allowed(session, principal, body)
            if body.archived:
                await self._check_unused(session, row)
            self._mark(session, principal, row, body, project)
            return self._thing(body.kind, row, project.slug)

    async def open(
        self, session: AsyncSession, principal: Principal, body: DescriptionChange
    ) -> tuple[AssetRow | PromptRow | WorkflowRow, ProjectRow]:
        """A dataset, a prompt or a workflow that the user may change."""
        kind = ArchiveKind(body.kind.value)
        change = ArchiveChange(kind=kind, key=body.key, archived=False)
        row, project = await self._allowed(session, principal, change)
        self._scope.check_open(f"'{row.name}'", row.archived_at)
        return row, project

    # ------------------------------------------------------------ parts

    async def _allowed(
        self, session: AsyncSession, principal: Principal, body: ArchiveChange
    ) -> tuple[Row, ProjectRow]:
        row = await self._find(session, principal, body)
        project = await session.get(ProjectRow, row.project_id)
        await self._scope.check(
            session, principal, project, self.WRITE[body.kind], write=True
        )
        return row, project

    async def _change_team(
        self, session: AsyncSession, principal: Principal, body: ArchiveChange
    ) -> ArchivedThing:
        self._policy.require(principal, self.TEAM)
        team = await RegistryService.find_team(session, body.key)
        if body.archived:
            projects = await session.scalars(
                select(ProjectRow.slug)
                .where(ProjectRow.team_id == team.id, ProjectRow.archived_at.is_(None))
                .order_by(ProjectRow.slug)
            )
            if open_projects := ", ".join(projects):
                raise ConflictError(f"archive its projects first: {open_projects}")
        self._mark(session, principal, team, body, None)
        return self._team(team)

    async def _find(
        self, session: AsyncSession, principal: Principal, body: ArchiveChange
    ) -> Row:
        if body.kind is ArchiveKind.AGENT:
            project = await self._scope.find(session, principal, body.project)
            return await RegistryService.find_agent(session, project, body.key)
        missing = NotFoundError(f"{body.kind.value} {body.key} does not exist")
        if not (body.key.isascii() and body.key.isdecimal()):
            raise missing
        row = await session.get(self.ROWS[body.kind], int(body.key))
        if row is None:
            raise missing
        project = await session.get(ProjectRow, row.project_id)
        team = await self._scope.team_of(session, project)
        if not self._scope.sees(principal, project, team):
            raise missing
        return row

    @staticmethod
    async def _check_unused(session: AsyncSession, row: Row) -> None:
        if isinstance(row, AgentRow):
            live = await session.scalar(
                select(AgentVersionRow.number).where(
                    AgentVersionRow.agent_id == row.id,
                    AgentVersionRow.stage == Stage.PRODUCTION.value,
                )
            )
            if live is not None:
                raise ConflictError(f"v{live} is live; retire it first")
        if isinstance(row, OwnSuiteRow):
            used = await OwnSuiteService.used_by(session, row)
            if used:
                raise ConflictError(f"{', '.join(used)} uses the gate '{row.name}'")
        if isinstance(row, AssetRow):
            versions = set(
                await session.scalars(
                    select(AssetVersionRow.id).where(AssetVersionRow.asset_id == row.id)
                )
            )
            agents = await session.scalars(
                select(AgentRow)
                .where(
                    AgentRow.project_id == row.project_id,
                    AgentRow.archived_at.is_(None),
                )
                .order_by(AgentRow.slug)
            )
            users = [
                agent.slug
                for agent in agents
                if (agent.gate_settings or {}).get("dataset_version_id") in versions
            ]
            if users:
                raise ConflictError(f"the gates of {', '.join(users)} use it")

    @staticmethod
    def _mark(
        session: AsyncSession,
        principal: Principal,
        row: Row | TeamRow,
        body: ArchiveChange,
        project: ProjectRow | None,
    ) -> None:
        if (row.archived_at is not None) == body.archived:
            return
        row.archived_at = datetime.now(UTC) if body.archived else None
        name = ArchiveService._name(row)
        AuditLog.add(
            session,
            principal.user_id,
            f"{body.kind.value}.{'archive' if body.archived else 'restore'}",
            f"{body.kind.value}:{f'{project.slug}/' if project else ''}{name}",
            project_id=project.id if project else None,
        )

    @staticmethod
    def _thing(kind: ArchiveKind, row: Row, project: str) -> ArchivedThing:
        return ArchivedThing(
            kind=kind,
            key=row.slug if isinstance(row, AgentRow) else str(row.id),
            name=ArchiveService._name(row),
            project=project,
            archived_at=row.archived_at,
        )

    @staticmethod
    def _name(row: Row | TeamRow) -> str:
        if isinstance(row, AgentRow | TeamRow):
            return row.slug
        return row.filename if isinstance(row, TraceImportRow) else row.name

    @staticmethod
    def _team(team: TeamRow) -> ArchivedThing:
        return ArchivedThing(
            kind=ArchiveKind.TEAM,
            key=team.slug,
            name=team.name,
            project=None,
            archived_at=team.archived_at,
        )
