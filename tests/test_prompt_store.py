import pytest
from gate_setup import GateStudio

PROMPTS = "/api/v1/prompts"


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class TestPromptStore:
    def create(self, client, template="Ticket: {text}"):
        return client.post(
            PROMPTS, json={"name": "triage", "template": template, "note": "first"}
        )

    def test_create_gives_version_1_with_variables(self, gates):
        response = self.create(gates.admin)

        assert response.status_code == 201, response.text
        prompt = response.json()
        assert prompt["latest"]["number"] == 1
        assert prompt["latest"]["variables"] == ["text"]
        assert prompt["project"] == "personal"

    def test_a_new_text_is_a_new_version_and_the_same_text_is_not(self, gates):
        prompt = self.create(gates.admin).json()
        versions = f"{PROMPTS}/{prompt['id']}/versions"

        changed = gates.admin.post(versions, json={"template": "T: {text}"}).json()
        same = gates.admin.post(versions, json={"template": "T: {text}"}).json()

        assert changed["created"] is True and changed["number"] == 2
        assert same["created"] is False and same["number"] == 2
        detail = gates.users["viewer"].get(f"{PROMPTS}/{prompt['id']}").json()
        assert [v["number"] for v in detail["history"]] == [2, 1]

    def test_a_bad_template_is_refused(self, gates):
        response = self.create(gates.admin, template="Ticket: {0}")

        assert response.status_code == 422
        assert "not valid" in response.json()["error"]["message"]

    def test_used_by_lists_versions_with_the_same_text(self, gates):
        prompt = self.create(gates.admin).json()
        gates.version("good")

        detail = gates.admin.get(f"{PROMPTS}/{prompt['id']}").json()

        assert detail["history"][0]["used_by"] == ["support/triage@v1"]

    def test_viewer_cannot_write(self, gates):
        assert self.create(gates.users["viewer"]).status_code == 403
