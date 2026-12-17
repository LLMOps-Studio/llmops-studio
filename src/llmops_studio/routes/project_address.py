"""The project of a request on the agent addresses."""

from fastapi import Request

from llmops_studio.agents import RegistryService
from llmops_studio.auth import Authenticator


class ProjectAddress:
    """``?project=``, or for an old ``/teams/{team}/...`` address the team's
    project (or the team project that ``?project=`` names)."""

    def __init__(self, registry: RegistryService, authenticator: Authenticator) -> None:
        self._registry = registry
        self._auth = authenticator

    async def slug(self, request: Request, project: str | None) -> str | None:
        team = request.path_params.get("team")
        if team is None:
            return project
        principal = await self._auth.principal(request)
        return await self._registry.project_of_team(principal, team, project)
