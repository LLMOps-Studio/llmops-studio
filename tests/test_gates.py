from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from node_fakes import FakeChatClient, TicketDataset
from studio_client import StudioTestClient

from llmops_studio.agents import VersionSpec
from llmops_studio.engine import WorkflowValidator
from llmops_studio.gates import Suite, SuiteCompiler, SuiteStore
from llmops_studio.nodes import StudioCatalog

PASSWORD = "a-long-password-1"
AGENT = "/api/v1/teams/support/agents/triage"
SUITE = """
name: tickets
version: "1"
dataset: {path: tickets.jsonl, expected_field: label, fields: [text]}
json_schema:
  type: object
  required: [label]
  properties: {label: {enum: [refund, no_refund]}}
scorer: {name: json_field, field: label}
checks:
  json_valid: {min_ci_lower: 0.9}
  match: {min_ci_lower: 0.6}
  latency: {p95_max_s: 5}
  vs_baseline: {alpha: 0.05}
"""


class GateStudio:
    """Team "support" with a lead and a viewer, agent "triage", fake models."""

    def __init__(self, admin: TestClient, studio, client: FakeChatClient) -> None:
        self.admin = admin
        self.studio = studio
        self.models = client
        self.users: dict[str, TestClient] = {}

    def add_user(self, username: str, role: str) -> TestClient:
        self.admin.post(
            "/api/v1/users", json={"username": username, "password": PASSWORD}
        )
        self.admin.put(f"/api/v1/teams/support/members/{username}", json={"role": role})
        user = TestClient(self.admin.app)
        StudioTestClient.sign_in(user, username, PASSWORD)
        self.users[username] = user
        return user

    def version(self, model: str) -> int:
        spec = {
            "model": model,
            "prompt": {"name": "triage", "template": "Ticket: {text}"},
        }
        return self.admin.post(AGENT + "/versions", json=spec).json()["number"]

    def gate(self, number: int, client: TestClient | None = None, **body) -> dict:
        response = (client or self.admin).post(
            f"{AGENT}/versions/{number}/gates", json={"suite": "tickets", **body}
        )
        assert response.status_code == 202, response.text
        self.admin.portal.call(self.studio.runs.wait_idle)
        return self.admin.get(f"/api/v1/gates/{response.json()['id']}").json() | {
            "reused": response.json()["reused"]
        }

    def promote(self, number: int) -> int:
        lead = self.users["lead"]
        lead.post(f"{AGENT}/versions/{number}/stage", json={"stage": "candidate"})
        return lead.post(
            f"{AGENT}/versions/{number}/stage", json={"stage": "production"}
        ).status_code


@pytest.fixture
def gates(tmp_path):
    truth = TicketDataset.write(tmp_path)
    (tmp_path / "suites").mkdir()
    (tmp_path / "suites" / "tickets.yaml").write_text(SUITE, encoding="utf-8")
    models = FakeChatClient(truth)
    catalog = StudioCatalog.build({"chat_client": models, "datasets_dir": tmp_path})
    with StudioTestClient.admin(
        tmp_path,
        catalog,
        datasets_dir=str(tmp_path),
        suites_dir=str(tmp_path / "suites"),
    ) as (admin, studio):
        admin.post("/api/v1/teams", json={"slug": "support", "name": "Support"})
        admin.post(
            "/api/v1/teams/support/agents",
            json={"slug": "triage", "type": "extraction"},
        )
        setup = GateStudio(admin, studio, models)
        setup.add_user("lead", "lead")
        setup.add_user("viewer", "viewer")
        yield setup


class TestGateRuns:
    def test_good_version_passes_and_can_go_to_production(self, gates):
        number = gates.version("good")
        result = gates.gate(number)

        assert result["verdict"] == "PASS"
        assert result["baseline"] is None  # no production version yet
        assert result["version"] == "support/triage@v1"
        assert gates.promote(number) == 200

    def test_regression_against_production_fails_and_blocks_promotion(self, gates):
        good = gates.version("good")
        assert gates.gate(good)["verdict"] == "PASS"
        assert gates.promote(good) == 200
        bad = gates.version("bad")
        result = gates.gate(bad)

        assert result["baseline"] == "support/triage@v1"
        assert result["verdict"] == "FAIL"
        assert gates.promote(bad) == 403

    def test_same_inputs_reuse_the_result_without_model_calls(self, gates):
        number = gates.version("good")
        first = gates.gate(number)
        calls = gates.models.calls

        again = gates.gate(number)
        assert again["reused"] is True
        assert again["id"] == first["id"]
        assert gates.models.calls == calls

        forced = gates.gate(number, force=True)
        assert forced["reused"] is False and forced["id"] != first["id"]
        assert gates.models.calls > calls

    def test_changed_data_is_not_reused(self, gates, tmp_path):
        number = gates.version("good")
        first = gates.gate(number)
        with (tmp_path / "tickets.jsonl").open("a", encoding="utf-8") as data:
            data.write('{"id": "extra", "text": "ticket #40", "label": "no_refund"}\n')
        gates.models.truth["ticket #40"] = "no_refund"

        second = gates.gate(number)
        assert second["reused"] is False
        assert second["suite_hash"] != first["suite_hash"]

    def test_broken_model_gives_error_and_blocks_promotion(self, gates):
        number = gates.version("down")
        assert gates.gate(number)["verdict"] == "ERROR"
        assert gates.promote(number) == 403

    def test_viewer_cannot_start_a_gate(self, gates):
        number = gates.version("good")
        response = gates.users["viewer"].post(
            f"{AGENT}/versions/{number}/gates", json={"suite": "tickets"}
        )
        assert response.status_code == 403
        assert (
            gates.users["viewer"].get(f"{AGENT}/versions/{number}/gates").json() == []
        )

    def test_unknown_suite_is_404(self, gates):
        number = gates.version("good")
        response = gates.admin.post(
            f"{AGENT}/versions/{number}/gates", json={"suite": "../etc/passwd"}
        )
        assert response.status_code == 404


class TestSuites:
    ROOT = Path(__file__).resolve().parent.parent

    def test_default_suites_compile_to_valid_workflows(self):
        store = SuiteStore(str(self.ROOT / "suites"), str(self.ROOT / "datasets"))
        catalog = StudioCatalog.build({"chat_client": None, "datasets_dir": "."})
        spec = VersionSpec(model="m", prompt={"name": "p", "template": "{text}"})

        assert store.names() == ["chat", "extraction", "rag"]
        for name in store.names():
            suite = store.load(name)
            for baseline in (spec, None):
                workflow = SuiteCompiler(suite).compile("t/a@v1", spec, baseline)
                assert WorkflowValidator(catalog).validate(workflow) == [], name

    def test_inconsistent_suite_is_rejected(self):
        with pytest.raises(ValueError, match="needs a scorer"):
            Suite.model_validate(
                {
                    "name": "x",
                    "dataset": {"path": "d.jsonl", "expected_field": "y"},
                    "checks": {"match": {"min_ci_lower": 0.5}},
                }
            )
