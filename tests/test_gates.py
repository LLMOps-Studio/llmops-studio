from pathlib import Path

import pytest
from gate_setup import AGENT, GateStudio

from llmops_studio.agents import VersionSpec
from llmops_studio.engine import WorkflowValidator
from llmops_studio.gates import Suite, SuiteCompiler, SuiteStore
from llmops_studio.nodes import StudioCatalog


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class TestGateSummary:
    def test_finished_gate_keeps_its_figures(self, gates):
        result = gates.gate(gates.version("good"))
        summary = result["summary"]

        rates = {rate["name"]: rate for rate in summary["rates"]}
        assert {"json_valid", "match"} <= set(rates)
        match = rates["match"]
        assert match["k"] == match["n"] > 0
        assert match["lower"] <= match["proportion"] <= match["upper"]
        assert summary["latency"]["p50"] <= summary["latency"]["p95"]
        assert {check["verdict"] for check in summary["checks"]} == {"PASS"}

    def test_baseline_branch_is_not_counted_as_the_candidate(self, gates):
        good = gates.version("good")
        gates.gate(good)
        gates.promote(good)
        summary = gates.gate(gates.version("bad"))["summary"]

        names = [rate["name"] for rate in summary["rates"]]
        assert names.count("match") == 1
        checks = {check["name"]: check["verdict"] for check in summary["checks"]}
        assert checks["match"] == "FAIL"
        assert checks["vs_baseline:match"] == "FAIL"

    def test_gate_that_stopped_has_no_summary(self, gates):
        result = gates.gate(gates.version("down"))
        assert result["verdict"] == "ERROR"
        assert result["summary"] is None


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

        assert store.names() == ["chat", "code", "extraction", "rag"]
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
