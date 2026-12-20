import pytest
from fastapi.testclient import TestClient
from gate_setup import AGENT, GateStudio
from studio_client import StudioTestClient
from test_assets import Jsonl

DATASETS = AGENT + "/datasets"
SETTINGS = AGENT + "/gate-settings"


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        setup.admin.put(SETTINGS, json={"suite": "tickets"})
        yield setup


class TestAgentDatasets:
    def upload(self, gates, content: bytes, name: str = "golden") -> dict:
        response = gates.admin.post(
            "/api/v1/assets",
            params={"project": "support"},
            data={"kind": "dataset", "name": name, "suite": "tickets"},
            files={"file": ("set.jsonl", content)},
        )
        assert response.status_code == 201, response.text
        return response.json()

    def use(self, gates, asset: dict) -> None:
        response = gates.users["lead"].put(
            SETTINGS,
            json={"suite": "tickets", "dataset_version_id": asset["latest"]["id"]},
        )
        assert response.status_code == 200, response.text

    def test_without_gates_the_suite_file_is_current(self, gates):
        response = gates.users["viewer"].get(DATASETS)

        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["project"], body["suite"]) == ("support", "tickets")
        [use] = body["versions"]
        assert use["source"] == "suite"
        assert use["label"] == "tickets.jsonl"
        assert use["current"] is True
        assert use["gates"] == 0 and use["last_verdict"] is None

    def test_each_dataset_version_lists_its_gates(self, gates):
        number = gates.version("good")
        gates.gate(number)
        asset = self.upload(gates, Jsonl.tickets(35))
        self.use(gates, asset)
        gates.gate(number)
        gates.gate(gates.version("bad"))

        versions = gates.admin.get(DATASETS).json()["versions"]

        assert [(v["label"], v["current"], v["gates"]) for v in versions] == [
            ("golden@1", True, 2),
            ("tickets.jsonl", False, 1),
        ]
        uploaded = versions[0]
        assert uploaded["source"] == "uploaded"
        assert uploaded["asset_id"] == asset["id"] and uploaded["number"] == 1
        assert uploaded["rows"] == 35
        assert uploaded["sha256"] == asset["latest"]["sha256"]
        assert uploaded["last_verdict"] is not None
        assert uploaded["last_gate_id"] is not None

    def test_new_golden_set_copies_the_suite_dataset_and_is_used(self, gates):
        response = gates.users["lead"].post(DATASETS, json={"name": "triage-golden"})

        assert response.status_code == 201, response.text
        [use] = response.json()["versions"]
        assert use["label"] == "triage-golden@1"
        assert use["current"] is True
        settings = gates.admin.get(SETTINGS).json()
        assert settings["dataset"] == "triage-golden@1"
        asset = gates.admin.get(f"/api/v1/assets/{use['asset_id']}").json()
        assert asset["project"] == "support"

    def test_new_golden_set_needs_lead_and_a_free_name(self, gates):
        assert (
            gates.users["viewer"].post(DATASETS, json={"name": "x"}).status_code == 403
        )
        self.upload(gates, Jsonl.tickets(5), name="taken")

        response = gates.users["lead"].post(DATASETS, json={"name": "taken"})

        assert response.status_code == 409

    def test_another_team_gets_404(self, gates):
        gates.admin.post("/api/v1/teams", json={"slug": "ops", "name": "Ops"})
        gates.admin.post(
            "/api/v1/users", json={"username": "olga", "password": "a-long-password-1"}
        )
        gates.admin.put("/api/v1/teams/ops/members/olga", json={"role": "lead"})
        olga = TestClient(gates.admin.app)
        StudioTestClient.sign_in(olga, "olga", "a-long-password-1")

        assert olga.get(DATASETS).status_code == 404
        assert olga.post(DATASETS, json={"name": "x"}).status_code == 404
