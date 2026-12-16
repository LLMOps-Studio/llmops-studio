"""Gate settings of an agent: its dataset and stricter thresholds."""

from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.agents import RegistryService
from llmops_studio.audit import AuditLog
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import AgentRow, AssetRow, AssetVersionRow
from llmops_studio.errors import InvalidInputError
from llmops_studio.projects import ProjectScope

from .models import GateSettings, GateSettingsView, Suite
from .suites import SuiteStore


class GateSettingsService:
    """The settings name the agent's suite and change only that suite.

    A lead sets them. They can only tighten the suite: a lower rate
    threshold, a higher latency limit or a dataset without the suite's
    fields is refused, so a team cannot make its own gate easier.
    """

    def __init__(
        self, database: Database, policy: AccessPolicy, suites: SuiteStore
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._suites = suites

    async def get(
        self, principal: Principal, project: str | None, agent_slug: str
    ) -> GateSettingsView:
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, "agent.read", write=False
            )
            agent = await RegistryService.find_agent(session, row, agent_slug)
            return await self._view(session, agent)

    async def put(
        self,
        principal: Principal,
        project: str | None,
        agent_slug: str,
        settings: GateSettings,
    ) -> GateSettingsView:
        async with self._database.session() as session, session.begin():
            row = await self._scope.require(session, principal, project, "agent.update")
            agent = await RegistryService.find_agent(session, row, agent_slug)
            suite = self._suites.load(settings.suite or agent.type)
            self.check_stricter(suite, settings)
            if settings.dataset_version_id is not None:
                await self._dataset(session, suite, settings.dataset_version_id, agent)
            agent.gate_settings = settings.model_dump(mode="json")
            AuditLog.add(
                session,
                principal.user_id,
                "agent.gate_settings",
                f"agent:{row.slug}/{agent_slug}",
                detail=agent.gate_settings,
                project_id=row.id,
            )
            return await self._view(session, agent)

    @staticmethod
    def suite_name(agent: AgentRow) -> str:
        """The agent's suite: from its settings, else named like its type."""
        return (agent.gate_settings or {}).get("suite") or agent.type

    async def effective(self, session: AsyncSession, agent: AgentRow) -> Suite:
        """The agent's suite with its settings applied."""
        suite = self._suites.load(self.suite_name(agent))
        if not agent.gate_settings:
            return suite
        settings = GateSettings.model_validate(agent.gate_settings)
        sha256 = None
        if settings.dataset_version_id is not None:
            version, _ = await self._dataset(
                session, suite, settings.dataset_version_id, agent
            )
            sha256 = version.sha256
        return self._suites.resolve(suite, settings, sha256)

    @staticmethod
    def check_stricter(suite: Suite, settings: GateSettings) -> None:
        for name, value in settings.rates.items():
            if name not in suite.checks.RATES:
                raise InvalidInputError(f"'{name}' is not a rate check")
            threshold = getattr(suite.checks, name)
            if threshold is None:
                raise InvalidInputError(
                    f"suite {suite.ref} has no {name} check to tighten"
                )
            if not threshold.min_ci_lower <= value <= 1.0:
                raise InvalidInputError(
                    f"{name} must be from {threshold.min_ci_lower} (the suite) to 1;"
                    " a lower value would loosen the gate"
                )
        if settings.p95_max_s is not None:
            latency = suite.checks.latency
            if latency is None:
                raise InvalidInputError(f"suite {suite.ref} has no latency check")
            if settings.p95_max_s > latency.p95_max_s:
                raise InvalidInputError(
                    f"p95 must be at most {latency.p95_max_s} s (the suite);"
                    " a higher value would loosen the gate"
                )
        if settings.margin is not None:
            paired = suite.checks.vs_baseline
            if paired is None:
                raise InvalidInputError(f"suite {suite.ref} has no baseline check")
            if settings.margin > paired.margin:
                raise InvalidInputError(
                    f"margin must be at most {paired.margin} (the suite);"
                    " a higher value would loosen the gate"
                )

    async def _dataset(
        self, session: AsyncSession, suite: Suite, version_id: int, agent: AgentRow
    ) -> tuple[AssetVersionRow, AssetRow]:
        """A dataset version of the agent's own project."""
        version = await session.get(AssetVersionRow, version_id)
        asset = await session.get(AssetRow, version.asset_id) if version else None
        if (
            version is None
            or asset is None
            or asset.kind != "dataset"
            or asset.project_id != agent.project_id
        ):
            raise InvalidInputError(f"dataset version {version_id} does not exist")
        missing = [
            name
            for name in SuiteStore.required_fields(suite)
            if name not in version.fields
        ]
        if missing:
            raise InvalidInputError(
                f"{asset.name}@{version.number} has no field {', '.join(missing)},"
                f" which suite {suite.ref} needs"
            )
        return version, asset

    async def _view(self, session: AsyncSession, agent: AgentRow) -> GateSettingsView:
        suite = self._suites.load(self.suite_name(agent))
        settings = GateSettings.model_validate(agent.gate_settings or {})
        dataset = suite.dataset.path
        if settings.dataset_version_id is not None:
            version, asset = await self._dataset(
                session, suite, settings.dataset_version_id, agent
            )
            dataset = f"{asset.name}@{version.number}"
        latency = suite.checks.latency
        return GateSettingsView(
            suite=suite.ref,
            settings=settings,
            suite_rates={
                name: getattr(suite.checks, name).min_ci_lower
                for name in suite.checks.RATES
                if getattr(suite.checks, name) is not None
            },
            suite_p95_max_s=latency.p95_max_s if latency else None,
            suite_margin=(
                suite.checks.vs_baseline.margin if suite.checks.vs_baseline else None
            ),
            required_fields=SuiteStore.required_fields(suite),
            dataset=dataset,
        )
