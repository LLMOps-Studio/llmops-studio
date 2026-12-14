"""retrieve -> generate -> faithfulness: RAG steps as separate nodes."""

import asyncio
import json

import httpx

from llmops_studio.assets import MediaType, UploadStorage
from llmops_studio.client.labs import LabClient
from llmops_studio.client.models import ChatReply
from llmops_studio.engine import (
    RunStatus,
    Workflow,
    WorkflowEdge,
    WorkflowExecutor,
    WorkflowNode,
)
from llmops_studio.nodes import StudioCatalog
from llmops_studio.runs.models import NodeRunRecord
from llmops_studio.runs.usage import UsageMeter

ROWS = [
    {"question": "How long do refunds take?", "answer": "14 days"},
    {"question": "Who pays return shipping?", "answer": "the shop"},
]


class RetrieveLab:
    def __init__(self) -> None:
        self.bodies: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        results = [
            {"query": q, "chunks": [f"chunk for {q}", "second"]}
            for q in body["queries"]
        ]
        return httpx.Response(200, json={"collection": "kb_x", "results": results})

    def client(self) -> LabClient:
        urls = {lab: default for lab, (_, default) in LabClient.LABS.items()}
        return LabClient(urls, transport=httpx.MockTransport(self.handle))


class AnswerAndJudge:
    """The model answers; the judge says yes only for the refund answer."""

    def __init__(self) -> None:
        self.judge_prompts: list[str] = []

    async def chat(self, model, messages, temperature, max_tokens) -> ChatReply:
        text = messages[-1].content
        if model == "judge":
            self.judge_prompts.append(text)
            verdict = "Yes." if "14 days" in text else "no"
            return ChatReply(
                output=verdict, latency_s=0.1, prompt_tokens=50, completion_tokens=1
            )
        answer = "14 days" if "refunds" in text else "the customer"
        return ChatReply(
            output=answer, latency_s=0.2, prompt_tokens=30, completion_tokens=3
        )


def edge(source: str, target: str) -> WorkflowEdge:
    source_node, source_port = source.split(".")
    target_node, target_port = target.split(".")
    return WorkflowEdge(
        source=source_node,
        source_port=source_port,
        target=target_node,
        target_port=target_port,
    )


class TestRagPipeline:
    def run(self, tmp_path, lab: RetrieveLab, chat: AnswerAndJudge):
        sha = UploadStorage(tmp_path).put(b"Refunds take 14 days.", MediaType.TXT)
        (tmp_path / "qa.jsonl").write_text("\n".join(json.dumps(row) for row in ROWS))
        catalog = StudioCatalog.build(
            {
                "lab_client": lab.client(),
                "chat_client": chat,
                "uploads_dir": str(tmp_path),
                "datasets_dir": str(tmp_path),
            }
        )
        workflow = Workflow(
            name="rag",
            nodes=[
                WorkflowNode(
                    id="data",
                    type="dataset_loader",
                    config={
                        "path": "qa.jsonl",
                        "fields": ["question"],
                        "expected_field": "answer",
                    },
                ),
                WorkflowNode(
                    id="retrieve",
                    type="retrieve",
                    config={
                        "corpus_sha256": sha,
                        "chunk_size": 200,
                        "chunk_overlap": 20,
                        "top_k": 2,
                    },
                ),
                WorkflowNode(id="model", type="model_ref", config={"alias": "m"}),
                WorkflowNode(
                    id="prompt",
                    type="prompt_template",
                    config={
                        "name": "rag",
                        "template": "Context: {context}\nQuestion: {question}",
                    },
                ),
                WorkflowNode(id="generate", type="generate", config={}),
                WorkflowNode(
                    id="faithful", type="faithfulness", config={"judge_model": "judge"}
                ),
            ],
            edges=[
                edge("data.dataset", "retrieve.dataset"),
                edge("retrieve.dataset", "generate.dataset"),
                edge("model.model", "generate.model"),
                edge("prompt.prompt", "generate.prompt"),
                edge("generate.predictions", "faithful.predictions"),
                edge("retrieve.dataset", "faithful.dataset"),
            ],
        )
        return asyncio.run(WorkflowExecutor(catalog).execute(workflow))

    def test_retrieved_context_reaches_the_answer_and_the_judge(self, tmp_path):
        lab, chat = RetrieveLab(), AnswerAndJudge()

        result = self.run(tmp_path, lab, chat)

        assert result.status is RunStatus.SUCCEEDED, result
        (body,) = lab.bodies
        assert body["raw_text"] == "Refunds take 14 days."
        assert body["queries"] == [row["question"] for row in ROWS]
        assert (body["top_k"], body["chunk_size"], body["chunk_overlap"]) == (
            2,
            200,
            20,
        )
        assert all("chunk for" in prompt for prompt in chat.judge_prompts)
        rate = result.nodes["faithful"].outputs["rate"]
        assert (rate.k, rate.n) == (1, 2)

    def test_judge_tokens_are_counted_apart_from_the_model(self, tmp_path):
        result = self.run(tmp_path, RetrieveLab(), AnswerAndJudge())

        nodes = [
            NodeRunRecord(
                node_id=node_id,
                node_type="x",
                status=node.status,
                attempts=1,
                started_at=None,
                finished_at=None,
                duration_s=None,
                outputs={
                    k: v.model_dump(mode="json")
                    for k, v in (node.outputs or {}).items()
                },
                error_type=None,
                error_message=None,
            )
            for node_id, node in result.nodes.items()
        ]
        usage = {m.model: m for m in UsageMeter().count(nodes).models}

        assert (usage["judge"].calls, usage["judge"].prompt_tokens) == (2, 100)
        assert (usage["m"].calls, usage["m"].completion_tokens) == (2, 6)

    def test_missing_query_field_fails_before_the_lab_call(self, tmp_path):
        lab = RetrieveLab()
        sha = UploadStorage(tmp_path).put(b"text", MediaType.TXT)
        (tmp_path / "q.jsonl").write_text(json.dumps({"q": "x"}))
        catalog = StudioCatalog.build(
            {
                "lab_client": lab.client(),
                "uploads_dir": str(tmp_path),
                "datasets_dir": str(tmp_path),
            }
        )
        workflow = Workflow(
            name="bad",
            nodes=[
                WorkflowNode(
                    id="data",
                    type="dataset_loader",
                    config={"path": "q.jsonl", "fields": ["q"]},
                ),
                WorkflowNode(
                    id="retrieve", type="retrieve", config={"corpus_sha256": sha}
                ),
            ],
            edges=[edge("data.dataset", "retrieve.dataset")],
        )

        result = asyncio.run(WorkflowExecutor(catalog).execute(workflow))

        assert result.status is RunStatus.FAILED
        assert "no field 'question'" in result.nodes["retrieve"].error.message
        assert lab.bodies == []
