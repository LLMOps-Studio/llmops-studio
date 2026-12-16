import yaml
from fastapi.testclient import TestClient
from studio_client import StudioTestClient

from llmops_studio.demo import DemoData, DemoSeeder


class TestDemoSeeder:
    def test_seeds_through_the_api_and_can_run_again(self, tmp_path):
        with StudioTestClient.admin(tmp_path) as (admin, _):
            data = DemoData.model_validate(yaml.safe_load(DemoSeeder.DATA.read_text()))
            seeder = DemoSeeder(TestClient(admin.app), "a-long-password-1", data)
            seeder.sign_in(StudioTestClient.ADMIN, StudioTestClient.ADMIN_PASSWORD)

            first = seeder.seed()
            second = seeder.seed()

            assert "support/refund-bot@v2: created" in first
            assert all(line.endswith("exists") for line in second)
            # The team has more projects now: name the team's own one.
            versions = admin.get(
                "/api/v1/teams/support/agents/refund-bot/versions",
                params={"project": "support"},
            ).json()
            assert sorted(v["number"] for v in versions) == [1, 2]
            viewer = TestClient(admin.app)
            StudioTestClient.sign_in(viewer, "vic", "a-long-password-1")
            in_use = viewer.get("/api/v1/prompts/in-use").json()
            assert in_use[0]["name"] == "refund-answer"
            saved = viewer.get("/api/v1/prompts").json()
            assert [(p["name"], p["versions"]) for p in saved] == [("refund-answer", 2)]

    def test_seeds_the_stage3_personas(self, tmp_path):
        with StudioTestClient.admin(tmp_path) as (admin, _):
            data = DemoData.model_validate(yaml.safe_load(DemoSeeder.DATA.read_text()))
            seeder = DemoSeeder(TestClient(admin.app), "a-long-password-1", data)
            seeder.sign_in(StudioTestClient.ADMIN, StudioTestClient.ADMIN_PASSWORD)
            seeder.seed()

            ali = TestClient(admin.app)
            StudioTestClient.sign_in(ali, "ali", "a-long-password-1")
            projects = {
                p["slug"]: p["member"] for p in ali.get("/api/v1/projects").json()
            }
            # In the team, in no project: the names only.
            assert projects["refund-assistant"] is False
            assert projects["ticket-triage"] is False
            assert "it-helpdesk-qa" not in projects
            burak = TestClient(admin.app)
            StudioTestClient.sign_in(burak, "burak", "a-long-password-1")
            roles = burak.get("/api/v1/me").json()["project_roles"]
            assert roles == {"it-helpdesk-qa": "engineer"}

    def test_with_model_sets_every_version_model(self):
        data = DemoData.model_validate(yaml.safe_load(DemoSeeder.DATA.read_text()))

        changed = data.with_model("groq-llama-3.1-8b")

        specs = [spec for agent in changed.agents for spec in agent.versions]
        assert specs and all(spec["model"] == "groq-llama-3.1-8b" for spec in specs)
        assert data.agents[0].versions[0]["model"] == "llama3.2:3b"
