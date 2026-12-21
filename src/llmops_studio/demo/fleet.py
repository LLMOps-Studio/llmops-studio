"""A large demo fleet: many agents across the demo projects, each with one
version and a real gate run on the gateway's mock model (no model cost)."""

from typing import ClassVar

import httpx

from .models import DemoData


class FleetSeeder:
    """Adds ``size`` agents named ``fleet-001`` and up. The agents take the
    demo projects in turn; their types take turns between the suites that
    need no uploaded file. Each new version gets one gate; the studio queue
    runs the gates a few at a time."""

    TYPES: ClassVar[tuple[str, ...]] = ("chat", "extraction")
    PROMPT: ClassVar[dict[str, str]] = {
        "chat": "{question}",
        "extraction": "{text}",
    }

    def __init__(
        self, http: httpx.Client, data: DemoData, size: int, model: str
    ) -> None:
        self._http = http
        self._data = data
        self._size = size
        self._model = model

    def projects(self) -> list[tuple[str, str]]:
        """(team, project) of the demo projects, the team's own first."""
        return [(self._data.team.slug, self._data.team.slug)] + [
            (project.team, project.slug) for project in self._data.projects
        ]

    def seed(self) -> list[str]:
        projects = self.projects()
        log: list[str] = []
        for index in range(1, self._size + 1):
            team, project = projects[(index - 1) % len(projects)]
            agent_type = self.TYPES[(index - 1) % len(self.TYPES)]
            log.append(self._agent(team, project, f"fleet-{index:03d}", agent_type))
        return log

    def _agent(self, team: str, project: str, slug: str, agent_type: str) -> str:
        base = f"/api/v1/teams/{team}/agents"
        params = {"project": project}
        created = self._http.post(
            base,
            params=params,
            json={"slug": slug, "type": agent_type, "description": "Demo fleet"},
        )
        if created.status_code != 409:
            self._check(created)
        spec = {
            "model": self._model,
            "prompt": {"name": slug, "template": self.PROMPT[agent_type]},
        }
        version = self._check(
            self._http.post(f"{base}/{slug}/versions", params=params, json=spec)
        ).json()
        if not version["created"]:
            return f"{version['ref']}: exists"
        gate = self._check(
            self._http.post(
                f"{base}/{slug}/versions/{version['number']}/gates",
                params=params,
                json={"baseline": None},
            )
        ).json()
        return f"{version['ref']}: created, gate #{gate['id']} queued"

    @staticmethod
    def _check(response: httpx.Response) -> httpx.Response:
        if response.is_error:
            raise RuntimeError(
                f"{response.request.method} {response.request.url.path}: "
                f"{response.status_code} {response.text[:300]}"
            )
        return response
