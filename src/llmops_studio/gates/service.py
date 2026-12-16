"""Gate runs: a suite against one agent version, with an optional baseline."""

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.agents import RegistryService, Stage, VersionSpec
from llmops_studio.assets.refs import AssetRefs
from llmops_studio.audit import AuditLog
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import (
    AgentRow,
    AgentVersionRow,
    GateRunRow,
    ProjectRow,
    UserRow,
)
from llmops_studio.engine import NodeRunStatus, RunResult
from llmops_studio.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    StudioError,
)
from llmops_studio.projects import ProjectScope
from llmops_studio.runs import RunFinisher, RunRequest, RunRunner, RunService

from .changes import InputChanges
from .models import (
    GateComparison,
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
    ) -> GateRunRecord:
        """``trigger``: None means a person, or CI when the request came
        with an API key."""
        if trigger is None:
            trigger = (
                GateTrigger.CI if principal.via == "api_key" else GateTrigger.MANUAL
            )
        async with self._database.session() as session:
            row = await self._scope.require(session, principal, project, "gate.run")
            project_id, project_slug = row.id, row.slug
            agent = await RegistryService.find_agent(session, row, agent_slug)
            version = await RegistryService.find_version(session, agent, number)
            baseline = await self._baseline(session, agent, version, request.baseline)
            # The agent's settings change its own suite only.
            if request.suite in ("", self._settings.suite_name(agent)):
                suite = await self._settings.effective(session, agent)
            else:
                suite = self._suites.load(request.suite)
            candidate_spec = VersionSpec.model_validate(version.spec)
            corpus = await self._corpus(session, project_id, candidate_spec)

        suite_hash = self._suites.suite_hash(suite)
        baseline_spec = VersionSpec.model_validate(baseline.spec) if baseline else None
        resolved = await self.resolver.resolve(
            candidate_spec, baseline_spec, suite, corpus
        )
        resolved_hash = resolved.content_hash()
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
            RunRequest(workflow=workflow), project_id, principal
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
                detail={"suite": suite.ref, "run_id": run_id, "trigger": trigger.value},
                project_id=project_id,
            )
            record = await self._record(session, row)
        self._runs.launch(run_id)
        return record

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
            row.verdict = self.verdict_of(result)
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

    async def recent(
        self, principal: Principal, limit: int, project: str | None = None
    ) -> list[GateRunRecord]:
        """The newest gate runs of one project, or of every project that
        the user can read."""
        records: list[GateRunRecord] = []
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            rows = await session.stream_scalars(
                select(GateRunRow)
                .join(
                    AgentVersionRow, AgentVersionRow.id == GateRunRow.agent_version_id
                )
                .join(AgentRow, AgentRow.id == AgentVersionRow.agent_id)
                .where(AgentRow.project_id.in_(ids))
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
            )
            async for row in rows:
                if await self._readable(session, principal, row):
                    records.append(await self._record(session, row))
                    if len(records) == limit:
                        break
        return records

    async def _readable(
        self, session: AsyncSession, principal: Principal, row: GateRunRow
    ) -> bool:
        project = await self._project_of(session, row.agent_version_id)
        team = await ProjectScope.team_of(session, project)
        return self._scope.allows(principal, project, team, "gate.read")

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

    async def nightly(self) -> list[GateRunRecord]:
        """Gate each production version again, with fresh model calls.

        The version did not change, but the model behind a provider name
        can change without notice. A nightly FAIL of a production version
        is drift, not a code change.
        """
        principal = Principal.system()
        async with self._database.session() as session:
            rows = await session.execute(
                select(
                    ProjectRow.slug,
                    AgentRow.slug,
                    AgentRow.type,
                    AgentVersionRow.number,
                )
                .join(AgentRow, AgentRow.project_id == ProjectRow.id)
                .join(AgentVersionRow, AgentVersionRow.agent_id == AgentRow.id)
                .where(AgentVersionRow.stage == Stage.PRODUCTION.value)
                .order_by(ProjectRow.slug, AgentRow.slug)
            )
            production = rows.tuples().all()
        suites = set(self._suites.names())
        started = []
        for project, agent, agent_type, number in production:
            if agent_type not in suites:
                logger.info(
                    "nightly: no suite for %s/%s (%s)", project, agent, agent_type
                )
                continue
            request = GateRequest(suite=agent_type, baseline=None, force=True)
            try:
                started.append(
                    await self.start(principal, project, agent, number, request)
                )
            except StudioError as error:
                logger.warning("nightly: %s/%s@v%d: %s", project, agent, number, error)
        return started

    def suite_names(self) -> list[str]:
        return self._suites.names()

    def suite(self, name: str) -> SuiteDetail:
        suite = self._suites.load(name)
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
                    GateRunRow.verdict != self.ERROR,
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

    async def _changes(
        self,
        version_id: int,
        suite_ref: str,
        suite_hash: str,
        resolved: ResolvedInputs,
    ) -> list[InputChange] | None:
        """The inputs that differ from the last gate of the version with the
        same suite; None when there is no such gate."""
        name = suite_ref.split("@")[0]
        async with self._database.session() as session:
            last = await session.scalar(
                select(GateRunRow)
                .where(
                    GateRunRow.agent_version_id == version_id,
                    GateRunRow.suite.startswith(f"{name}@"),
                    GateRunRow.resolved.is_not(None),
                )
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                .limit(1)
            )
        if last is None:
            return None
        return InputChanges.between(
            ResolvedInputs.model_validate(last.resolved),
            resolved,
            last.suite_hash,
            suite_hash,
        )
