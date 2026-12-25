"""The nightly check: each production version, again only when it changed.

A gate result belongs to its resolved inputs. The check resolves the
inputs of each production version now: a new Ollama digest, a new official
or latest dataset or corpus, another saved prompt or another suite file
starts a gate; the same inputs keep the last result. A remote provider
shows no digest, so a gate older than ``max_age_days`` runs again too:
the model behind a provider name can change without notice.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.agents import Stage
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    GateRunRow,
    ProjectRow,
    RevalidationNightRow,
    RevalidationRow,
    UserRow,
)
from evenbeam.errors import NotFoundError, StudioError
from evenbeam.gates import (
    GateRequest,
    GateService,
    GateTrigger,
    InputChange,
    InputChanges,
)
from evenbeam.projects import ProjectScope

from .alarm import MissedCheckAlarm
from .models import (
    NightReport,
    NightSummary,
    PendingChange,
    ProductionVersion,
    RevalidationEntry,
    RevalidationOutcome,
)

logger = logging.getLogger(__name__)


class RevalidationService:
    """Runs the nightly check and shows its reports.

    The scheduler (Celery beat) starts one check a night; a platform admin
    can start one at any time. Each production version gets one entry: a
    gate ran (and why), the last result stays, or the gate could not start.
    """

    PERMISSION_START = "platform.admin"
    PERMISSION_READ = "gate.read"

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        gates: GateService,
        max_age_days: int = 7,
    ) -> None:
        self._database = database
        self._policy = policy
        self._scope = ProjectScope(policy)
        self._gates = gates
        self._max_age = timedelta(days=max_age_days)
        # The age that an admin set in the app; None: ``max_age_days``.
        self.max_age: Callable[[], Awaitable[timedelta]] | None = None
        # Told when the gate of a live version could not start.
        self.alarm: MissedCheckAlarm | None = None

    # ------------------------------------------------------------- check

    async def night(self, started_by: Principal | None = None) -> NightReport:
        """One check of every production version. ``started_by``: the
        admin who started it; None: the scheduler."""
        if started_by is not None:
            self._policy.require(started_by, self.PERMISSION_START)
        async with self._database.session() as session, session.begin():
            night = RevalidationNightRow(
                started_at=datetime.now(UTC),
                started_by=started_by.user_id if started_by else None,
            )
            session.add(night)
            await session.flush()
            night_id = night.id
        if self.max_age is not None:
            self._max_age = await self.max_age()
        for version in await self._production():
            entry = await self._check_safely(version)
            async with self._database.session() as session, session.begin():
                session.add(
                    RevalidationRow(
                        night_id=night_id,
                        project_id=version.project_id,
                        agent_version_id=version.version_id,
                        outcome=entry.outcome.value,
                        reason=entry.reason,
                        changes=(
                            [change.model_dump() for change in entry.changes]
                            if entry.changes is not None
                            else None
                        ),
                        gate_run_id=entry.gate_id,
                    )
                )
            logger.info(
                "nightly: %s %s (%s)", version.ref, entry.outcome.value, entry.reason
            )
            if entry.outcome is RevalidationOutcome.ERROR and self.alarm is not None:
                await self.alarm.not_checked(
                    version.project_id, version.ref, entry.reason
                )
        return await self._report(Principal.system(), night_id)

    async def _check_safely(self, version: ProductionVersion) -> RevalidationEntry:
        """An unexpected error of one version does not stop the night: the
        other versions still get their check."""
        try:
            return await self._check(version)
        except Exception as error:
            logger.exception("nightly: %s was not checked", version.ref)
            return self._entry(
                version,
                RevalidationOutcome.ERROR,
                f"unexpected error ({type(error).__name__}): see the log of the worker",
            )

    async def _check(self, version: ProductionVersion) -> RevalidationEntry:
        system = Principal.system()
        try:
            suite_ref, changes = await self._gates.pending_changes(
                system, version.project, version.agent, version.number
            )
            last = await self._gates.last_gate(version.version_id, suite_ref)
        except StudioError as error:
            return self._entry(version, RevalidationOutcome.ERROR, str(error))
        reason = self._reason(changes, last)
        if reason is None:
            return self._entry(
                version,
                RevalidationOutcome.SKIPPED,
                f"inputs unchanged since gate #{last.id}" if last else "",
                changes=[],
            )
        request = GateRequest(suite="", baseline=None, force=True)
        try:
            gate = await self._gates.start(
                system,
                version.project,
                version.agent,
                version.number,
                request,
                trigger=GateTrigger.NIGHTLY,
            )
        except StudioError as error:
            return self._entry(
                version, RevalidationOutcome.ERROR, str(error), changes=changes
            )
        return self._entry(
            version, RevalidationOutcome.RAN, reason, changes=changes, gate_id=gate.id
        )

    def _reason(
        self, changes: list[InputChange] | None, last: GateRunRow | None
    ) -> str | None:
        """Why a gate runs; None: the last result stays."""
        if changes is None or last is None:
            return "no gate yet"
        if changes:
            return InputChanges.describe(changes)
        age = datetime.now(UTC) - self._aware(last.created_at)
        if age >= self._max_age:
            return f"last gate #{last.id} is {age.days} days old"
        return None

    @staticmethod
    def _aware(moment: datetime) -> datetime:
        # SQLite gives naive datetimes; the studio writes UTC.
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)

    @staticmethod
    def _entry(
        version: ProductionVersion,
        outcome: RevalidationOutcome,
        reason: str,
        changes: list[InputChange] | None = None,
        gate_id: int | None = None,
    ) -> RevalidationEntry:
        return RevalidationEntry(
            project=version.project,
            version=version.ref,
            outcome=outcome,
            reason=reason,
            changes=changes,
            gate_id=gate_id,
        )

    async def _production(self) -> list[ProductionVersion]:
        async with self._database.session() as session:
            rows = await session.execute(
                select(
                    ProjectRow.id,
                    ProjectRow.slug,
                    AgentRow.slug,
                    AgentVersionRow.id,
                    AgentVersionRow.number,
                )
                .join(AgentRow, AgentRow.project_id == ProjectRow.id)
                .join(AgentVersionRow, AgentVersionRow.agent_id == AgentRow.id)
                .where(
                    AgentVersionRow.stage == Stage.PRODUCTION.value,
                    ProjectRow.archived_at.is_(None),
                )
                .order_by(ProjectRow.slug, AgentRow.slug)
            )
            return [
                ProductionVersion(
                    project_id=project_id,
                    project=project,
                    agent=agent,
                    version_id=version_id,
                    number=number,
                )
                for project_id, project, agent, version_id, number in rows.tuples()
            ]

    # ----------------------------------------------------------- reports

    async def nights(self, principal: Principal, limit: int = 30) -> list[NightSummary]:
        """The last checks, newest first. The counts include only the
        projects whose gates the user reads."""
        async with self._database.session() as session:
            readable = await self._readable(session, principal)
            nights = await session.execute(
                select(RevalidationNightRow, UserRow.username)
                .outerjoin(UserRow, UserRow.id == RevalidationNightRow.started_by)
                .order_by(RevalidationNightRow.started_at.desc())
                .limit(limit)
            )
            summaries = []
            for night, username in nights.tuples():
                outcomes = await session.scalars(
                    select(RevalidationRow.outcome).where(
                        RevalidationRow.night_id == night.id,
                        RevalidationRow.project_id.in_(readable),
                    )
                )
                summaries.append(self._summary(night, username, list(outcomes)))
            return summaries

    async def report(self, principal: Principal, night_id: int) -> NightReport:
        return await self._report(principal, night_id)

    async def _report(self, principal: Principal, night_id: int) -> NightReport:
        async with self._database.session() as session:
            found = await session.execute(
                select(RevalidationNightRow, UserRow.username)
                .outerjoin(UserRow, UserRow.id == RevalidationNightRow.started_by)
                .where(RevalidationNightRow.id == night_id)
            )
            row = found.tuples().first()
            if row is None:
                raise NotFoundError(f"nightly check {night_id} does not exist")
            night, username = row
            readable = await self._readable(session, principal)
            rows = await session.execute(
                select(
                    RevalidationRow,
                    ProjectRow.slug,
                    AgentRow.slug,
                    AgentVersionRow.number,
                    GateRunRow.verdict,
                )
                .join(ProjectRow, ProjectRow.id == RevalidationRow.project_id)
                .join(
                    AgentVersionRow,
                    AgentVersionRow.id == RevalidationRow.agent_version_id,
                )
                .join(AgentRow, AgentRow.id == AgentVersionRow.agent_id)
                .outerjoin(GateRunRow, GateRunRow.id == RevalidationRow.gate_run_id)
                .where(
                    RevalidationRow.night_id == night_id,
                    RevalidationRow.project_id.in_(readable),
                )
                .order_by(ProjectRow.slug, AgentRow.slug)
            )
            entries = [
                RevalidationEntry(
                    project=project,
                    version=f"{project}/{agent}@v{number}",
                    outcome=RevalidationOutcome(entry.outcome),
                    reason=entry.reason,
                    changes=(
                        [InputChange.model_validate(c) for c in entry.changes]
                        if entry.changes is not None
                        else None
                    ),
                    gate_id=entry.gate_run_id,
                    verdict=verdict,
                )
                for entry, project, agent, number, verdict in rows.tuples()
            ]
        summary = self._summary(night, username, [e.outcome.value for e in entries])
        return NightReport(**summary.model_dump(), entries=entries)

    @staticmethod
    def _summary(
        night: RevalidationNightRow, username: str | None, outcomes: list[str]
    ) -> NightSummary:
        return NightSummary(
            id=night.id,
            started_at=night.started_at,
            started_by=username,
            ran=outcomes.count(RevalidationOutcome.RAN.value),
            skipped=outcomes.count(RevalidationOutcome.SKIPPED.value),
            errors=outcomes.count(RevalidationOutcome.ERROR.value),
        )

    async def _readable(self, session: AsyncSession, principal: Principal) -> list[int]:
        """Ids of the projects whose gates the principal reads."""
        ids = await self._scope.ids(session, principal, None)
        projects = await session.scalars(
            select(ProjectRow).where(ProjectRow.id.in_(ids))
        )
        readable = []
        for project in projects:
            team = await ProjectScope.team_of(session, project)
            if self._scope.allows(principal, project, team, self.PERMISSION_READ):
                readable.append(project.id)
        return readable

    # ---------------------------------------------------------- pending

    async def pending(
        self, principal: Principal, project: str | None = None
    ) -> list[PendingChange]:
        """Production versions whose inputs differ now from their last
        gate: the next nightly check runs them. No gate starts."""
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            readable = set(await self._readable(session, principal)) & set(ids)
        pending = []
        for version in await self._production():
            if version.project_id not in readable:
                continue
            try:
                suite_ref, changes = await self._gates.pending_changes(
                    principal, version.project, version.agent, version.number
                )
            except StudioError as error:
                logger.info("pending: %s: %s", version.ref, error)
                continue
            if changes is None or changes:
                pending.append(
                    PendingChange(
                        project=version.project,
                        version=version.ref,
                        suite=suite_ref,
                        changes=changes,
                    )
                )
        return pending
