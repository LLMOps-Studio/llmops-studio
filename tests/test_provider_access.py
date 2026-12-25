"""S20: a provider open to some projects only; a refused run is audited."""

import pytest
from fastapi.testclient import TestClient
from studio_client import StudioTestClient

from evenbeam.system import ModelList

WORKFLOW = {
    "name": "ask",
    "nodes": [{"id": "m", "type": "model_ref", "config": {"alias": "groq-fast"}}],
    "edges": [],
}


class Platform:
    """Projects "hr" and "ops" of the admin; groq-fast runs on Groq."""

    def __init__(self, admin: TestClient, studio) -> None:
        self.admin = admin
        self.providers = studio.providers
        for slug in ("hr", "ops"):
            admin.post("/api/v1/projects", json={"slug": slug, "name": slug})
        studio.providers._providers = {"groq-fast": "groq", "llama3.2:3b": "ollama"}
        studio.providers._providers_at = float("inf")
        studio.system.models = self.models

    @staticmethod
    async def models() -> ModelList:
        return ModelList(models=["groq-fast", "llama3.2:3b"], reachable=True)

    def limit(self, projects: list[str] | None):
        return self.admin.put(
            "/api/v1/admin/provider-access/groq",
            json={"projects": projects, "reason": "Groq for HR only"},
        )

    def run(self, project: str) -> int:
        response = self.admin.post(
            "/api/v1/runs", params={"project": project}, json={"workflow": WORKFLOW}
        )
        return response.status_code


@pytest.fixture
def platform(tmp_path):
    with StudioTestClient.admin(tmp_path) as (admin, studio):
        yield Platform(admin, studio)


class TestProviderAccess:
    def test_every_project_uses_every_provider_by_default(self, platform):
        assert platform.admin.get("/api/v1/admin/provider-access").json() == []
        assert platform.run("ops") == 202

    def test_limited_provider_refuses_other_projects(self, platform):
        assert platform.limit(["hr"]).json() == [
            {"provider": "groq", "projects": ["hr"]}
        ]

        assert platform.run("hr") == 202
        assert platform.run("ops") == 403

    def test_change_and_refusal_are_audited(self, platform):
        platform.limit(["hr"])
        platform.run("ops")

        audit = {e["action"]: e for e in platform.admin.get("/api/v1/audit").json()}
        assert audit["provider.projects"]["reason"] == "Groq for HR only"
        assert audit["provider.denied"]["target"] == "project:ops"

    def test_null_opens_the_provider_again(self, platform):
        platform.limit([])
        assert platform.run("hr") == 403

        platform.limit(None)
        assert platform.run("hr") == 202

    def test_an_admin_chooses_from_the_names_of_all_projects(self, platform):
        names = platform.admin.get("/api/v1/admin/provider-projects").json()
        assert {"slug": "hr", "name": "hr", "team": None} in names
        assert {item["slug"] for item in names} >= {"hr", "ops"}

    def test_only_admin_changes_access(self, platform, tmp_path):
        platform.admin.post(
            "/api/v1/users", json={"username": "can", "password": "a-long-password-1"}
        )
        can = TestClient(platform.admin.app)
        StudioTestClient.sign_in(can, "can", "a-long-password-1")

        response = can.put("/api/v1/admin/provider-access/groq", json={"projects": []})
        assert response.status_code == 403
        assert can.get("/api/v1/admin/provider-projects").status_code == 403

    def test_model_list_of_a_project_has_only_its_providers(self, platform):
        platform.limit(["hr"])
        listed = platform.admin.get("/api/v1/models", params={"project": "ops"})
        assert listed.json()["models"] == ["llama3.2:3b"]
        listed = platform.admin.get("/api/v1/models", params={"project": "hr"})
        assert listed.json()["models"] == ["groq-fast", "llama3.2:3b"]
        assert len(platform.admin.get("/api/v1/models").json()["models"]) == 2

    def test_model_list_tells_where_each_model_runs(self, platform):
        platform.providers._local = {"groq": False}
        platform.providers._local_at = float("inf")
        body = platform.admin.get("/api/v1/models").json()
        assert body["details"] == [
            {"name": "groq-fast", "provider": "groq", "local": False},
            # The gateway report has no "ollama": not known, not a guess.
            {"name": "llama3.2:3b", "provider": "ollama", "local": None},
        ]
