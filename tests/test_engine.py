import asyncio
import time

import pytest
from engine_fakes import FakeCatalog, FlakyNode, RecordingObserver, SourceNode

from llmops_studio.engine import (
    DuplicateNodeTypeError,
    NodeRunStatus,
    RunStatus,
    Workflow,
    WorkflowEdge,
    WorkflowExecutor,
    WorkflowFile,
    WorkflowNode,
    WorkflowValidationError,
    WorkflowValidator,
)


class WorkflowBuilder:
    @staticmethod
    def build(nodes: list[tuple[str, str]], edges: list[str], **configs) -> Workflow:
        """``edges`` items look like "source.port->target.port"."""
        parsed = []
        for edge in edges:
            source, target = edge.split("->")
            source_node, source_port = source.split(".")
            target_node, target_port = target.split(".")
            parsed.append(
                WorkflowEdge(
                    source=source_node,
                    source_port=source_port,
                    target=target_node,
                    target_port=target_port,
                )
            )
        return Workflow(
            name="test",
            nodes=[
                WorkflowNode(
                    id=node_id, type=node_type, config=configs.get(node_id, {})
                )
                for node_id, node_type in nodes
            ],
            edges=parsed,
        )


class TestExecution:
    def test_data_moves_on_edges(self):
        workflow = WorkflowBuilder.build(
            [("src", "source"), ("up", "upper"), ("count", "count")],
            ["src.dataset->up.dataset", "up.predictions->count.predictions"],
            src={"rows": ["a", "b", "c"]},
        )
        result = asyncio.run(WorkflowExecutor(FakeCatalog.build()).execute(workflow))

        assert result.status is RunStatus.SUCCEEDED
        assert result.nodes["up"].outputs == {"predictions": ["A", "B", "C"]}
        assert result.nodes["count"].outputs == {"scores": {"n": 3}}

    def test_independent_branches_run_at_the_same_time(self):
        workflow = WorkflowBuilder.build(
            [("left", "source"), ("right", "source")],
            [],
            left={"delay_s": 0.2},
            right={"delay_s": 0.2},
        )
        started = time.perf_counter()
        asyncio.run(WorkflowExecutor(FakeCatalog.build()).execute(workflow))

        assert time.perf_counter() - started < 0.35

    def test_failure_skips_downstream_and_keeps_other_results(self):
        workflow = WorkflowBuilder.build(
            [
                ("src", "source"),
                ("bad", "broken"),
                ("after_bad", "count"),
                ("good", "upper"),
            ],
            [
                "src.dataset->bad.dataset",
                "bad.predictions->after_bad.predictions",
                "src.dataset->good.dataset",
            ],
        )
        result = asyncio.run(WorkflowExecutor(FakeCatalog.build()).execute(workflow))

        assert result.status is RunStatus.FAILED
        assert result.nodes["bad"].status is NodeRunStatus.FAILED
        assert result.nodes["bad"].error.type == "RuntimeError"
        assert result.nodes["bad"].error.message == "model is down"
        assert result.nodes["after_bad"].status is NodeRunStatus.SKIPPED
        assert result.nodes["good"].status is NodeRunStatus.SUCCEEDED
        assert result.nodes["good"].outputs == {"predictions": ["A", "B"]}

    def test_retry_after_a_failed_attempt(self):
        FlakyNode.calls = 0
        workflow = WorkflowBuilder.build([("flaky", "flaky")], [])
        result = asyncio.run(WorkflowExecutor(FakeCatalog.build()).execute(workflow))

        assert result.nodes["flaky"].status is NodeRunStatus.SUCCEEDED
        assert result.nodes["flaky"].attempts == 2
        assert result.nodes["flaky"].error is None

    def test_timeout_fails_the_node(self):
        workflow = WorkflowBuilder.build([("slow", "slow")], [])
        result = asyncio.run(WorkflowExecutor(FakeCatalog.build()).execute(workflow))

        assert result.nodes["slow"].status is NodeRunStatus.FAILED
        assert result.nodes["slow"].error.type == "Timeout"

    def test_outputs_must_match_the_spec(self):
        workflow = WorkflowBuilder.build([("wrong", "wrong_output")], [])
        result = asyncio.run(WorkflowExecutor(FakeCatalog.build()).execute(workflow))

        assert result.nodes["wrong"].status is NodeRunStatus.FAILED
        assert result.nodes["wrong"].error.type == "NodeOutputError"

    def test_optional_input_may_stay_unconnected(self):
        workflow = WorkflowBuilder.build([("report", "optional_input")], [])
        result = asyncio.run(WorkflowExecutor(FakeCatalog.build()).execute(workflow))

        assert result.nodes["report"].outputs == {"report": False}

    def test_multiple_input_gets_a_list_in_edge_order(self):
        workflow = WorkflowBuilder.build(
            [
                ("a", "source"),
                ("b", "source"),
                ("up_a", "upper"),
                ("up_b", "upper"),
                ("count_a", "count"),
                ("count_b", "count"),
                ("all", "collect"),
            ],
            [
                "a.dataset->up_a.dataset",
                "b.dataset->up_b.dataset",
                "up_a.predictions->count_a.predictions",
                "up_b.predictions->count_b.predictions",
                "count_b.scores->all.scores",
                "count_a.scores->all.scores",
            ],
            a={"rows": ["x"]},
            b={"rows": ["x", "y", "z"]},
        )
        result = asyncio.run(WorkflowExecutor(FakeCatalog.build()).execute(workflow))

        assert result.nodes["all"].outputs == {"report": [3, 1]}

    def test_invalid_workflow_does_not_start(self):
        workflow = WorkflowBuilder.build([("up", "upper")], [])
        observer = RecordingObserver()
        with pytest.raises(WorkflowValidationError):
            asyncio.run(
                WorkflowExecutor(FakeCatalog.build(), observer).execute(workflow)
            )
        assert observer.events == []

    def test_events_frame_the_run(self):
        workflow = WorkflowBuilder.build(
            [("src", "source"), ("up", "upper")], ["src.dataset->up.dataset"]
        )
        observer = RecordingObserver()
        result = asyncio.run(
            WorkflowExecutor(FakeCatalog.build(), observer).execute(
                workflow, run_id="r1"
            )
        )

        kinds = [(event.kind, event.node_id) for event in observer.events]
        assert kinds == [
            ("run_started", None),
            ("node_started", "src"),
            ("node_finished", "src"),
            ("node_started", "up"),
            ("node_finished", "up"),
            ("run_finished", None),
        ]
        assert {event.run_id for event in observer.events} == {"r1"}
        assert result.run_id == "r1"


class TestValidation:
    def codes(self, workflow: Workflow) -> set[str]:
        issues = WorkflowValidator(FakeCatalog.build()).validate(workflow)
        return {issue.code for issue in issues}

    def test_valid_workflow_has_no_issues(self):
        workflow = WorkflowBuilder.build(
            [("src", "source"), ("up", "upper")], ["src.dataset->up.dataset"]
        )
        assert self.codes(workflow) == set()

    def test_type_mismatch(self):
        workflow = WorkflowBuilder.build(
            [("src", "source"), ("count", "count")],
            ["src.dataset->count.predictions"],
        )
        assert "type_mismatch" in self.codes(workflow)

    def test_missing_required_input(self):
        workflow = WorkflowBuilder.build([("up", "upper")], [])
        assert self.codes(workflow) == {"missing_input"}

    def test_two_edges_into_one_input(self):
        workflow = WorkflowBuilder.build(
            [("a", "source"), ("b", "source"), ("up", "upper")],
            ["a.dataset->up.dataset", "b.dataset->up.dataset"],
        )
        assert self.codes(workflow) == {"multiple_edges"}

    def test_unknown_type_port_and_node(self):
        workflow = WorkflowBuilder.build(
            [("x", "does_not_exist"), ("src", "source"), ("up", "upper")],
            ["src.nope->up.dataset", "ghost.dataset->up.dataset"],
        )
        assert {"unknown_type", "unknown_port", "unknown_node"} <= self.codes(workflow)

    def test_invalid_config(self):
        workflow = WorkflowBuilder.build(
            [("src", "source")], [], src={"rows": "not a list", "typo": 1}
        )
        issues = WorkflowValidator(FakeCatalog.build()).validate(workflow)

        assert {issue.code for issue in issues} == {"invalid_config"}
        assert len(issues) == 2
        assert all(issue.node == "src" for issue in issues)

    def test_duplicate_node_id(self):
        workflow = WorkflowBuilder.build([("src", "source"), ("src", "source")], [])
        assert "duplicate_node" in self.codes(workflow)

    def test_cycle(self):
        workflow = WorkflowBuilder.build(
            [("a", "upper"), ("b", "count")],
            ["a.predictions->b.predictions"],
        )
        workflow.edges.append(
            WorkflowEdge(
                source="b", source_port="scores", target="a", target_port="dataset"
            )
        )
        assert "cycle" in self.codes(workflow)


class TestCatalogAndFile:
    def test_describe_has_ports_and_config_schema(self):
        described = {item["type"]: item for item in FakeCatalog.build().describe()}

        source = described["source"]
        assert source["outputs"] == [
            {
                "name": "dataset",
                "type": "dataset",
                "required": True,
                "multiple": False,
                "description": "",
            }
        ]
        assert source["config_schema"]["properties"]["delay_s"]["type"] == "number"

    def test_a_type_registers_once(self):
        catalog = FakeCatalog.build()
        with pytest.raises(DuplicateNodeTypeError):
            catalog.register(SourceNode)

    def test_yaml_round_trip(self):
        workflow = WorkflowBuilder.build(
            [("src", "source"), ("up", "upper")],
            ["src.dataset->up.dataset"],
            src={"rows": ["ğ", "ş"]},
        )
        assert WorkflowFile.loads(WorkflowFile.dumps(workflow)) == workflow
