"""The datasets of one agent: which versions its gates read, with what
result, and a new golden set for it."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.agents import RegistryService
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    AssetRow,
    AssetVersionRow,
    GateRunRow,
)
from evenbeam.errors import InvalidInputError
from evenbeam.gates.models import GateSettings
from evenbeam.gates.settings import GateSettingsService
from evenbeam.gates.suites import SuiteStore
from evenbeam.projects import ProjectScope

from .models import (
    AgentDatasetCreate,
    AgentDatasets,
    AgentDatasetUse,
    AssetKind,
    DatasetSource,
)
from .service import AssetService


class AgentDatasetService:
    """The source is the gate record (``resolved.dataset_sha256``): no
    table of its own."""

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        assets: AssetService,
        settings: GateSettingsService,
        suites: SuiteStore,
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._assets = assets
        self._settings = settings
        self._suites = suites

    async def of_agent(
        self, principal: Principal, project: str | None, agent_slug: str
    ) -> AgentDatasets:
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, "agent.read", write=False
            )
            agent = await RegistryService.find_agent(session, row, agent_slug)
            suite_name = GateSettingsService.suite_name(agent)
            current = self._suites.dataset_sha256(
                await self._settings.effective(session, agent)
            )
            uses = await self._uses(session, agent)
            shas = set(uses) | ({current} if current else set())
            uploaded = await self._uploaded(session, agent, shas)
            base = await self._settings.library.load(session, row.id, suite_name)
            default_sha = self._suites.dataset_sha256(base)
            versions = [
                self._use(
                    sha,
                    uses.get(sha, []),
                    uploaded.get(sha),
                    sha == current,
                    base.dataset.path if sha == default_sha else None,
                )
                for sha in shas
            ]
        versions.sort(key=self._order)
        return AgentDatasets(
            agent=agent_slug, project=row.slug, suite=suite_name, versions=versions
        )

    async def create(
        self,
        principal: Principal,
        project: str | None,
        agent_slug: str,
        body: AgentDatasetCreate,
    ) -> AgentDatasets:
        """A copy of the suite's dataset as a new dataset of the agent's
        project; the agent's gates read it from now on."""
        async with self._database.session() as session:
            row = await self._scope.require(session, principal, project, "agent.update")
            await self._scope.check(session, principal, row, "asset.write", write=True)
            agent = await RegistryService.find_agent(session, row, agent_slug)
            self._scope.check_open(f"agent '{agent_slug}'", agent.archived_at)
            suite_name = GateSettingsService.suite_name(agent)
            settings = GateSettings.model_validate(agent.gate_settings or {})
            project_slug = row.slug
            suite = await self._settings.library.load(session, row.id, suite_name)
        found = self._suites.dataset_file(suite)
        if found is None:
            raise InvalidInputError(f"suite {suite_name} has no dataset file to copy")
        content, filename = found
        detail = await self._assets.create(
            principal,
            AssetKind.DATASET,
            body.name,
            body.description,
            filename,
            content,
            suite_name,
            project_slug,
        )
        await self._settings.put(
            principal,
            project_slug,
            agent_slug,
            settings.model_copy(update={"dataset_version_id": detail.latest.id}),
        )
        return await self.of_agent(principal, project_slug, agent_slug)

    @staticmethod
    async def _uses(
        session: AsyncSession, agent: AgentRow
    ) -> dict[str, list[GateRunRow]]:
        """sha256 -> the agent's gate runs that read it, newest first."""
        rows = await session.scalars(
            select(GateRunRow)
            .join(AgentVersionRow, AgentVersionRow.id == GateRunRow.agent_version_id)
            .where(AgentVersionRow.agent_id == agent.id)
            .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
        )
        uses: dict[str, list[GateRunRow]] = {}
        for gate in rows:
            sha = (gate.resolved or {}).get("dataset_sha256")
            if sha:
                uses.setdefault(sha, []).append(gate)
        return uses

    @staticmethod
    async def _uploaded(
        session: AsyncSession, agent: AgentRow, shas: set[str]
    ) -> dict[str, tuple[AssetVersionRow, str]]:
        """sha256 -> the first dataset version of the agent's project with
        that content, and the dataset name."""
        if not shas:
            return {}
        rows = await session.execute(
            select(AssetVersionRow, AssetRow.name)
            .join(AssetRow, AssetRow.id == AssetVersionRow.asset_id)
            .where(
                AssetRow.project_id == agent.project_id,
                AssetRow.kind == AssetKind.DATASET.value,
                AssetVersionRow.sha256.in_(shas),
            )
            .order_by(AssetVersionRow.id)
        )
        found: dict[str, tuple[AssetVersionRow, str]] = {}
        for version, name in rows.tuples():
            found.setdefault(version.sha256, (version, name))
        return found

    @staticmethod
    def _order(use: AgentDatasetUse) -> tuple[bool, float]:
        """The current dataset first, then the most recently gated."""
        return not use.current, -(use.last_at.timestamp() if use.last_at else 0.0)

    @staticmethod
    def _use(
        sha: str,
        gates: list[GateRunRow],
        uploaded: tuple[AssetVersionRow, str] | None,
        current: bool,
        suite_path: str | None,
    ) -> AgentDatasetUse:
        last = gates[0] if gates else None
        if uploaded is not None:
            version, name = uploaded
            source, label = DatasetSource.UPLOADED, f"{name}@{version.number}"
            asset_id, number, rows = version.asset_id, version.number, version.rows
        else:
            source = DatasetSource.SUITE if suite_path else DatasetSource.UPLOADED
            label = suite_path or f"sha256:{sha[:12]}"
            asset_id = number = rows = None
        return AgentDatasetUse(
            sha256=sha,
            source=source,
            label=label,
            asset_id=asset_id,
            number=number,
            rows=rows,
            current=current,
            gates=len(gates),
            last_gate_id=last.id if last else None,
            last_verdict=last.verdict if last else None,
            last_at=last.created_at if last else None,
        )
