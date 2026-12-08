import asyncio
import json

import httpx
import pytest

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


class FakeLabs:
    """Answers lab requests like the lab APIs and records them."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "schema-lab":
            return httpx.Response(500, json={"detail": "Extraction failed: model down"})
        body = json.loads(request.content)
        return httpx.Response(200, json={"status": "success", "echo": body})

    def client(self) -> LabClient:
        urls = {lab: default for lab, (_, default) in LabClient.LABS.items()}
        return LabClient(urls, transport=httpx.MockTransport(self.handle))


@pytest.fixture
def labs():
    return FakeLabs()


class TestLabNodes:
    def run(self, labs: FakeLabs, node: WorkflowNode):
        catalog = StudioCatalog.build({"lab_client": labs.client()})
        workflow = Workflow(name="labs", nodes=[node], edges=[])
        return asyncio.run(WorkflowExecutor(catalog).execute(workflow))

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
        assert json.loads(request.content) == {"code_snippet": "def f(): pass"}
        output = result.nodes["review"].outputs["result"]
        assert output.lab == "review" and output.data["status"] == "success"

    def test_unset_optional_fields_are_not_sent(self, labs):
        self.run(
            labs,
            WorkflowNode(
                id="prompt", type="prompt_evaluate", config={"prompt_version": "v2"}
            ),
        )
        assert json.loads(labs.requests[0].content) == {"prompt_version": "v2"}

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

        assert json.loads(labs.requests[0].content)["model"] == "groq-qwen3.8-27b"
        sent = json.loads(labs.requests[1].content)["schema_fields"]
        assert sent[1]["type"] == "enum"
        assert sent[0]["required"] is True

    def test_lab_error_fails_the_node_with_its_reason(self, labs):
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
            "memory_chat",
            "prompt_evaluate",
            "rag_benchmark",
        ):
            assert specs[node_type]["category"] == "labs"
            assert specs[node_type]["outputs"][0]["type"] == "lab_result"
        rag = specs["rag_benchmark"]["config_schema"]
        assert set(rag["required"]) == {"raw_text", "test_queries", "models"}
