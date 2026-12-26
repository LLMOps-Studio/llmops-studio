import asyncio

import pytest
from evenbeam_sdk.stats.gate_models import Verdict
from node_fakes import FakeChatClient, GateWorkflow, TicketDataset
from pydantic import ValidationError

from evenbeam.engine import (
    NodeRunStatus,
    RunContext,
    RunStatus,
    Workflow,
    WorkflowExecutor,
    WorkflowNode,
)
from evenbeam.nodes import StudioCatalog
from evenbeam.nodes.decide import GateNode
from evenbeam.nodes.payloads import Rate
from evenbeam.nodes.sources import (
    DatasetLoaderConfig,
    DatasetLoaderNode,
    PromptTemplateConfig,
)

CONTEXT = RunContext(run_id="r1", workflow="test")


@pytest.fixture
def setup(tmp_path):
    truth = TicketDataset.write(tmp_path)
    client = FakeChatClient(truth)
    catalog = StudioCatalog.build(
        {"chat_client": client, "datasets_dir": str(tmp_path)}
    )
    return catalog, client, tmp_path


class TestReleaseGate:
    def test_good_model_passes(self, setup):
        catalog, client, _ = setup
        result = asyncio.run(
            WorkflowExecutor(catalog).execute(GateWorkflow.build(candidate="good"))
        )

        assert result.status is RunStatus.SUCCEEDED, {
            node: r.error for node, r in result.nodes.items() if r.error
        }
        verdict = result.nodes["gate"].outputs["verdict"]
        assert verdict.verdict is Verdict.PASS
        assert verdict.exit_code == 0
        assert {check.name for check in verdict.checks} == {
            "schema_valid",
            "match",
            "determinism",
            "latency_p95",
        }
        assert client.calls == TicketDataset.SIZE * 2  # two reruns
        report = result.nodes["report"].outputs["report"]
        assert report.markdown.startswith("## Release gate: PASS")
        assert report.data["run_id"] == result.run_id

    def test_candidate_worse_than_baseline_fails(self, setup):
        catalog, _, _ = setup
        workflow = GateWorkflow.build(candidate="bad", baseline="good")
        # Low rate thresholds: only the paired comparison can fail the gate.
        # (match is 26/40 here, lower Wilson bound about 0.49.)
        workflow.node("gate").config["rates"] = {
            "schema_valid": 0.4,
            "match": 0.4,
            "determinism": 0.4,
        }
        result = asyncio.run(WorkflowExecutor(catalog).execute(workflow))

        verdict = result.nodes["gate"].outputs["verdict"]
        assert verdict.verdict is Verdict.FAIL
        paired = next(c for c in verdict.checks if c.name == "vs_baseline:match")
        assert paired.verdict is Verdict.FAIL
        assert paired.details["direction"] == "worse"
        # 14 of 40 items (index % 3 == 0) flip from right to wrong.
        assert paired.details["baseline_only"] == 14
        assert paired.details["candidate_only"] == 0
        rate_checks = [c for c in verdict.checks if c.kind == "rate"]
        assert all(c.verdict is Verdict.PASS for c in rate_checks)

    def test_unreachable_model_fails_generate_and_skips_the_rest(self, setup):
        catalog, _, _ = setup
        result = asyncio.run(
            WorkflowExecutor(catalog).execute(GateWorkflow.build(candidate="down"))
        )

        assert result.status is RunStatus.FAILED
        generate = result.nodes["cand_gen"]
        assert generate.status is NodeRunStatus.FAILED
        assert "all 80 calls failed" in generate.error.message
        assert result.nodes["gate"].status is NodeRunStatus.SKIPPED
        assert result.nodes["data"].status is NodeRunStatus.SUCCEEDED


class TestSources:
    def test_dataset_hash_is_stable_and_fields_exclude_id_and_label(self, setup):
        _, _, folder = setup
        config = DatasetLoaderConfig(path="tickets.jsonl", expected_field="label")
        node = DatasetLoaderNode("d", config, {"datasets_dir": str(folder)})

        first = asyncio.run(node.run({}, CONTEXT))["dataset"]
        second = asyncio.run(node.run({}, CONTEXT))["dataset"]

        assert first.content_hash == second.content_hash
        assert first.name == "tickets"
        assert first.items[1].fields == {"text": "ticket #1"}
        assert first.items[1].expected == "refund"

    def test_dataset_path_cannot_leave_the_folder(self, setup):
        _, _, folder = setup
        node = DatasetLoaderNode(
            "d",
            DatasetLoaderConfig(path="../../etc/passwd"),
            {"datasets_dir": str(folder)},
        )
        with pytest.raises(ValueError, match="outside the datasets folder"):
            asyncio.run(node.run({}, CONTEXT))

    @pytest.mark.parametrize("template", ["{0}", "{a.b}", "{x!r}", "{x:>3}", "{"])
    def test_prompt_template_takes_plain_names_only(self, template):
        with pytest.raises(ValidationError):
            PromptTemplateConfig(name="p", template=template)

    def test_missing_prompt_variable_fails_before_any_call(self, setup):
        catalog, client, _ = setup
        workflow = GateWorkflow.build(candidate="good")
        workflow.node("prompt").config["template"] = "Ticket: {subject}"
        result = asyncio.run(WorkflowExecutor(catalog).execute(workflow))

        assert result.nodes["cand_gen"].error.type == "ValueError"
        assert "subject" in result.nodes["cand_gen"].error.message
        assert client.calls == 0


class TestGate:
    def rate(self, name: str) -> Rate:
        return Rate(
            name=name, k=40, n=40, proportion=1, lower=0.9, upper=1, confidence=0.95
        )

    def test_rate_without_threshold_is_an_error(self):
        node = GateNode("g", GateNode.config_model(rates={"a": 0.9}))
        with pytest.raises(ValueError, match="without a threshold"):
            asyncio.run(node.run({"rates": [self.rate("a"), self.rate("b")]}, CONTEXT))

    def test_threshold_without_rate_is_an_error(self):
        node = GateNode("g", GateNode.config_model(rates={"a": 0.9, "c": 0.9}))
        with pytest.raises(ValueError, match="without a connected rate"):
            asyncio.run(node.run({"rates": [self.rate("a")]}, CONTEXT))

    def test_small_sample_is_not_enough_data(self):
        node = GateNode("g", GateNode.config_model(rates={"a": 0.5}))
        small = Rate(
            name="a", k=5, n=5, proportion=1, lower=0.57, upper=1, confidence=0.95
        )
        verdict = asyncio.run(node.run({"rates": [small]}, CONTEXT))["verdict"]

        assert verdict.verdict is Verdict.NOT_ENOUGH_DATA
        assert verdict.exit_code == 1


class TestCatalog:
    def test_release_and_lab_nodes_with_valid_schemas(self):
        described = StudioCatalog.build().describe()

        assert {node["type"] for node in described} == {
            "dataset_loader",
            "model_ref",
            "prompt_template",
            "generate",
            "schema_check",
            "match_scorer",
            "determinism_check",
            "latency_profile",
            "compare_paired",
            "gate",
            "report",
            "code_review",
            "schema_extract",
            "schema_probe",
            "memory_chat",
            "memory_consistency",
            "prompt_run",
            "prompt_evaluate",
            "rag_benchmark",
            "retrieve",
            "faithfulness",
            "code_review_set",
            "findings_scorer",
            "model_judge",
            "service_check",
            "schema_extract_set",
            "schema_probe_set",
            "memory_chat_set",
            "memory_consistency_check",
        }
        for node in described:
            assert node["config_schema"]["type"] == "object"

    def test_workflow_yaml_of_the_gate_validates(self):
        from evenbeam.engine import WorkflowFile, WorkflowValidator

        workflow = GateWorkflow.build(candidate="good", baseline="base")
        loaded: Workflow = WorkflowFile.loads(WorkflowFile.dumps(workflow))

        assert WorkflowValidator(StudioCatalog.build()).validate(loaded) == []
        assert isinstance(loaded.nodes[0], WorkflowNode)
