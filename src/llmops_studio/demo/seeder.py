"""Loads the demo sample data through the studio API.

The seeder uses the same endpoints as the UI, so it also checks that they
work. It can run again: what exists stays as it is.

    python -m llmops_studio.demo

Settings: STUDIO_URL (default http://localhost:8000), STUDIO_ADMIN_USERNAME,
STUDIO_ADMIN_PASSWORD, STUDIO_DEMO_PASSWORD (the password of the demo
users; local demos only) and STUDIO_DEMO_MODEL (a gateway model name for
all demo versions, for example a Groq alias; default: the models in
demo.yaml). STUDIO_DEMO_FLEET (a number, default 0) adds that many fleet
agents with one gate each, on STUDIO_DEMO_FLEET_MODEL (default "mock", the
gateway's mock model).
"""

import os
import sys
from pathlib import Path
from typing import ClassVar

import httpx
import yaml

from llmops_studio.auth.models import Role

from .fleet import FleetSeeder
from .models import DemoData


class DemoSeeder:
    DATA: ClassVar[Path] = Path(__file__).parent / "data" / "demo.yaml"
    DEFAULT_PASSWORD: ClassVar[str] = "demo-password-1"

    def __init__(
        self,
        http: httpx.Client,
        password: str,
        data: DemoData,
        fleet: int = 0,
        fleet_model: str = "mock",
    ) -> None:
        self._http = http
        self._password = password
        self._data = data
        self._fleet = fleet
        self._fleet_model = fleet_model
        # The signed-in admin; it joins the team, else it cannot see the
        # team's project.
        self._admin: str | None = None

    @classmethod
    def from_env(cls) -> "DemoSeeder":
        http = httpx.Client(
            base_url=os.getenv("STUDIO_URL", "http://localhost:8000").rstrip("/"),
            timeout=30.0,
        )
        data = DemoData.model_validate(
            yaml.safe_load(cls.DATA.read_text(encoding="utf-8"))
        )
        if model := os.getenv("STUDIO_DEMO_MODEL"):
            data = data.with_model(model)
        password = os.getenv("STUDIO_DEMO_PASSWORD", cls.DEFAULT_PASSWORD)
        fleet = int(os.getenv("STUDIO_DEMO_FLEET", "0"))
        fleet_model = os.getenv("STUDIO_DEMO_FLEET_MODEL", "mock")
        return cls(http, password, data, fleet, fleet_model)

    def sign_in(self, username: str, password: str) -> None:
        response = self._http.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        )
        response.raise_for_status()
        self._admin = username
        self._http.headers["X-CSRF-Token"] = self._http.cookies["studio_csrf"]

    def seed(self) -> list[str]:
        """Creates what is missing; returns one line per step."""
        data, log = self._data, []
        team = f"/api/v1/teams/{data.team.slug}"
        # The team has more projects (Stage 3): name the team's own one.
        project = {"project": data.team.slug}
        log.append(
            self._create("/api/v1/teams", data.team.model_dump(), data.team.slug)
        )
        self._join(data.team.slug)
        for user in data.users:
            body = {
                "username": user.username,
                "display_name": user.display_name,
                "password": self._password,
            }
            log.append(self._create("/api/v1/users", body, user.username))
            self._check(
                self._http.put(
                    f"{team}/members/{user.username}", json={"role": user.role}
                )
            )
            if user.role != Role.LEAD:
                # A team lead leads every project of the team; the others
                # get the same role in the team's project.
                self._check(
                    self._http.put(
                        f"/api/v1/projects/{data.team.slug}/members/{user.username}",
                        json={"role": user.role.value},
                    )
                )
        for agent in data.agents:
            body = agent.model_dump(include={"slug", "type", "description", "on_call"})
            log.append(self._create(f"{team}/agents", body, agent.slug, params=project))
            for spec in agent.versions:
                version = self._check(
                    self._http.post(
                        f"{team}/agents/{agent.slug}/versions",
                        params=project,
                        json=spec,
                    )
                ).json()
                state = "created" if version["created"] else "exists"
                log.append(f"{version['ref']}: {state}")
                log.append(self._save_prompt(spec["prompt"]))
        log.extend(self._seed_teams())
        if self._fleet:
            log.extend(
                FleetSeeder(self._http, data, self._fleet, self._fleet_model).seed()
            )
        return log

    def _seed_teams(self) -> list[str]:
        """The Stage 3 data: more teams, team projects and personas."""
        data, log = self._data, []
        for team in data.teams:
            log.append(self._create("/api/v1/teams", team.model_dump(), team.slug))
            self._join(team.slug)
        for project in data.projects:
            log.append(
                self._create("/api/v1/projects", project.model_dump(), project.slug)
            )
        for persona in data.personas:
            body = {
                "username": persona.username,
                "display_name": persona.display_name,
                "password": self._password,
            }
            log.append(self._create("/api/v1/users", body, persona.username))
            self._check(
                self._http.put(
                    f"/api/v1/teams/{persona.team}/members/{persona.username}",
                    json={"role": persona.team_role.value},
                )
            )
            for project, role in persona.projects.items():
                self._check(
                    self._http.put(
                        f"/api/v1/projects/{project}/members/{persona.username}",
                        json={"role": role.value},
                    )
                )
        return log

    def _join(self, team: str) -> None:
        """The signed-in admin leads ``team``, else it cannot see the
        team's projects."""
        if self._admin is not None:
            self._check(
                self._http.put(
                    f"/api/v1/teams/{team}/members/{self._admin}",
                    json={"role": "lead"},
                )
            )

    def _save_prompt(self, prompt: dict) -> str:
        """The prompt of a version, also in the prompt store of the team's
        project (named like the team)."""
        text = {"system": prompt.get("system", ""), "template": prompt["template"]}
        project = {"project": self._data.team.slug}
        saved = self._check(self._http.get("/api/v1/prompts", params=project)).json()
        existing = next((p for p in saved if p["name"] == prompt["name"]), None)
        if existing is None:
            body = {"name": prompt["name"], **text}
            created = self._check(
                self._http.post("/api/v1/prompts", params=project, json=body)
            ).json()
            return f"prompt {prompt['name']}@{created['latest']['number']}: created"
        version = self._check(
            self._http.post(f"/api/v1/prompts/{existing['id']}/versions", json=text)
        ).json()
        state = "created" if version["created"] else "exists"
        return f"prompt {prompt['name']}@{version['number']}: {state}"

    def _create(
        self, path: str, body: dict, name: str, params: dict | None = None
    ) -> str:
        response = self._http.post(path, params=params, json=body)
        if response.status_code == 409:
            return f"{name}: exists"
        self._check(response)
        return f"{name}: created"

    @staticmethod
    def _check(response: httpx.Response) -> httpx.Response:
        if response.is_error:
            raise RuntimeError(
                f"{response.request.method} {response.request.url.path}: "
                f"{response.status_code} {response.text[:300]}"
            )
        return response

    @classmethod
    def main(cls) -> int:
        username = os.getenv("STUDIO_ADMIN_USERNAME")
        password = os.getenv("STUDIO_ADMIN_PASSWORD")
        if not (username and password):
            print(
                "set STUDIO_ADMIN_USERNAME and STUDIO_ADMIN_PASSWORD", file=sys.stderr
            )
            return 2
        seeder = cls.from_env()
        try:
            seeder.sign_in(username, password)
            for line in seeder.seed():
                print(line)
        except (httpx.HTTPError, RuntimeError) as exc:
            print(f"demo data failed: {exc}", file=sys.stderr)
            return 1
        return 0
