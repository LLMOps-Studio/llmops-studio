"""RAG steps as separate nodes: retrieve, then generate, then faithfulness.

retrieve puts the chunks of a corpus into each dataset item (RAG lab
``/retrieve``). generate answers with them. faithfulness asks a judge model
that the user picks if the context supports each answer.
"""

import asyncio
import hashlib
import json
from typing import Any

from pydantic import Field, model_validator

from llmops_studio.assets import MediaType, UploadStorage
from llmops_studio.client.gateway import GatewayChatClient
from llmops_studio.client.labs import LabClient
from llmops_studio.client.models import ChatMessage
from llmops_studio.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext

from .payloads import Dataset, DatasetItem, Prediction, Predictions, Scores
from .rates import RateBuilder


class CorpusReader:
    """The text of an uploaded corpus version: a TXT file as it is, the text
    of a PDF from the RAG lab's ``/extract-document``."""

    LAB = "rag"

    def __init__(self, uploads_dir: str, client: LabClient) -> None:
        self._storage = UploadStorage(uploads_dir)
        self._client = client

    async def text(self, sha: str) -> str:
        media_type = self._storage.media_type(sha, (MediaType.TXT, MediaType.PDF))
        content = self._storage.read(sha, media_type)
        if media_type is MediaType.TXT:
            return content.decode("utf-8")
        answer = await self._client.upload(
            self.LAB, "/extract-document", f"{sha[:12]}.pdf", content
        )
        return str(answer.get("text", ""))


class RetrieveConfig(NodeConfig):
    corpus_sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$", description="sha256 of an uploaded corpus version"
    )
    chunk_size: int = Field(default=300, ge=50, le=4000)
    chunk_overlap: int = Field(default=30, ge=0, le=1000)
    top_k: int = Field(default=2, ge=1, le=20)
    query_field: str = Field(
        default="question", description="The item field to search with"
    )
    context_field: str = Field(
        default="context", description="The item field that gets the chunks"
    )

    @model_validator(mode="after")
    def _overlap_less_than_size(self) -> "RetrieveConfig":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be less than chunk_size")
        return self


class RetrieveNode(Node):
    """Adds the nearest chunks of a corpus to each dataset item."""

    spec = NodeSpec(
        type="retrieve",
        title="Retrieve",
        category="labs",
        description="RAG lab: the top-k chunks of a corpus go into each item as its context.",
        inputs=[Port(name="dataset", type=PortType.DATASET)],
        outputs=[Port(name="dataset", type=PortType.DATASET)],
        timeout_s=900,
        lab="rag",
    )
    config_model = RetrieveConfig
    config: RetrieveConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        dataset: Dataset = inputs["dataset"]
        config = self.config
        missing = [
            item.id for item in dataset.items if config.query_field not in item.fields
        ]
        if missing:
            raise ValueError(
                f"{len(missing)} item(s) have no field '{config.query_field}', "
                f"e.g. item '{missing[0]}'"
            )
        client: LabClient = self.resources["lab_client"]
        text = await CorpusReader(self.resources["uploads_dir"], client).text(
            config.corpus_sha256
        )
        answer = await client.post(
            "rag",
            "/retrieve",
            {
                "raw_text": text,
                "queries": [
                    str(item.fields[config.query_field]) for item in dataset.items
                ],
                "chunk_size": config.chunk_size,
                "chunk_overlap": config.chunk_overlap,
                "top_k": config.top_k,
            },
        )
        results = answer.get("results") or []
        if len(results) != len(dataset.items):
            raise ValueError(
                f"the RAG lab gave {len(results)} results for {len(dataset.items)} queries"
            )
        items = [
            DatasetItem(
                id=item.id,
                fields={
                    **item.fields,
                    config.context_field: "\n\n".join(result["chunks"]),
                },
                expected=item.expected,
            )
            for item, result in zip(dataset.items, results, strict=True)
        ]
        canonical = json.dumps(
            {
                "items": dataset.content_hash,
                "corpus": config.corpus_sha256,
                "retrieve": config.model_dump(mode="json"),
            },
            sort_keys=True,
        )
        return {
            "dataset": Dataset(
                name=dataset.name,
                version=dataset.version,
                content_hash=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                items=items,
            )
        }


class FaithfulnessConfig(NodeConfig):
    judge_model: str = Field(
        min_length=1, description="The judge: a model of the gateway"
    )
    context_field: str = Field(
        default="context", description="The item field with the context"
    )
    concurrency: int = Field(default=4, ge=1, le=32)


class FaithfulnessNode(Node):
    """Share of answers that the context supports, by an LLM judge.

    The judge answers yes or no. An answer that is not yes counts as not
    supported, and so does a failed call: the rate does not get better
    when the judge fails.
    """

    PROMPT = (
        "Context:\n{context}\n\nAnswer:\n{answer}\n\n"
        "Does the context support every claim of the answer? "
        "Reply with one word: yes or no."
    )

    spec = NodeSpec(
        type="faithfulness",
        title="Faithfulness",
        category="check",
        description="An LLM judge that you pick checks that the context supports each answer.",
        inputs=[
            Port(name="predictions", type=PortType.PREDICTIONS),
            Port(name="dataset", type=PortType.DATASET),
        ],
        outputs=[
            Port(name="rate", type=PortType.RATE),
            Port(name="scores", type=PortType.SCORES),
            Port(name="judgements", type=PortType.PREDICTIONS),
        ],
        timeout_s=1800,
    )
    config_model = FaithfulnessConfig
    config: FaithfulnessConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        predictions: Predictions = inputs["predictions"]
        dataset: Dataset = inputs["dataset"]
        contexts = {
            item.id: str(item.fields.get(self.config.context_field, ""))
            for item in dataset.items
        }
        rows = predictions.first_run()
        unknown = [row.item_id for row in rows if row.item_id not in contexts]
        if unknown:
            raise ValueError(
                f"item '{unknown[0]}' is not in the dataset of the context"
            )
        limit = asyncio.Semaphore(self.config.concurrency)
        judgements = await asyncio.gather(
            *(self._judge(limit, row, contexts[row.item_id]) for row in rows)
        )
        passed = {
            row.item_id: judgement.output is not None
            and judgement.output.strip().lower().startswith("yes")
            for row, judgement in zip(rows, judgements, strict=True)
        }
        return {
            "rate": RateBuilder().of("faithfulness", sum(passed.values()), len(passed)),
            "scores": Scores(
                name="faithfulness", model=predictions.model, passed=passed
            ),
            "judgements": Predictions(
                model=self.config.judge_model,
                prompt="faithfulness judge",
                dataset_hash=dataset.content_hash,
                reruns=1,
                rows=list(judgements),
            ),
        }

    async def _judge(
        self, limit: asyncio.Semaphore, row: Prediction, context_text: str
    ) -> Prediction:
        client: GatewayChatClient = self.resources["chat_client"]
        if row.output is None:
            # No answer: nothing to judge; the item does not pass.
            return Prediction(
                item_id=row.item_id,
                rerun=0,
                output=None,
                expected=None,
                latency_s=None,
                error="no answer to judge",
            )
        message = ChatMessage(
            role="user",
            content=self.PROMPT.format(context=context_text, answer=row.output),
        )
        async with limit:
            try:
                reply = await client.chat(self.config.judge_model, [message], 0.0, 8)
            except Exception as error:  # noqa: BLE001
                return Prediction(
                    item_id=row.item_id,
                    rerun=0,
                    output=None,
                    expected=None,
                    latency_s=None,
                    error=f"{type(error).__name__}: {error}",
                )
        return Prediction(
            item_id=row.item_id,
            rerun=0,
            output=reply.output,
            expected=None,
            latency_s=reply.latency_s,
            ttft_s=reply.ttft_s,
            prompt_tokens=reply.prompt_tokens,
            completion_tokens=reply.completion_tokens,
        )
