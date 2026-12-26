"""Keeps the labs in the mode that the admin chose."""

import asyncio
from datetime import UTC, datetime

from sqlalchemy import select

from evenbeam.agents import Stage
from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.client.lab_directory import LabDirectory
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    AppSettingRow,
    GateRunRow,
    ProjectRow,
    RunRow,
)
from evenbeam.engine import NodeCatalog
from evenbeam.errors import InvalidInputError

from .models import (
    LabMode,
    LabPower,
    LabPowerChange,
    LabPowerReport,
    LabPowerSettings,
)
from .switch import LabSwitch


class LabPowerService:
    PERMISSION = "platform.admin"
    NAME = "labs"

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        directory: LabDirectory,
        catalog: NodeCatalog,
    ) -> None:
        self._database = database
        self._policy = policy
        self._directory = directory
        self._labs = {spec.type: spec.lab for spec in catalog.specs() if spec.lab}
        self.switch = LabSwitch.from_env()

    async def report(self, principal: Principal) -> LabPowerReport:
        self._policy.require(principal, self.PERMISSION)
        settings = await self.current()
        needed = await self._needed_by()
        labs = await asyncio.gather(
            *(self._lab(lab, settings, needed) for lab in self.switch.labs)
        )
        return LabPowerReport(labs=labs, sleep_after_min=settings.sleep_after_min)

    async def change(
        self, principal: Principal, change: LabPowerChange
    ) -> LabPowerReport:
        """Audit: labs.power. It works at once, without a restart."""
        self._policy.require(principal, self.PERMISSION)
        unknown = set(change.modes) - set(self.switch.labs)
        if unknown:
            raise InvalidInputError(f"no lab is named {', '.join(sorted(unknown))}")
        before = await self.current()
        after = LabPowerSettings(
            modes={**before.modes, **change.modes},
            sleep_after_min=change.sleep_after_min,
        )
        async with self._database.session() as session, session.begin():
            row = await session.get(AppSettingRow, self.NAME)
            if row is None:
                row = AppSettingRow(name=self.NAME)
                session.add(row)
            row.value = after.model_dump(mode="json")
            row.updated_by = principal.user_id
            row.updated_at = datetime.now(UTC)
            AuditLog.add(
                session,
                principal.user_id,
                "labs.power",
                "platform:labs",
                reason=change.reason,
                detail={
                    "before": before.model_dump(mode="json"),
                    "after": after.model_dump(mode="json"),
                },
            )
        await self.apply()
        return await self.report(principal)

    async def current(self) -> LabPowerSettings:
        async with self._database.session() as session:
            row = await session.get(AppSettingRow, self.NAME)
            return LabPowerSettings.model_validate(row.value if row else {})

    async def off(self) -> set[str]:
        """The labs that the admin turned off."""
        modes = (await self.current()).modes
        return {lab for lab, mode in modes.items() if mode is LabMode.OFF}

    async def apply(self) -> None:
        """Tell each switch its mode. A container that started again forgot
        it, so the scheduler calls this regularly."""
        settings = await self.current()
        if settings.modes:
            await asyncio.gather(
                *(
                    self.switch.set(
                        lab,
                        settings.modes.get(lab, LabMode.ALWAYS),
                        settings.sleep_after_min,
                    )
                    for lab in self.switch.labs
                )
            )

    async def _lab(
        self, lab: str, settings: LabPowerSettings, needed: dict[str, list[str]]
    ) -> LabPower:
        installed = await self._directory.installed(lab)
        state = await self.switch.state(lab) if installed else None
        return LabPower(
            name=lab,
            installed=installed,
            mode=settings.modes.get(lab, LabMode.ALWAYS),
            switchable=state is not None,
            running=bool(state["running"]) if state else installed,
            memory_mb=state.get("memory_mb") if state else None,
            needed_by=needed.get(lab, []),
        )

    async def _needed_by(self) -> dict[str, list[str]]:
        """The live versions whose last gate has a node of the lab."""
        found: dict[str, list[str]] = {}
        async with self._database.session() as session:
            versions = await session.execute(
                select(AgentVersionRow, AgentRow.slug, ProjectRow.slug)
                .join(AgentRow, AgentRow.id == AgentVersionRow.agent_id)
                .join(ProjectRow, ProjectRow.id == AgentRow.project_id)
                .where(
                    AgentVersionRow.stage == Stage.PRODUCTION.value,
                    ProjectRow.archived_at.is_(None),
                )
                .order_by(ProjectRow.slug, AgentRow.slug)
            )
            for version, agent, project in versions.tuples().all():
                workflow = await session.scalar(
                    select(RunRow.workflow)
                    .join(GateRunRow, GateRunRow.run_id == RunRow.id)
                    .where(GateRunRow.agent_version_id == version.id)
                    .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                    .limit(1)
                )
                types = {node.get("type") for node in (workflow or {}).get("nodes", [])}
                for lab in {self._labs[t] for t in types if t in self._labs}:
                    found.setdefault(lab, []).append(
                        f"{project}/{agent}@v{version.number}"
                    )
        return found
