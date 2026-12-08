import math

import pytest
from fastapi.testclient import TestClient
from gate_setup import AGENT, PASSWORD, GateStudio
from studio_client import StudioTestClient

from llmops_studio.observability import Histogram, ObservabilityService
from llmops_studio.system import RunCounts


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class TestDatasets:
    def test_lists_files_with_hash_and_suites(self, gates):
        datasets = gates.users["viewer"].get("/api/v1/datasets").json()
        tickets = next(d for d in datasets if d["path"] == "tickets.jsonl")
        assert tickets["suites"] == ["tickets@1"]
        assert tickets["expected_field"] == "label"
        assert tickets["fields"] == ["text"]
        assert tickets["items"] > 0 and len(tickets["sha256"]) == 64

    def test_sample_gives_the_first_rows(self, gates):
        sample = gates.admin.get(
            "/api/v1/datasets/sample", params={"path": "tickets.jsonl", "limit": 2}
        ).json()
        assert len(sample["rows"]) == 2
        assert sample["total"] >= 2

    @pytest.mark.parametrize(
        "path", ["../studio.db", "suites/tickets.yaml", "none.jsonl"]
    )
    def test_sample_refuses_paths_outside_the_datasets(self, gates, path):
        response = gates.admin.get("/api/v1/datasets/sample", params={"path": path})
        assert response.status_code == 404

    def test_needs_sign_in(self, gates):
        assert TestClient(gates.admin.app).get("/api/v1/datasets").status_code == 401


class TestPrompts:
    def test_versions_with_the_same_prompt_share_an_entry(self, gates):
        gates.version("good")
        gates.version("bad")
        prompts = gates.users["viewer"].get("/api/v1/prompts/in-use").json()
        assert len(prompts) == 1
        assert prompts[0]["name"] == "triage"
        assert prompts[0]["variables"] == ["text"]
        assert prompts[0]["used_by"] == ["support/triage@v2", "support/triage@v1"]

    def test_a_changed_text_under_the_same_version_is_a_new_entry(self, gates):
        gates.version("good")
        spec = {
            "model": "good",
            "prompt": {"name": "triage", "template": "Classify: {text} as {{json}}"},
        }
        gates.admin.post(AGENT + "/versions", json=spec)
        prompts = gates.admin.get("/api/v1/prompts/in-use").json()
        assert len(prompts) == 2
        assert {tuple(p["variables"]) for p in prompts} == {("text",)}

    def test_a_user_outside_the_team_sees_none(self, gates):
        gates.version("good")
        gates.admin.post(
            "/api/v1/users", json={"username": "outsider", "password": PASSWORD}
        )
        outsider = TestClient(gates.admin.app)
        StudioTestClient.sign_in(outsider, "outsider", PASSWORD)
        assert outsider.get("/api/v1/prompts/in-use").json() == []


METRICS = """
# HELP llm_request_seconds x
# TYPE llm_request_seconds histogram
llm_request_seconds_bucket{key="support/bot",model="llama",provider="ollama",status="200",le="0.5"} 50.0
llm_request_seconds_bucket{key="support/bot",model="llama",provider="ollama",status="200",le="1.0"} 90.0
llm_request_seconds_bucket{key="support/bot",model="llama",provider="ollama",status="200",le="2.0"} 100.0
llm_request_seconds_bucket{key="support/bot",model="llama",provider="ollama",status="200",le="+Inf"} 100.0
llm_request_seconds_count{key="support/bot",model="llama",provider="ollama",status="200"} 100.0
llm_request_seconds_sum{key="support/bot",model="llama",provider="ollama",status="200"} 60.0
# HELP llm_tokens_total x
# TYPE llm_tokens_total counter
llm_tokens_total{direction="in",key="support/bot",model="llama"} 1200.0
llm_tokens_total{direction="out",key="support/bot",model="llama"} 300.0
# HELP gateway_rejected_total x
# TYPE gateway_rejected_total counter
gateway_rejected_total{key="ci-runner",reason="rate_limit"} 3.0
"""


class TestObservability:
    def test_percentiles_tokens_and_rejections_from_the_metrics(self):
        report = ObservabilityService.parse(METRICS, RunCounts(waiting=0, running=1))
        row = report.rows[0]
        assert (row.key, row.model, row.n, row.tokens) == (
            "support/bot",
            "llama",
            100,
            1500,
        )
        assert row.p50_s == pytest.approx(0.5)
        assert row.p95_s == pytest.approx(1.5)
        assert report.totals.rejected == 3
        assert report.rejections[0].reason == "rate_limit"

    def test_without_a_gateway_the_report_says_so(self, gates):
        report = gates.users["viewer"].get("/api/v1/observability").json()
        assert report["reachable"] is False
        assert report["rows"] == []

    def test_histogram_quantile_in_the_last_bucket_is_its_lower_edge(self):
        histogram = Histogram()
        for bound, count in ((1.0, 1), (2.0, 1), (math.inf, 10)):
            histogram.add(bound, count)
        assert histogram.quantile(0.99) == 2.0
        assert Histogram().quantile(0.5) is None


def test_openapi_has_a_bearer_scheme_for_swagger(gates):
    schema = gates.admin.get("/openapi.json").json()
    assert schema["components"]["securitySchemes"]["apiKey"]["scheme"] == "bearer"
    assert {"apiKey": []} in schema["security"]
