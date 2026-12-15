"""Lab nodes: each sends one request to a lab service and returns its answer.

The request comes from the node config, so the canvas can build the form
from the config schema. The labs run as their own services.
"""

from enum import StrEnum
from typing import Any, ClassVar

from pydantic import Field

from llmops_studio.client.labs import LabClient
from llmops_studio.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext

from .payloads import LabResult


class LabNode(Node):
    """Posts the config to ``LAB`` + ``PATH`` and returns the JSON answer."""

    LAB: ClassVar[str]
    PATH: ClassVar[str]

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        client: LabClient = self.resources["lab_client"]
        body = self.config.model_dump(mode="json", exclude_none=True)
        data = await client.post(self.LAB, self.PATH, body)
        return {"result": LabResult(lab=self.LAB, endpoint=self.PATH, data=data)}

    @staticmethod
    def lab_spec(type_: str, title: str, description: str) -> NodeSpec:
        return NodeSpec(
            type=type_,
            title=title,
            category="labs",
            description=description,
            inputs=[],
            outputs=[Port(name="result", type=PortType.LAB_RESULT)],
            timeout_s=900,
        )


class LabModelConfig(NodeConfig):
    """Config of a lab node that calls one model."""

    model: str | None = Field(
        default=None, description="A model of the gateway. Empty: the lab default"
    )


class SchemaFieldType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    STRING_LIST = "array"
    ENUM = "enum"


class SchemaField(NodeConfig):
    """One field of an extraction schema, as the schema lab takes it."""

    name: str = Field(min_length=1, description="e.g. order_id")
    type: SchemaFieldType = SchemaFieldType.STRING
    description: str = ""
    required: bool = True
    enum_values: list[str] | None = None


class CodeReviewConfig(LabModelConfig):
    code_snippet: str = Field(min_length=1, description="Code or a unified diff")


class CodeReviewNode(LabNode):
    LAB = "review"
    PATH = "/review"
    spec = LabNode.lab_spec(
        "code_review",
        "Code review",
        "Review lab: a multi-agent review of code, as Markdown.",
    )
    config_model = CodeReviewConfig
    config: CodeReviewConfig


class SchemaExtractConfig(LabModelConfig):
    raw_text: str = Field(min_length=1, description="Text to extract from")
    schema_fields: list[SchemaField] | None = Field(
        default=None,
        description="The fields to extract. Empty: the lab's built-in CV schema",
    )


class SchemaExtractNode(LabNode):
    LAB = "schema"
    PATH = "/extract"
    spec = LabNode.lab_spec(
        "schema_extract",
        "Schema extraction",
        "Schema lab: structured JSON from raw text, checked against a schema.",
    )
    config_model = SchemaExtractConfig
    config: SchemaExtractConfig


class MemoryChatConfig(LabModelConfig):
    session_id: str = Field(default="studio", min_length=1)
    message: str = Field(min_length=1)


class MemoryChatNode(LabNode):
    LAB = "memory"
    PATH = "/chat"
    spec = LabNode.lab_spec(
        "memory_chat",
        "Memory chat",
        "Memory lab: one chat turn with short- and long-term memory.",
    )
    config_model = MemoryChatConfig
    config: MemoryChatConfig


class PromptEvaluateConfig(LabModelConfig):
    prompt_version: str = Field(min_length=1, description="e.g. v2")
    custom_template: str | None = Field(
        default=None, description="Empty: the template stored in the lab"
    )


class PromptEvaluateNode(LabNode):
    LAB = "prompt"
    PATH = "/evaluate"
    spec = LabNode.lab_spec(
        "prompt_evaluate",
        "Prompt evaluation",
        "Prompt lab: scores one prompt version on the lab's test cases.",
    )
    config_model = PromptEvaluateConfig
    config: PromptEvaluateConfig


class RagBenchmarkConfig(NodeConfig):
    raw_text: str = Field(min_length=1, description="The document to index")
    test_queries: list[str] = Field(min_length=1)
    chunk_sizes: list[int] = Field(default=[300], min_length=1)
    chunk_overlaps: list[int] = Field(default=[30], min_length=1)
    models: list[str] = Field(min_length=1)


class RagBenchmarkNode(LabNode):
    LAB = "rag"
    PATH = "/benchmark"
    spec = LabNode.lab_spec(
        "rag_benchmark",
        "RAG benchmark",
        "RAG lab: a grid of chunk sizes, overlaps and models on one document.",
    )
    config_model = RagBenchmarkConfig
    config: RagBenchmarkConfig
