"""Gate runs: a suite against one agent version, with an optional baseline."""

import logging
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.agents import RegistryService, Stage, VersionSpec
from evenbeam.assets.refs import AssetRefs
from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    GateRunRow,
    ProjectRow,
    RunRow,
    UserRow,
)
from evenbeam.engine import NodeRunStatus, RunResult, RunStatus
from evenbeam.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
)
from evenbeam.projects import ProjectScope
from evenbeam.runs import AnswerStore, RunFinisher, RunRequest, RunRunner, RunService

from .changes import InputChanges
from .models import (
    GateComparison,
    GateFilter,
    GatePage,
    GateRequest,
    GateRunRecord,
    GateSummary,
    GateTrigger,
    InputChange,
    ResolvedInputs,
    SpecDiff,
    SuiteDetail,
)
from .resolver import InputResolver
from .settings import GateSettingsService
from .suites import SuiteCompiler, SuiteStore
from .summary import GateSummarizer

logger = logging.getLogger(__name__)


class GateService(RunFinisher):
    """Starts gate runs and writes their verdict when the run ends.

    Change detection: a gate result belongs to (version content, baseline,
    suite and its data, resolved inputs). When all of them are unchanged, the
    earlier result is returned and no model is called again. The resolved
    inputs include the Ollama digest: after ``ollama pull`` changes the
    weights behind a name, the gate runs again.
    """

    # Verdict of a gate run whose workflow failed before the gate node.
    ERROR = "ERROR"
    # A person stopped the run: no result, so an earlier verdict stays.
    STOPPED = "STOPPED"

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        suites: SuiteStore,
        runs: RunService,
        runner: RunRunner,
        settings: GateSettingsService | None = None,
        resolver: InputResolver | None = None,
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._suites = suites
        self._settings = settings or GateSettingsService(database, policy, suites)
        self._runs = runs
        self.resolver = resolver or InputResolver(None, suites)
        self._summarizer = GateSummarizer()
        runner.add_finisher(self)

    async def start(
        self,
        principal: Principal,
        project: str | None,
        agent_slug: str,
        number: int,
        request: GateRequest,
        trigger: GateTrigger | None = None,
        earlier: GateRunRow | None = None,
    ) -> GateRunRecord:
        """``trigger``: None means a person, or CI when the request came
        with an API key. ``earlier``: a gate that stopped; this one uses its
        answers, so its inputs must be the same."""
        if trigger is None:
            trigger = (
                GateTrigger.CI if principal.via == "api_key" else GateTrigger.MANUAL
            )
        async with self._database.session() as session:
            row = await self._scope.require(session, principal, project, "gate.run")
            project_id, project_slug = row.id, row.slug
            agent = await RegistryService.find_agent(session, row, agent_slug)
            self._scope.check_open(f"agent '{agent_slug}'", agent.archived_at)
            version = await RegistryService.find_version(session, agent, number)
            baseline = await self._baseline(session, agent, version, request.baseline)
            # The agent's settings change its own suite only.
            if request.suite in ("", self._settings.suite_name(agent)):
                suite = await self._settings.effective(session, agent)
            else:
                suite = await self._settings.library.load(
                    session, project_id, request.suite
                )
            candidate_spec = VersionSpec.model_validate(version.spec)
            corpus = await self._corpus(session, project_id, candidate_spec)

        suite_hash = self._suites.suite_hash(suite)
        baseline_spec = VersionSpec.model_validate(baseline.spec) if baseline else None
        resolved = await self.resolver.resolve(
            candidate_spec, baseline_spec, suite, corpus
        )
        resolved_hash = resolved.content_hash()
        if earlier is not None and (earlier.suite_hash, earlier.resolved_hash) != (
            suite_hash,
            resolved_hash,
        ):
            raise ConflictError(
                "the dataset, the gate or a model changed since: old and new"
                " answers do not mix. Start the gate again."
            )
        if not request.force:
            reused = await self._reusable(version, baseline, suite_hash, resolved_hash)
            if reused is not None:
                return reused
        changes = await self._changes(version.id, suite.ref, suite_hash, resolved)

        candidate_ref = RegistryService.ref(project_slug, agent_slug, number)
        workflow = SuiteCompiler(suite).compile(
            candidate_ref, candidate_spec, baseline_spec
        )
        run_id = await self._runs.prepare(
            RunRequest(workflow=workflow),
            project_id,
            principal,
            earlier.run_id if earlier else None,
        )
        async with self._database.session() as session, session.begin():
            row = GateRunRow(
                agent_version_id=version.id,
                baseline_version_id=baseline.id if baseline else None,
                suite=suite.ref,
                suite_hash=suite_hash,
                run_id=run_id,
                verdict=None,
                resolved=resolved.model_dump(mode="json"),
                resolved_hash=resolved_hash,
                created_by=principal.user_id,
                created_at=datetime.now(UTC),
                trigger=trigger.value,
                changes=(
                    [change.model_dump() for change in changes]
                    if changes is not None
                    else None
                ),
            )
            session.add(row)
            await session.flush()
            AuditLog.add(
                session,
                principal.user_id,
                "gate.run",
                f"version:{candidate_ref}",
                detail={
                    "suite": suite.ref,
                    "run_id": run_id,
                    "trigger": trigger.value,
                    **({"continues": earlier.id} if earlier else {}),
                },
                project_id=project_id,
            )
            record = await self._record(session, row)
        await self._runs.launch(run_id)
        return record

    async def resume(self, principal: Principal, gate_id: int) -> GateRunRecord:
        """A new gate that uses the answers of one that stopped or broke, and
        asks only for the missing ones."""
        async with self._database.session() as session:
            row = await session.get(GateRunRow, gate_id)
            if row is None:
                raise NotFoundError(f"gate run {gate_id} does not exist")
            await self._require_read(session, principal, row)
            if not await self._can_continue(session, row):
                raise ConflictError(
                    "only a gate that stopped, with kept answers, can continue"
                )
            version = await session.get(AgentVersionRow, row.agent_version_id)
            agent = await session.get(AgentRow, version.agent_id)
            project = await session.get(ProjectRow, agent.project_id)
            baseline = (
                await session.get(AgentVersionRow, row.baseline_version_id)
                if row.baseline_version_id
                else None
            )
            slug, agent_slug, number = project.slug, agent.slug, version.number
            before = baseline.number if baseline else None
        return await self.start(
            principal,
            slug,
            agent_slug,
            number,
            GateRequest(suite=row.suite.split("@")[0], baseline=before, force=True),
            earlier=row,
        )

    async def _can_continue(self, session: AsyncSession, row: GateRunRow) -> bool:
        return row.verdict in (self.ERROR, self.STOPPED) and await AnswerStore.kept(
            session, row.run_id
        )

    async def pending_changes(
        self, principal: Principal, project: str, agent_slug: str, number: int
    ) -> tuple[str, list[InputChange] | None]:
        """What a gate of the version with its own suite would see now: the
        suite ref and the inputs that differ from its last gate (None: the
        version has no gate yet). No gate starts."""
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, "gate.read", write=False
            )
            agent = await RegistryService.find_agent(session, row, agent_slug)
            version = await RegistryService.find_version(session, agent, number)
            suite = await self._settings.effective(session, agent)
            spec = VersionSpec.model_validate(version.spec)
            corpus = await self._corpus(session, row.id, spec)
        resolved = await self.resolver.resolve(spec, None, suite, corpus)
        suite_hash = self._suites.suite_hash(suite)
        changes = await self._changes(version.id, suite.ref, suite_hash, resolved)
        return suite.ref, changes

    async def finished(self, run_id: str, result: RunResult | None) -> None:
        async with self._database.session() as session, session.begin():
            row = await session.scalar(
                select(GateRunRow).where(GateRunRow.run_id == run_id)
            )
            if row is None:
                return  # an ordinary workflow run, not a gate
            run = await session.get(RunRow, run_id)
            stopped = run is not None and run.status == RunStatus.STOPPED.value
            row.verdict = self.STOPPED if stopped else self.verdict_of(result)
            summary = self._summarizer.summarize(result)
            row.summary = summary.model_dump(mode="json") if summary else None
            logger.info("gate run %s: %s", row.id, row.verdict)

    @classmethod
    def verdict_of(cls, result: RunResult | None) -> str:
        gate = result.nodes.get("gate") if result else None
        if gate is None or gate.status is not NodeRunStatus.SUCCEEDED:
            return cls.ERROR
        verdict = gate.outputs["verdict"]
        value = verdict["verdict"] if isinstance(verdict, dict) else verdict.verdict
        return getattr(value, "value", value)

    async def history(
        self, principal: Principal, project: str | None, agent_slug: str, number: int
    ) -> list[GateRunRecord]:
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, "gate.read", write=False
            )
            agent = await RegistryService.find_agent(session, row, agent_slug)
            version = await RegistryService.find_version(session, agent, number)
            rows = await session.scalars(
                select(GateRunRow)
                .where(GateRunRow.agent_version_id == version.id)
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
            )
            return [await self._record(session, row) for row in rows]

    async def page(
        self,
        principal: Principal,
        project: str | None,
        wanted: GateFilter,
        offset: int = 0,
        limit: int = 50,
    ) -> GatePage:
        """The newest gate runs of one project, or of every project that
        the user can read."""
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            query = (
                select(GateRunRow)
                .join(
                    AgentVersionRow, AgentVersionRow.id == GateRunRow.agent_version_id
                )
                .join(AgentRow, AgentRow.id == AgentVersionRow.agent_id)
                .where(
                    AgentRow.project_id.in_(
                        await self._readable(session, principal, ids)
                    ),
                    *self._conditions(wanted),
                )
            )
            total = await session.scalar(
                select(func.count()).select_from(query.subquery())
            )
            rows = await session.scalars(
                query.order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                .offset(offset)
                .limit(limit)
            )
            gates = [await self._record(session, row) for row in rows.all()]
        return GatePage(gates=gates, total=total or 0)

    @staticmethod
    def _conditions(wanted: GateFilter) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if wanted.trigger is not None:
            conditions.append(GateRunRow.trigger == wanted.trigger.value)
        if wanted.verdict == "running":
            conditions.append(GateRunRow.verdict.is_(None))
        elif wanted.verdict is not None:
            conditions.append(GateRunRow.verdict == wanted.verdict)
        if wanted.agent:
            conditions.append(AgentRow.slug.icontains(wanted.agent, autoescape=True))
        return conditions

    async def _readable(
        self, session: AsyncSession, principal: Principal, ids: list[int]
    ) -> list[int]:
        """The projects of ``ids`` whose gates the user may read."""
        projects = await session.scalars(
            select(ProjectRow).where(ProjectRow.id.in_(ids))
        )
        return [
            project.id
            for project in projects.all()
            if self._scope.allows(
                principal,
                project,
                await ProjectScope.team_of(session, project),
                "gate.read",
            )
        ]

    async def _require_read(
        self, session: AsyncSession, principal: Principal, row: GateRunRow
    ) -> None:
        project = await self._project_of(session, row.agent_version_id)
        await self._scope.check(session, principal, project, "gate.read")

    async def get(self, principal: Principal, gate_id: int) -> GateRunRecord:
        async with self._database.session() as session:
            row = await session.get(GateRunRow, gate_id)
            if row is None:
                raise NotFoundError(f"gate run {gate_id} does not exist")
            await self._require_read(session, principal, row)
            record = await self._record(session, row)
        if record.run_id is not None:
            record.usage = (await self._runs.get(record.run_id)).usage
        return record

    async def compare(
        self, principal: Principal, a_id: int, b_id: int
    ) -> GateComparison:
        """Two gate runs: the spec fields that differ and their results."""
        specs: list[dict] = []
        records: list[GateRunRecord] = []
        async with self._database.session() as session:
            for gate_id in (a_id, b_id):
                row = await session.get(GateRunRow, gate_id)
                if row is None:
                    raise NotFoundError(f"gate run {gate_id} does not exist")
                await self._require_read(session, principal, row)
                version = await session.get(AgentVersionRow, row.agent_version_id)
                specs.append(
                    VersionSpec.model_validate(version.spec).model_dump(mode="json")
                )
                records.append(await self._record(session, row))
        a, b = records
        metrics = []
        if a.run_id and b.run_id:
            metrics = (await self._runs.compare(a.run_id, b.run_id)).metrics
        warning = None
        if a.suite != b.suite:
            warning = (
                f"The gates ran different suites ({a.suite}, {b.suite}): "
                "their numbers are not comparable."
            )
        resolved = [
            (
                {"resolved": record.resolved.model_dump(mode="json")}
                if record.resolved
                else {}
            )
            for record in records
        ]
        return GateComparison(
            a=a,
            b=b,
            spec=self._spec_diff(specs[0], specs[1])
            + self._spec_diff(resolved[0], resolved[1]),
            metrics=metrics,
            warning=warning,
        )

    @classmethod
    def _spec_diff(cls, a: dict, b: dict, prefix: str = "") -> list[SpecDiff]:
        diffs: list[SpecDiff] = []
        for key in sorted(set(a) | set(b)):
            left, right = a.get(key), b.get(key)
            name = f"{prefix}{key}"
            if isinstance(left, dict) and isinstance(right, dict):
                diffs.extend(cls._spec_diff(left, right, f"{name}."))
            elif left != right:
                diffs.append(SpecDiff(field=name, a=left, b=right))
        return diffs

    async def suite_names(self, principal: Principal, project: str | None) -> list[str]:
        """The built-in gates; with ``project`` its published ones too."""
        if project is None:
            return self._suites.names()
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, "agent.read", write=False
            )
            return await self._settings.library.names(session, row.id)

    async def suite(
        self, principal: Principal, name: str, project: str | None
    ) -> SuiteDetail:
        if project is None:
            suite = self._suites.load(name)
        else:
            async with self._database.session() as session:
                row = await self._scope.require(
                    session, principal, project, "agent.read", write=False
                )
                suite = await self._settings.library.load(session, row.id, name)
        return SuiteDetail(
            name=name, suite_hash=self._suites.suite_hash(suite), suite=suite
        )

    async def _baseline(
        self,
        session: AsyncSession,
        agent: AgentRow,
        version: AgentVersionRow,
        baseline: str | int | None,
    ) -> AgentVersionRow | None:
        if baseline is None:
            return None
        if baseline == "production":
            row = await session.scalar(
                select(AgentVersionRow).where(
                    AgentVersionRow.agent_id == agent.id,
                    AgentVersionRow.stage == Stage.PRODUCTION.value,
                )
            )
            # No production yet, or the candidate is production: no baseline.
            return row if row is not None and row.id != version.id else None
        if isinstance(baseline, str) and not baseline.isdigit():
            raise ConflictError(
                f"baseline must be 'production', a version number or null, "
                f"not '{baseline}'"
            )
        row = await RegistryService.find_version(session, agent, int(baseline))
        if row.id == version.id:
            raise ConflictError("a version cannot be its own baseline")
        return row

    async def _reusable(
        self,
        version: AgentVersionRow,
        baseline: AgentVersionRow | None,
        suite_hash: str,
        resolved_hash: str,
    ) -> GateRunRecord | None:
        same_baseline = (
            GateRunRow.baseline_version_id == baseline.id
            if baseline is not None
            else GateRunRow.baseline_version_id.is_(None)
        )
        async with self._database.session() as session:
            row = await session.scalar(
                select(GateRunRow)
                .where(
                    GateRunRow.agent_version_id == version.id,
                    same_baseline,
                    GateRunRow.suite_hash == suite_hash,
                    GateRunRow.resolved_hash == resolved_hash,
                    GateRunRow.verdict.is_not(None),
                    GateRunRow.verdict.not_in([self.ERROR, self.STOPPED]),
                )
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                .limit(1)
            )
            if row is None:
                return None
            record = await self._record(session, row)
            return record.model_copy(update={"reused": True})

    @staticmethod
    async def _project_of(session: AsyncSession, version_id: int) -> ProjectRow:
        return await session.scalar(
            select(ProjectRow)
            .join(AgentRow, AgentRow.project_id == ProjectRow.id)
            .join(AgentVersionRow, AgentVersionRow.agent_id == AgentRow.id)
            .where(AgentVersionRow.id == version_id)
        )

    async def _ref(self, session: AsyncSession, version_id: int | None) -> str | None:
        if version_id is None:
            return None
        row = await session.execute(
            select(ProjectRow.slug, AgentRow.slug, AgentVersionRow.number)
            .join(AgentRow, AgentRow.project_id == ProjectRow.id)
            .join(AgentVersionRow, AgentVersionRow.agent_id == AgentRow.id)
            .where(AgentVersionRow.id == version_id)
        )
        project, agent, number = row.one()
        return RegistryService.ref(project, agent, number)

    async def latest(
        self, session: AsyncSession, version_id: int
    ) -> GateRunRecord | None:
        """The newest gate run of a version, finished or running."""
        row = await session.scalar(
            select(GateRunRow)
            .where(GateRunRow.agent_version_id == version_id)
            .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
            .limit(1)
        )
        return await self._record(session, row) if row else None

    async def _record(self, session: AsyncSession, row: GateRunRow) -> GateRunRecord:
        creator = await session.get(UserRow, row.created_by) if row.created_by else None
        return GateRunRecord(
            id=row.id,
            version=await self._ref(session, row.agent_version_id),
            baseline=await self._ref(session, row.baseline_version_id),
            suite=row.suite,
            suite_hash=row.suite_hash,
            run_id=row.run_id,
            verdict=row.verdict,
            created_by=creator.username if creator else None,
            created_at=row.created_at,
            summary=GateSummary.model_validate(row.summary) if row.summary else None,
            resolved=(
                ResolvedInputs.model_validate(row.resolved) if row.resolved else None
            ),
            can_continue=await self._can_continue(session, row),
            trigger=GateTrigger(row.trigger or GateTrigger.MANUAL.value),
            changes=(
                [InputChange.model_validate(item) for item in row.changes]
                if row.changes is not None
                else None
            ),
        )

    @staticmethod
    async def _corpus(
        session: AsyncSession, project_id: int, spec: VersionSpec
    ) -> str | None:
        """The corpus version that the spec means now (a named corpus)."""
        if spec.corpus_ref is None:
            return None
        sha256 = await AssetRefs.sha256(session, project_id, "corpus", spec.corpus_ref)
        if sha256 is None:
            raise InvalidInputError(
                f"corpus_ref {spec.corpus_ref}: the project has no such corpus"
            )
        return sha256

    async def last_gate(self, version_id: int, suite_ref: str) -> GateRunRow | None:
        """The last gate of the version with a suite of the same name (any
        version of the suite file), with resolved inputs."""
        name = suite_ref.split("@")[0]
        async with self._database.session() as session:
            return await session.scalar(
                select(GateRunRow)
                .where(
                    GateRunRow.agent_version_id == version_id,
                    GateRunRow.suite.startswith(f"{name}@"),
                    GateRunRow.resolved.is_not(None),
                    # A stopped gate did not check these inputs.
                    func.coalesce(GateRunRow.verdict, "") != self.STOPPED,
                )
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                .limit(1)
            )

    async def _changes(
        self,
        version_id: int,
        suite_ref: str,
        suite_hash: str,
        resolved: ResolvedInputs,
    ) -> list[InputChange] | None:
        """The inputs that differ from the last gate of the version with the
        same suite; None when there is no such gate."""
        last = await self.last_gate(version_id, suite_ref)
        if last is None:
            return None
        return InputChanges.between(
            ResolvedInputs.model_validate(last.resolved),
            resolved,
            last.suite_hash,
            suite_hash,
        )
