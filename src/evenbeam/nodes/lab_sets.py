"""Lab nodes with typed ports: a lab works on each item of a dataset, with
the model of the version, and gives predictions or a rate. So a lab result
can go into a score, a judge or a gate."""

import asyncio
import json
import time
from abc import abstractmethod
from typing import Any, ClassVar

from pydantic import Field

from evenbeam.client.labs import LabClient
from evenbeam.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext

from .lab_results import ChatTurn, ConsistencyReport, Extraction, ProbeReport
from .labs import SchemaField
from .payloads import (
    Dataset,
    DatasetItem,
    LabResult,
    ModelRef,
    Prediction,
    Predictions,
    PromptTemplate,
)
from .rates import RateBuilder


class LabSetConfig(NodeConfig):
    # Requests in flight.
    concurrency: int = Field(default=2, ge=1, le=16)


class LabSetNode(Node):
    """Sends every dataset item to a lab.

    A failed request is a row without output, and the other items continue;
    the node fails only when every request fails. Finished rows are kept, so
    a stopped run can continue.
    """

    IN: ClassVar[list[Port]] = [
        Port(name="dataset", type=PortType.DATASET),
        Port(name="model", type=PortType.MODEL),
    ]
    OUT: ClassVar[list[Port]] = [Port(name="predictions", type=PortType.PREDICTIONS)]

    config: LabSetConfig

    @property
    @abstractmethod
    def field(self) -> str:
        """The item field that the lab reads."""

    @abstractmethod
    async def answer(
        self,
        model: ModelRef,
        prompt: PromptTemplate | None,
        item: DatasetItem,
        context: RunContext,
    ) -> str:
        """The output of the lab for one item."""

    @property
    def client(self) -> LabClient:
        return self.resources["lab_client"]

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        dataset: Dataset = inputs["dataset"]
        model: ModelRef = inputs["model"]
        prompt: PromptTemplate | None = inputs.get("prompt")
        self.check_field(dataset)
        limit = asyncio.Semaphore(self.config.concurrency)
        kept = await context.answers.begin(
            context.run_id, self.node_id, len(dataset.items)
        )
        rows = list(
            await asyncio.gather(
                *(
                    self._row(kept, limit, model, prompt, item, context)
                    for item in dataset.items
                )
            )
        )
        failed = [row for row in rows if row.error is not None]
        if rows and len(failed) == len(rows):
            raise RuntimeError(
                f"all {len(rows)} requests failed; first: {failed[0].error}"
            )
        return {
            "predictions": Predictions(
                model=model.alias,
                prompt=f"{prompt.name}@{prompt.version}" if prompt else self.spec.type,
                dataset_hash=dataset.content_hash,
                reruns=1,
                rows=rows,
            )
        }

    def check_field(self, dataset: Dataset) -> None:
        missing = [item.id for item in dataset.items if self.field not in item.fields]
        if missing:
            raise ValueError(
                f"{len(missing)} item(s) have no field '{self.field}', "
                f"e.g. item '{missing[0]}'"
            )

    async def _row(
        self,
        kept: dict[tuple[str, int], dict[str, Any]],
        limit: asyncio.Semaphore,
        model: ModelRef,
        prompt: PromptTemplate | None,
        item: DatasetItem,
        context: RunContext,
    ) -> Prediction:
        if (item.id, 0) in kept:
            return Prediction.model_validate(kept[item.id, 0])
        row = Prediction(
            item_id=item.id,
            rerun=0,
            output=None,
            expected=item.expected,
            latency_s=None,
        )
        async with limit:
            started = time.perf_counter()
            try:
                row.output = await self.answer(model, prompt, item, context)
            except Exception as error:  # noqa: BLE001
                row.error = f"{type(error).__name__}: {error}"
                return row
            row.latency_s = time.perf_counter() - started
        await context.answers.add(
            context.run_id, self.node_id, item.id, 0, row.model_dump(mode="json")
        )
        return row


class SchemaExtractSetConfig(LabSetConfig):
    text_field: str = Field(default="text", description="The item field with the text")
    schema_fields: list[SchemaField] | None = Field(
        default=None,
        description="The fields to extract. Empty: the lab's built-in CV schema",
    )


class SchemaExtractSetNode(LabSetNode):
    """The JSON that the schema lab finds in the text of each item."""

    spec = NodeSpec(
        type="schema_extract_set",
        title="Schema extraction (dataset)",
        category="labs",
        description="Schema lab on each item: the JSON that it finds, as predictions.",
        inputs=LabSetNode.IN,
        outputs=LabSetNode.OUT,
        timeout_s=3600,
        lab="schema",
    )
    config_model = SchemaExtractSetConfig
    config: SchemaExtractSetConfig

    @property
    def field(self) -> str:
        return self.config.text_field

    async def answer(
        self,
        model: ModelRef,
        prompt: PromptTemplate | None,
        item: DatasetItem,
        context: RunContext,
    ) -> str:
        body: dict[str, Any] = {
            "raw_text": str(item.fields[self.field]),
            "model": model.model,
        }
        if self.config.schema_fields:
            body["schema_fields"] = [
                f.model_dump(mode="json", exclude_none=True)
                for f in self.config.schema_fields
            ]
        found = Extraction.model_validate(
            await self.client.post("schema", "/extract", body)
        )
        return json.dumps(found.extracted_data, ensure_ascii=False)


class MemoryChatSetConfig(LabSetConfig):
    message_field: str = Field(
        default="message",
        description="The item field with what the user says: a text, or a list of"
        " turns",
    )


class MemoryChatSetNode(LabSetNode):
    """Each item is one new conversation; the output is the last answer."""

    spec = NodeSpec(
        type="memory_chat_set",
        title="Memory chat (dataset)",
        category="labs",
        description="Memory lab: one conversation per item; the last answer, as"
        " predictions.",
        inputs=LabSetNode.IN,
        outputs=LabSetNode.OUT,
        timeout_s=3600,
        lab="memory",
    )
    config_model = MemoryChatSetConfig
    config: MemoryChatSetConfig

    @property
    def field(self) -> str:
        return self.config.message_field

    async def answer(
        self,
        model: ModelRef,
        prompt: PromptTemplate | None,
        item: DatasetItem,
        context: RunContext,
    ) -> str:
        said = item.fields[self.field]
        turns = said if isinstance(said, list) else [said]
        if not turns:
            raise ValueError("the item has no turn")
        reply = ""
        for turn in turns:
            body = {
                "session_id": f"{context.run_id}-{self.node_id}-{item.id}",
                "message": str(turn),
                "model": model.model,
            }
            answer = await self.client.post("memory", "/chat", body)
            reply = ChatTurn.model_validate(answer).response
        return reply


class MeasureNode(Node):
    """A lab measures one model and gives a rate."""

    OUT: ClassVar[list[Port]] = [
        Port(name="rate", type=PortType.RATE),
        Port(name="result", type=PortType.LAB_RESULT),
    ]

    async def measure(
        self, lab: str, path: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        client: LabClient = self.resources["lab_client"]
        return await client.post(lab, path, body)


class SchemaProbeSetConfig(NodeConfig):
    text_field: str = Field(
        default="text", description="The item field with a text that has no data"
    )
    schema_fields: list[SchemaField] | None = Field(
        default=None,
        description="The fields to extract. Empty: the lab's built-in CV schema",
    )


class SchemaProbeSetNode(MeasureNode):
    """How often the model leaves the fields empty when the text has no data."""

    MAX_TEXTS: ClassVar[int] = 20

    spec = NodeSpec(
        type="schema_probe_set",
        title="Empty-input probe (dataset)",
        category="check",
        description="Schema lab: how often the model invents nothing on texts without"
        " data.",
        inputs=LabSetNode.IN,
        outputs=MeasureNode.OUT,
        timeout_s=3600,
        lab="schema",
    )
    config_model = SchemaProbeSetConfig
    config: SchemaProbeSetConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        dataset: Dataset = inputs["dataset"]
        model: ModelRef = inputs["model"]
        texts = [
            str(item.fields[self.config.text_field])
            for item in dataset.items
            if self.config.text_field in item.fields
        ]
        if not texts:
            raise ValueError(f"no item has the field '{self.config.text_field}'")
        refused = total = 0
        reports = []
        # The lab takes 20 texts in one request.
        for start in range(0, len(texts), self.MAX_TEXTS):
            body: dict[str, Any] = {
                "model": model.model,
                "inputs": texts[start : start + self.MAX_TEXTS],
            }
            if self.config.schema_fields:
                body["schema_fields"] = [
                    f.model_dump(mode="json", exclude_none=True)
                    for f in self.config.schema_fields
                ]
            data = await self.measure("schema", "/probe/empty-input", body)
            report = ProbeReport.model_validate(data)
            refused, total = refused + report.refused, total + report.n
            reports.append(data)
        return {
            "rate": RateBuilder().of("refusal", refused, total),
            "result": LabResult(
                lab="schema", endpoint="/probe/empty-input", data={"reports": reports}
            ),
        }


class MemoryConsistencyCheckNode(MeasureNode):
    """The share of recall turns that name the stated fact, for one model."""

    spec = NodeSpec(
        type="memory_consistency_check",
        title="Memory consistency (check)",
        category="check",
        description="Memory lab: does the model still know what the user said"
        " earlier.",
        inputs=[Port(name="model", type=PortType.MODEL)],
        outputs=MeasureNode.OUT,
        timeout_s=3600,
        lab="memory",
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        model: ModelRef = inputs["model"]
        data = await self.measure("memory", "/consistency", {"model": model.model})
        report = ConsistencyReport.model_validate(data)
        return {
            "rate": RateBuilder().of(
                "memory_consistency",
                report.consistent_count,
                report.total_recall_turns,
            ),
            "result": LabResult(lab="memory", endpoint="/consistency", data=data),
        }
