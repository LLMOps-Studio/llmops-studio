"""Gate settings of an agent: its dataset and stricter thresholds."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.agents import RegistryService
from evenbeam.assets.refs import AssetRefs
from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import AgentRow, AssetRow, AssetVersionRow, CheckServiceRow
from evenbeam.errors import InvalidInputError
from evenbeam.projects import ProjectScope

from .library import SuiteLibrary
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
        self.library = SuiteLibrary(suites)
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
            self._scope.check_open(f"agent '{agent_slug}'", agent.archived_at)
            suite = await self.library.load(
                session, row.id, settings.suite or agent.type
            )
            self.check_stricter(suite, settings)
            if settings.dataset_version_id is not None and settings.dataset:
                raise InvalidInputError(
                    "give a dataset version or a dataset name, not both"
                )
            await self._chosen(session, suite, settings, agent)
            await self._check_service(session, agent, settings)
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
        suite = await self.library.load(
            session, agent.project_id, self.suite_name(agent)
        )
        if not agent.gate_settings:
            return suite
        settings = GateSettings.model_validate(agent.gate_settings)
        chosen = await self._chosen(session, suite, settings, agent)
        sha256 = chosen[0].sha256 if chosen else None
        return self._suites.resolve(suite, settings, sha256)

    async def _chosen(
        self,
        session: AsyncSession,
        suite: Suite,
        settings: GateSettings,
        agent: AgentRow,
    ) -> tuple[AssetVersionRow, AssetRow] | None:
        """The dataset version of the settings: a fixed one, or the current
        version of a named dataset; None: the suite's own file."""
        version_id = settings.dataset_version_id
        if settings.dataset:
            current = await AssetRefs.current(
                session, agent.project_id, "dataset", settings.dataset
            )
            if current is None:
                raise InvalidInputError(
                    f"the project has no dataset '{settings.dataset}'"
                )
            version_id = current.id
        if version_id is None:
            return None
        return await self._dataset(session, suite, version_id, agent)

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

        for name in Suite.OPTIONAL:
            own, added = getattr(suite, name), getattr(settings, name)
            if own and added and added.min_ci_lower < own.min_ci_lower:
                raise InvalidInputError(
                    f"{name} must be at least {own.min_ci_lower} (the suite);"
                    " a lower value would loosen the gate"
                )

    @staticmethod
    async def _check_service(
        session: AsyncSession, agent: AgentRow, settings: GateSettings
    ) -> None:
        if settings.service is None:
            return
        found = await session.scalar(
            select(CheckServiceRow.id).where(
                CheckServiceRow.project_id == agent.project_id,
                CheckServiceRow.name == settings.service.name,
                CheckServiceRow.archived_at.is_(None),
            )
        )
        if found is None:
            raise InvalidInputError(
                f"the project has no check service '{settings.service.name}'"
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
        suite = await self.library.load(
            session, agent.project_id, self.suite_name(agent)
        )
        settings = GateSettings.model_validate(agent.gate_settings or {})
        dataset = suite.dataset.path
        chosen = await self._chosen(session, suite, settings, agent)
        if chosen is not None:
            version, asset = chosen
            dataset = f"{asset.name}@{version.number}"
            if settings.dataset:
                dataset += " (the official version, else the latest)"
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
            suite_judge=suite.judge,
            suite_service=suite.service,
            required_fields=SuiteStore.required_fields(suite),
            dataset=dataset,
        )
