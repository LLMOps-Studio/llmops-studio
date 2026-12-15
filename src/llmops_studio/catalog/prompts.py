"""The prompts of the agent versions, grouped by project, name and version."""

import re
from typing import ClassVar

from sqlalchemy import select

from llmops_studio.agents import RegistryService
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import AgentRow, AgentVersionRow, ProjectRow
from llmops_studio.projects import ProjectScope

from .models import PromptEntry


class PromptCatalog:
    """A prompt lives in the version spec. Two versions with the same prompt
    name, version and text share one entry; a changed text under the same
    name and version is a second entry, so a silent edit shows."""

    PLACEHOLDER: ClassVar[re.Pattern[str]] = re.compile(
        r"(?<!\{)\{([A-Za-z_]\w*)\}(?!\})"
    )

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._scope = ProjectScope(policy)

    async def all(
        self, principal: Principal, project: str | None = None
    ) -> list[PromptEntry]:
        """The prompts of the agent versions of ``project``; None or ``*``:
        of every project that the user sees."""
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            rows = await session.execute(
                select(ProjectRow, AgentRow.slug, AgentVersionRow)
                .join(AgentRow, AgentRow.project_id == ProjectRow.id)
                .join(AgentVersionRow, AgentVersionRow.agent_id == AgentRow.id)
                .where(ProjectRow.id.in_(ids))
                .order_by(AgentVersionRow.created_at.desc())
            )
            entries: dict[tuple[str, str, str, str, str], PromptEntry] = {}
            for row, agent, version in rows.tuples():
                team = await ProjectScope.team_of(session, row)
                if not self._scope.allows(principal, row, team, "version.read"):
                    continue
                prompt = version.spec.get("prompt") or {}
                key = (
                    row.slug,
                    prompt.get("name", ""),
                    str(prompt.get("version", "1")),
                    prompt.get("system", ""),
                    prompt.get("template", ""),
                )
                entry = entries.get(key)
                ref = RegistryService.ref(row.slug, agent, version.number)
                if entry is None:
                    entries[key] = PromptEntry(
                        project=row.slug,
                        team=team,
                        name=key[1],
                        version=key[2],
                        system=key[3],
                        template=key[4],
                        variables=self.variables(key[4]),
                        used_by=[ref],
                        created_at=version.created_at,
                    )
                else:
                    entry.used_by.append(ref)
                    entry.created_at = min(entry.created_at, version.created_at)
            return sorted(
                entries.values(),
                key=lambda item: (item.project, item.name, item.version),
            )

    @classmethod
    def variables(cls, template: str) -> list[str]:
        return list(dict.fromkeys(cls.PLACEHOLDER.findall(template)))
