"""The prompts of the agent versions, grouped by team, name and version."""

import re
from typing import ClassVar

from sqlalchemy import select

from llmops_studio.agents import RegistryService
from llmops_studio.auth import AccessPolicy, Principal
from llmops_studio.db import Database
from llmops_studio.db.tables import AgentRow, AgentVersionRow, TeamRow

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
        self._policy = policy

    async def all(self, principal: Principal) -> list[PromptEntry]:
        async with self._database.session() as session:
            rows = await session.execute(
                select(TeamRow.slug, AgentRow.slug, AgentVersionRow)
                .join(AgentRow, AgentRow.team_id == TeamRow.id)
                .join(AgentVersionRow, AgentVersionRow.agent_id == AgentRow.id)
                .order_by(AgentVersionRow.created_at.desc())
            )
            entries: dict[tuple[str, str, str, str, str], PromptEntry] = {}
            for team, agent, version in rows:
                if not self._policy.allows(principal, "version.read", team):
                    continue
                prompt = version.spec.get("prompt") or {}
                key = (
                    team,
                    prompt.get("name", ""),
                    str(prompt.get("version", "1")),
                    prompt.get("system", ""),
                    prompt.get("template", ""),
                )
                entry = entries.get(key)
                ref = RegistryService.ref(team, agent, version.number)
                if entry is None:
                    entries[key] = PromptEntry(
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
                entries.values(), key=lambda item: (item.team, item.name, item.version)
            )

    @classmethod
    def variables(cls, template: str) -> list[str]:
        return list(dict.fromkeys(cls.PLACEHOLDER.findall(template)))
