"""Gates that a project makes itself: draft, proposed, published.

An engineer copies a gate, changes it and proposes it. A lead publishes it,
like a pull request; a lead may publish an own draft too. A published
version does not change: the next publish makes the next version.
"""

import builtins
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    CheckServiceRow,
    GateRunRow,
    NoteRow,
    OwnSuiteRow,
    OwnSuiteVersionRow,
    ProjectRow,
    UserRow,
)
from evenbeam.errors import ConflictError, InvalidInputError, NotFoundError
from evenbeam.projects import ProjectScope

from .library import SuiteLibrary
from .models import (
    GateSummary,
    OwnSuite,
    OwnSuiteSave,
    OwnSuiteState,
    OwnSuiteVersion,
    Suite,
    SuiteTrialRow,
)
from .trial import SuiteTrial


class OwnSuiteService:
    READ = "agent.read"
    WRITE = "version.create"
    PUBLISH = "agent.update"
    NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
    TRIAL_VERSIONS = 5

    def __init__(
        self, database: Database, policy: AccessPolicy, library: SuiteLibrary
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._library = library
        # Sends a message about the project; None: no messages.
        self.tell: Callable[[int, str, str], None] | None = None

    # -------------------------------------------------------------- read

    async def list(self, principal: Principal, project: str | None) -> list[OwnSuite]:
        """The own gates of one project, or of every project that the user
        reads (``*`` or None)."""
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            rows = await session.execute(
                select(OwnSuiteRow, ProjectRow.slug)
                .join(ProjectRow, ProjectRow.id == OwnSuiteRow.project_id)
                .where(
                    OwnSuiteRow.project_id.in_(ids), OwnSuiteRow.archived_at.is_(None)
                )
                .order_by(ProjectRow.slug, OwnSuiteRow.name)
            )
            return [await self._record(session, row, slug) for row, slug in rows.all()]

    async def get(self, principal: Principal, project: str, name: str) -> OwnSuite:
        async with self._database.session() as session:
            owner, row = await self._open(session, principal, project, name, self.READ)
            return await self._record(session, row, owner.slug)

    async def trial(
        self, principal: Principal, project: str, name: str
    ) -> builtins.list[SuiteTrialRow]:
        """The last versions that ran the gate or the one it started from:
        their verdict, and the verdict with the limits of the draft."""
        async with self._database.session() as session:
            owner, row = await self._open(session, principal, project, name, self.READ)
            trial = SuiteTrial(Suite.model_validate(row.draft))
            base = row.base.split("@")[0]
            gates = await session.execute(
                select(GateRunRow, AgentRow.slug, AgentVersionRow.number)
                .join(
                    AgentVersionRow, AgentVersionRow.id == GateRunRow.agent_version_id
                )
                .join(AgentRow, AgentRow.id == AgentVersionRow.agent_id)
                .where(
                    AgentRow.project_id == owner.id,
                    GateRunRow.suite.startswith(f"{base}@")
                    | GateRunRow.suite.startswith(f"{name}@"),
                    GateRunRow.summary.is_not(None),
                )
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                .limit(200)
            )
            found: dict[int, SuiteTrialRow] = {}
            for gate, agent, number in gates.tuples():
                if gate.agent_version_id in found or not gate.summary:
                    continue
                after, why = trial.verdict(GateSummary.model_validate(gate.summary))
                found[gate.agent_version_id] = SuiteTrialRow(
                    version=f"{agent}@v{number}",
                    gate_id=gate.id,
                    before=gate.verdict or "",
                    after=after,
                    why=why,
                )
                if len(found) == self.TRIAL_VERSIONS:
                    break
            return builtins.list(found.values())

    # ------------------------------------------------------------- write

    async def save(
        self, principal: Principal, project: str, name: str, body: OwnSuiteSave
    ) -> OwnSuite:
        """Make a draft, or change it. A change of a proposed gate takes the
        proposal back: a lead publishes what they read."""
        if not self.NAME.match(name):
            raise InvalidInputError(
                "a gate name has small letters, numbers and '-', for example"
                " triage-strict"
            )
        if name in self._library.files.names():
            raise ConflictError(f"'{name}' is a built-in gate; choose another name")
        async with self._database.session() as session, session.begin():
            owner = await self._scope.require(session, principal, project, self.WRITE)
            await self._check_service(session, owner.id, body.suite)
            row = await self._find(session, owner.id, name)
            if row is None:
                await self._library.load(session, owner.id, body.base.split("@")[0])
                row = OwnSuiteRow(
                    project_id=owner.id,
                    name=name,
                    base=body.base,
                    created_by=principal.user_id,
                )
                session.add(row)
            self._scope.check_open(f"the gate '{name}'", row.archived_at)
            row.draft = self._content(body.suite, name, "draft")
            row.state = OwnSuiteState.DRAFT.value
            return await self._changed(session, principal, owner, row, "save")

    async def propose(self, principal: Principal, project: str, name: str) -> OwnSuite:
        """Ask a lead to publish the draft."""
        async with self._database.session() as session, session.begin():
            owner, row = await self._open(session, principal, project, name, self.WRITE)
            self._require(row, OwnSuiteState.DRAFT)
            row.state = OwnSuiteState.PROPOSED.value
            record = await self._changed(session, principal, owner, row, "propose")
            project_id = owner.id
        if self.tell is not None:
            self.tell(
                project_id,
                f"{principal.username} proposes the gate {name} in {record.project};"
                " a lead can publish it.",
                f"/suites/{name}",
            )
        return record

    async def give_back(
        self, principal: Principal, project: str, name: str, reason: str
    ) -> OwnSuite:
        """Do not publish it yet; the reason becomes a comment."""
        async with self._database.session() as session, session.begin():
            owner, row = await self._open(
                session, principal, project, name, self.PUBLISH
            )
            self._require(row, OwnSuiteState.PROPOSED)
            row.state = OwnSuiteState.DRAFT.value
            session.add(
                NoteRow(
                    project_id=owner.id,
                    target_kind="suite",
                    target=name,
                    author_id=principal.user_id,
                    body=reason,
                    created_at=datetime.now(UTC),
                )
            )
            return await self._changed(
                session, principal, owner, row, "give_back", reason
            )

    async def publish(self, principal: Principal, project: str, name: str) -> OwnSuite:
        """Make the next version from the draft. The next gate of each agent
        that uses the name reads it."""
        async with self._database.session() as session, session.begin():
            owner, row = await self._open(
                session, principal, project, name, self.PUBLISH
            )
            self._require(row, OwnSuiteState.DRAFT, OwnSuiteState.PROPOSED)
            suite = Suite.model_validate(row.draft)
            await self._check_service(session, owner.id, suite)
            number = 1 + (
                await session.scalar(
                    select(func.max(OwnSuiteVersionRow.number)).where(
                        OwnSuiteVersionRow.suite_id == row.id
                    )
                )
                or 0
            )
            session.add(
                OwnSuiteVersionRow(
                    suite_id=row.id,
                    number=number,
                    content=self._content(suite, name, str(number)),
                    published_by=principal.user_id,
                    published_at=datetime.now(UTC),
                )
            )
            row.state = OwnSuiteState.PUBLISHED.value
            return await self._changed(session, principal, owner, row, "publish")

    async def remove(self, principal: Principal, project: str, name: str) -> None:
        """Archive a gate that no agent uses. Its versions stay."""
        async with self._database.session() as session, session.begin():
            owner, row = await self._open(
                session, principal, project, name, self.PUBLISH
            )
            used = await self.used_by(session, row)
            if used:
                raise ConflictError(f"{', '.join(used)} uses the gate '{name}'")
            row.archived_at = datetime.now(UTC)
            self._audit(session, principal, owner, name, "remove")

    # ----------------------------------------------------------- helpers

    @staticmethod
    def _content(suite: Suite, name: str, version: str) -> dict[str, Any]:
        named = suite.model_copy(update={"name": name, "version": version})
        return named.model_dump(mode="json")

    @staticmethod
    async def _check_service(
        session: AsyncSession, project_id: int, suite: Suite
    ) -> None:
        if suite.service is None:
            return
        found = await session.scalar(
            select(CheckServiceRow.id).where(
                CheckServiceRow.project_id == project_id,
                CheckServiceRow.name == suite.service.name,
                CheckServiceRow.archived_at.is_(None),
            )
        )
        if found is None:
            raise InvalidInputError(
                f"the project has no check service '{suite.service.name}'"
            )

    @staticmethod
    def _require(row: OwnSuiteRow, *states: OwnSuiteState) -> None:
        if row.state not in {state.value for state in states}:
            raise ConflictError(f"the gate '{row.name}' is {row.state}")

    async def _open(
        self,
        session: AsyncSession,
        principal: Principal,
        project: str,
        name: str,
        permission: str,
    ) -> tuple[ProjectRow, OwnSuiteRow]:
        owner = await self._scope.require(
            session, principal, project, permission, write=permission != self.READ
        )
        row = await self._find(session, owner.id, name)
        if row is None or row.archived_at is not None:
            raise NotFoundError(f"project '{owner.slug}' has no gate '{name}'")
        return owner, row

    @staticmethod
    async def _find(
        session: AsyncSession, project_id: int, name: str
    ) -> OwnSuiteRow | None:
        return await session.scalar(
            select(OwnSuiteRow).where(
                OwnSuiteRow.project_id == project_id, OwnSuiteRow.name == name
            )
        )

    async def _changed(
        self,
        session: AsyncSession,
        principal: Principal,
        owner: ProjectRow,
        row: OwnSuiteRow,
        action: str,
        reason: str = "",
    ) -> OwnSuite:
        row.changed_by = principal.user_id
        row.changed_at = datetime.now(UTC)
        await session.flush()
        self._audit(session, principal, owner, row.name, action, reason)
        return await self._record(session, row, owner.slug)

    @staticmethod
    def _audit(
        session: AsyncSession,
        principal: Principal,
        owner: ProjectRow,
        name: str,
        action: str,
        reason: str = "",
    ) -> None:
        AuditLog.add(
            session,
            principal.user_id,
            f"suite.{action}",
            f"suite:{owner.slug}/{name}",
            reason=reason,
            project_id=owner.id,
        )

    @staticmethod
    async def _versions(
        session: AsyncSession, row: OwnSuiteRow
    ) -> builtins.list[OwnSuiteVersionRow]:
        rows = await session.scalars(
            select(OwnSuiteVersionRow)
            .where(OwnSuiteVersionRow.suite_id == row.id)
            .order_by(OwnSuiteVersionRow.number.desc())
        )
        return builtins.list(rows)

    @staticmethod
    async def used_by(session: AsyncSession, row: OwnSuiteRow) -> builtins.list[str]:
        agents = await session.scalars(
            select(AgentRow)
            .where(AgentRow.project_id == row.project_id)
            .order_by(AgentRow.slug)
        )
        return [
            agent.slug
            for agent in agents
            if (agent.gate_settings or {}).get("suite") == row.name
        ]

    async def _record(
        self, session: AsyncSession, row: OwnSuiteRow, project: str
    ) -> OwnSuite:
        users: dict[int, str] = dict(
            (await session.execute(select(UserRow.id, UserRow.username))).tuples().all()
        )
        base = None
        try:
            base = await self._library.load(
                session, row.project_id, row.base.split("@")[0]
            )
        except NotFoundError:
            pass  # the gate it started from is gone
        return OwnSuite(
            project=project,
            name=row.name,
            base=row.base,
            state=OwnSuiteState(row.state),
            draft=Suite.model_validate(row.draft),
            base_suite=base,
            versions=[
                OwnSuiteVersion(
                    number=version.number,
                    suite=Suite.model_validate(version.content),
                    published_by=users.get(version.published_by or 0),
                    published_at=version.published_at,
                )
                for version in await self._versions(session, row)
            ],
            used_by=await self.used_by(session, row),
            created_by=users.get(row.created_by or 0),
            changed_by=users.get(row.changed_by or 0),
            changed_at=row.changed_at,
        )
