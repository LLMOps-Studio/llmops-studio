import time

import pytest
from gate_setup import AGENT, GateStudio
from test_assets import Jsonl

from llmops_studio.gates import GateSettings, SuiteStore

SETTINGS = AGENT + "/gate-settings"


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        # The agent type is "extraction"; its suite in these tests is "tickets".
        setup.admin.put(SETTINGS, json={"suite": "tickets"})
        yield setup


class TestGateSettings:
    def upload(self, gates, content: bytes) -> dict:
        response = gates.admin.post(
            "/api/v1/assets",
            params={"project": "support"},
            data={"kind": "dataset", "name": "golden"},
            files={"file": ("set.jsonl", content)},
        )
        assert response.status_code == 201, response.text
        return response.json()

    def wait(self, gates, gate_id: int) -> dict:
        for _ in range(200):
            gate = gates.admin.get(f"/api/v1/gates/{gate_id}").json()
            if gate["verdict"] is not None:
                return gate
            time.sleep(0.05)
        raise AssertionError("the gate did not finish")

    def test_view_shows_the_suite_values(self, gates):
        view = gates.users["viewer"].get(SETTINGS).json()

        assert view["suite"] == "tickets@1"
        assert view["suite_rates"] == {"json_valid": 0.9, "match": 0.6}
        assert view["suite_p95_max_s"] == 5
        assert view["required_fields"] == ["text", "label"]
        assert view["dataset"] == "tickets.jsonl"

    @pytest.mark.parametrize(
        ("body", "message"),
        [
            ({"suite": "tickets", "rates": {"match": 0.5}}, "would loosen"),
            ({"suite": "tickets", "rates": {"determinism": 0.9}}, "no determinism"),
            ({"suite": "tickets", "rates": {"speed": 0.9}}, "not a rate check"),
            ({"suite": "tickets", "p95_max_s": 6}, "would loosen"),
            ({"suite": "tickets", "margin": 0.06}, "would loosen"),
        ],
    )
    def test_loosening_is_refused(self, gates, body, message):
        response = gates.users["lead"].put(SETTINGS, json=body)

        assert response.status_code == 422
        assert message in response.json()["error"]["message"]

    def test_stricter_margin_reaches_the_suite(self, gates):
        """S5: with margin 0.03 a drop of 4 points does not pass."""
        body = {"suite": "tickets", "margin": 0.03}
        view = gates.users["lead"].put(SETTINGS, json=body).json()

        assert view["settings"]["margin"] == 0.03
        assert view["suite_margin"] == 0.05
        suite = gates.studio.suites.load("tickets")
        resolved = SuiteStore.resolve(suite, GateSettings(margin=0.03), None)
        assert resolved.checks.vs_baseline.margin == 0.03

    def test_only_a_lead_sets_them(self, gates):
        body = {"suite": "tickets", "rates": {"match": 0.7}}
        assert gates.users["viewer"].put(SETTINGS, json=body).status_code == 403
        response = gates.users["lead"].put(SETTINGS, json=body)
        assert response.status_code == 200
        assert response.json()["settings"]["rates"] == {"match": 0.7}

    def test_dataset_without_suite_fields_is_refused(self, gates):
        asset = self.upload(gates, Jsonl.of([{"text": "no label"}]))
        version_id = self.version_id(gates, asset)

        response = gates.users["lead"].put(
            SETTINGS, json={"suite": "tickets", "dataset_version_id": version_id}
        )

        assert response.status_code == 422
        assert "no field label" in response.json()["error"]["message"]

    def test_gate_reads_the_uploaded_dataset_and_is_not_reused(self, gates):
        number = gates.version("good")
        first = gates.admin.post(f"{AGENT}/versions/{number}/gates", json={}).json()
        self.wait(gates, first["id"])
        asset = self.upload(gates, Jsonl.tickets(35))

        view = (
            gates.users["lead"]
            .put(
                SETTINGS,
                json={
                    "suite": "tickets",
                    "dataset_version_id": self.version_id(gates, asset),
                },
            )
            .json()
        )
        second = gates.admin.post(f"{AGENT}/versions/{number}/gates", json={}).json()

        assert view["dataset"] == "golden@1"
        assert second["reused"] is False
        assert second["suite_hash"] != first["suite_hash"]
        self.wait(gates, second["id"])
        run = gates.admin.get(f"/api/v1/runs/{second['run_id']}").json()
        dataset = next(node for node in run["nodes"] if node["node_id"] == "dataset")
        assert dataset["status"] == "succeeded"
        assert len(dataset["outputs"]["dataset"]["items"]) == 35

    @staticmethod
    def version_id(gates, asset: dict) -> int:
        return asset["latest"]["id"]
