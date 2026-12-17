import asyncio
import json
from typing import ClassVar

import httpx
import pytest

from llmops_studio.assets import MediaType, UploadStorage
from llmops_studio.client.errors import LabCallError
from llmops_studio.client.labs import LabClient
from llmops_studio.engine import (
    NodeRunStatus,
    RunStatus,
    Workflow,
    WorkflowExecutor,
    WorkflowNode,
)
from llmops_studio.nodes import StudioCatalog

REVIEW = {
    "status": "success",
    "review": "Fix the query.",
    "model": "m",
    "findings": [
        {
            "severity": "high",
            "agent": "security",
            "line": 4,
            "rule": "B608",
            "message": "SQL from a string.",
            "source": "bandit",
        }
    ],
    "steps": [],
}
EXTRACTION = {
    "status": "success",
    "extracted_data": {"a": 1},
    "model": "m",
    "latency_s": 0.1,
}
ANSWERS = {
    "/review": REVIEW,
    "/extract": EXTRACTION,
    "/probe/empty-input": {
        "model": "m",
        "n": 5,
        "refused": 4,
        "refusal_rate": 0.8,
        "ci_lower": 0.38,
        "ci_upper": 0.96,
        "samples": [],
    },
    "/chat": {"response": "Hi Elif.", "session_id": "studio", "recalled_facts": []},
    "/consistency": {
        "turn_results": [],
        "consistent_count": 3,
        "total_recall_turns": 4,
        "consistency_rate": 0.75,
        "consistency_rate_ci_lower": 0.3,
        "consistency_rate_ci_upper": 0.95,
    },
    "/run": {"outputs": ["a", "a"], "identical": 2, "latency_p50_s": 0.5, "model": "m"},
    "/evaluate": {
        "status": "success",
        "prompt_version": "v2",
        "model": "m",
        "results": {},
    },
    "/benchmark": {
        "status": "success",
        "best_run": "r1",
        "results": [{"run_name": "r1"}],
    },
    "/extract-document": {"filename": "x.pdf", "characters": 9, "text": "PDF text."},
}


class FakeLabs:
    """Answers lab requests like the lab APIs and records them."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.failing: set[str] = set()
        self.answers = {path: dict(answer) for path, answer in ANSWERS.items()}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host in self.failing:
            return httpx.Response(500, json={"detail": "Extraction failed: model down"})
        return httpx.Response(200, json=self.answers[request.url.path])

    def client(self) -> LabClient:
        urls = {lab: default for lab, (_, default) in LabClient.LABS.items()}
        return LabClient(urls, transport=httpx.MockTransport(self.handle))

    def body(self, index: int) -> dict:
        return json.loads(self.requests[index].content)


@pytest.fixture
def labs():
    return FakeLabs()


class LabRun:
    @staticmethod
    def run(labs: FakeLabs, node: WorkflowNode, uploads_dir: str = "uploads"):
        catalog = StudioCatalog.build(
            {"lab_client": labs.client(), "uploads_dir": uploads_dir}
        )
        workflow = Workflow(name="labs", nodes=[node], edges=[])
        return asyncio.run(WorkflowExecutor(catalog).execute(workflow))


class TestLabNodes(LabRun):
    def test_node_posts_its_config_to_the_lab(self, labs):
        result = self.run(
            labs,
            WorkflowNode(
                id="review",
                type="code_review",
                config={"code_snippet": "def f(): pass"},
            ),
        )

        assert result.status is RunStatus.SUCCEEDED
        request = labs.requests[0]
        assert str(request.url) == "http://review-lab:8000/review"
        assert labs.body(0) == {"code_snippet": "def f(): pass"}
        output = result.nodes["review"].outputs["result"]
        assert output.lab == "review"
        assert output.data["findings"][0]["source"] == "bandit"
        # Fields outside the typed model stay in the result.
        assert output.data["status"] == "success"

    def test_unset_optional_fields_are_not_sent(self, labs):
        self.run(
            labs,
            WorkflowNode(
                id="prompt", type="prompt_evaluate", config={"prompt_version": "v2"}
            ),
        )
        assert labs.body(0) == {"prompt_version": "v2"}

    def test_model_and_schema_fields_go_to_the_lab(self, labs):
        fields = [
            {"name": "order_id", "description": "e.g. ORD-1"},
            {"name": "urgency", "type": "enum", "enum_values": ["low", "high"]},
        ]
        self.run(
            labs,
            WorkflowNode(
                id="memory",
                type="memory_chat",
                config={"message": "hi", "model": "groq-qwen3.8-27b"},
            ),
        )
        self.run(
            labs,
            WorkflowNode(
                id="extract",
                type="schema_extract",
                config={"raw_text": "x", "schema_fields": fields},
            ),
        )

        assert labs.body(0)["model"] == "groq-qwen3.8-27b"
        sent = labs.body(1)["schema_fields"]
        assert sent[1]["type"] == "enum"
        assert sent[0]["required"] is True

    @pytest.mark.parametrize(
        ("node_type", "config", "url"),
        [
            (
                "prompt_run",
                {"template": "Q: {question}", "question": "hi"},
                "promptops-lab:8000/run",
            ),
            ("memory_consistency", {"model": "m"}, "memory-lab:8000/consistency"),
            (
                "schema_probe",
                {"inputs": ["no data here"]},
                "schema-lab:8000/probe/empty-input",
            ),
        ],
    )
    def test_new_lab_nodes_call_their_endpoint(self, labs, node_type, config, url):
        result = self.run(labs, WorkflowNode(id="n", type=node_type, config=config))

        assert result.status is RunStatus.SUCCEEDED
        assert str(labs.requests[0].url) == f"http://{url}"
        assert labs.body(0).items() >= config.items()

    def test_answer_outside_the_model_fails_the_node(self, labs):
        del labs.answers["/review"]["findings"]

        result = self.run(
            labs,
            WorkflowNode(id="review", type="code_review", config={"code_snippet": "x"}),
        )

        node = result.nodes["review"]
        assert node.status is NodeRunStatus.FAILED
        assert "does not fit ReviewReport: findings" in node.error.message

    def test_lab_error_fails_the_node_with_its_reason(self, labs):
        labs.failing.add("schema-lab")

        result = self.run(
            labs,
            WorkflowNode(id="extract", type="schema_extract", config={"raw_text": "x"}),
        )

        node = result.nodes["extract"]
        assert node.status is NodeRunStatus.FAILED
        assert "schema lab /extract: HTTP 500" in node.error.message

    def test_unreachable_lab_names_the_lab(self):
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        client = LabClient(
            {"memory": "http://memory-lab:8000"}, transport=httpx.MockTransport(refuse)
        )
        with pytest.raises(LabCallError, match="memory lab /chat: ConnectError"):
            asyncio.run(client.post("memory", "/chat", {}))

    def test_lab_nodes_are_in_the_catalog_with_forms(self):
        specs = {spec["type"]: spec for spec in StudioCatalog.build().describe()}
        for node_type in (
            "code_review",
            "schema_extract",
            "schema_probe",
            "memory_chat",
            "memory_consistency",
            "prompt_run",
            "prompt_evaluate",
            "rag_benchmark",
        ):
            assert specs[node_type]["category"] == "labs"
            assert specs[node_type]["outputs"][0]["type"] == "lab_result"
        rag = specs["rag_benchmark"]["config_schema"]
        assert set(rag["required"]) == {"test_queries", "models"}


class TestRagCorpus(LabRun):
    GRID: ClassVar[dict] = {
        "test_queries": ["What is the refund window?"],
        "models": ["m"],
    }

    def test_text_corpus_is_sent_as_raw_text(self, labs, tmp_path):
        sha = UploadStorage(tmp_path).put(b"Refunds take 30 days.", MediaType.TXT)

        result = self.run(
            labs,
            WorkflowNode(
                id="rag",
                type="rag_benchmark",
                config={**self.GRID, "corpus_sha256": sha, "judge_model": "judge:1b"},
            ),
            str(tmp_path),
        )

        assert result.status is RunStatus.SUCCEEDED
        assert [r.url.path for r in labs.requests] == ["/benchmark"]
        body = labs.body(0)
        assert body["raw_text"] == "Refunds take 30 days."
        assert body["judge_model"] == "judge:1b"
        assert "corpus_sha256" not in body

    def test_pdf_corpus_text_comes_from_the_lab(self, labs, tmp_path):
        sha = UploadStorage(tmp_path).put(b"%PDF-1.4 fake", MediaType.PDF)

        self.run(
            labs,
            WorkflowNode(
                id="rag",
                type="rag_benchmark",
                config={**self.GRID, "corpus_sha256": sha},
            ),
            str(tmp_path),
        )

        upload, benchmark = labs.requests
        assert upload.url.path == "/extract-document"
        assert b"%PDF-1.4 fake" in upload.content
        assert json.loads(benchmark.content)["raw_text"] == "PDF text."

    def test_missing_corpus_fails_the_node(self, labs, tmp_path):
        result = self.run(
            labs,
            WorkflowNode(
                id="rag",
                type="rag_benchmark",
                config={**self.GRID, "corpus_sha256": "a" * 64},
            ),
            str(tmp_path),
        )

        node = result.nodes["rag"]
        assert node.status is NodeRunStatus.FAILED
        assert "missing from the uploads" in node.error.message
        assert labs.requests == []

    @pytest.mark.parametrize(
        "source", [{}, {"raw_text": "doc", "corpus_sha256": "a" * 64}]
    )
    def test_one_document_source(self, source):
        catalog = StudioCatalog.build()
        with pytest.raises(ValueError, match="raw_text or corpus_sha256"):
            catalog.create("rag", "rag_benchmark", {**self.GRID, **source})
