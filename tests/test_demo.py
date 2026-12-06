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
            versions = admin.get(
                "/api/v1/teams/support/agents/refund-bot/versions"
            ).json()
            assert sorted(v["number"] for v in versions) == [1, 2]
            viewer = TestClient(admin.app)
            StudioTestClient.sign_in(viewer, "vic", "a-long-password-1")
            assert viewer.get("/api/v1/prompts").json()[0]["name"] == "refund-answer"
