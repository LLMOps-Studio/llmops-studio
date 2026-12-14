"""Lab nodes: each sends one request to a lab service and returns its answer.

The request comes from the node config, so the canvas can build the form
from the config schema. The labs run as their own services.
"""

from enum import StrEnum
from typing import Any, ClassVar

from pydantic import Field, ValidationError, model_validator

from llmops_studio.assets import MediaType, UploadStorage
from llmops_studio.client.errors import LabCallError
from llmops_studio.client.labs import LabClient
from llmops_studio.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext

from .lab_results import (
    ChatTurn,
    ConsistencyReport,
    Extraction,
    LabAnswer,
    ProbeReport,
    PromptEvaluation,
    PromptRunReport,
    RagBenchmarkReport,
    ReviewReport,
)
from .payloads import LabResult


class LabNode(Node):
    """Posts the config to ``LAB`` + ``PATH`` and returns the JSON answer.

    The answer must fit ``ANSWER``; otherwise the node fails.
    """

    LAB: ClassVar[str]
    PATH: ClassVar[str]
    ANSWER: ClassVar[type[LabAnswer]]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if "spec" in cls.__dict__ and "LAB" in cls.__dict__:
            cls.spec = cls.spec.model_copy(update={"lab": cls.LAB})

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        data = await self.client.post(self.LAB, self.PATH, await self.body())
        return {
            "result": LabResult(lab=self.LAB, endpoint=self.PATH, data=self.check(data))
        }

    @property
    def client(self) -> LabClient:
        return self.resources["lab_client"]

    async def body(self) -> dict[str, Any]:
        """The request body: the config as JSON."""
        return self.config.model_dump(mode="json", exclude_none=True)

    def check(self, data: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.ANSWER.model_validate(data).model_dump(mode="json")
        except ValidationError as error:
            first = error.errors()[0]
            where = ".".join(str(part) for part in first["loc"])
            raise LabCallError(
                self.LAB,
                self.PATH,
                f"the answer does not fit {self.ANSWER.__name__}: {where}: {first['msg']}",
            ) from None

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
    ANSWER = ReviewReport
    spec = LabNode.lab_spec(
        "code_review",
        "Code review",
        "Review lab: analyzer and model findings on code, and a summary.",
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
    ANSWER = Extraction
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
    ANSWER = ChatTurn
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
    ANSWER = PromptEvaluation
    spec = LabNode.lab_spec(
        "prompt_evaluate",
        "Prompt evaluation",
        "Prompt lab: scores one prompt version on the lab's test cases.",
    )
    config_model = PromptEvaluateConfig
    config: PromptEvaluateConfig


class RagBenchmarkConfig(NodeConfig):
    raw_text: str = Field(default="", description="The document to index")
    corpus_sha256: str | None = Field(
        default=None,
        description="Or an uploaded corpus version (PDF or TXT), by its sha256",
    )
    test_queries: list[str] = Field(min_length=1)
    chunk_sizes: list[int] = Field(default=[300], min_length=1)
    chunk_overlaps: list[int] = Field(default=[30], min_length=1)
    models: list[str] = Field(min_length=1)
    judge_model: str | None = Field(
        default=None,
        description="Scores faithfulness and relevance; empty: the lab's default",
    )

    @model_validator(mode="after")
    def one_source(self) -> "RagBenchmarkConfig":
        if bool(self.raw_text) == bool(self.corpus_sha256):
            raise ValueError("set raw_text or corpus_sha256, not both")
        return self


class RagBenchmarkNode(LabNode):
    """The document comes from the config, or from an uploaded corpus.

    The text of a PDF corpus comes from the lab's ``/extract-document``.
    """

    LAB = "rag"
    PATH = "/benchmark"
    ANSWER = RagBenchmarkReport
    spec = LabNode.lab_spec(
        "rag_benchmark",
        "RAG benchmark",
        "RAG lab: a grid of chunk sizes, overlaps and models on one document.",
    )
    config_model = RagBenchmarkConfig
    config: RagBenchmarkConfig

    async def body(self) -> dict[str, Any]:
        body = self.config.model_dump(mode="json", exclude={"corpus_sha256"})
        if self.config.corpus_sha256:
            body["raw_text"] = await self.corpus_text(self.config.corpus_sha256)
        return body

    async def corpus_text(self, sha: str) -> str:
        storage = UploadStorage(self.resources["uploads_dir"])
        media_type = storage.media_type(sha, (MediaType.TXT, MediaType.PDF))
        content = storage.read(sha, media_type)
        if media_type is MediaType.TXT:
            return content.decode("utf-8")
        answer = await self.client.upload(
            self.LAB, "/extract-document", f"{sha[:12]}.pdf", content
        )
        return str(answer.get("text", ""))


class PromptRunConfig(LabModelConfig):
    template: str = Field(
        min_length=1, description="Prompt text; {context} and {question} are filled"
    )
    context: str = ""
    question: str = Field(min_length=1)
    repeats: int = Field(default=1, ge=1, le=5)


class PromptRunNode(LabNode):
    LAB = "prompt"
    PATH = "/run"
    ANSWER = PromptRunReport
    spec = LabNode.lab_spec(
        "prompt_run",
        "Prompt run",
        "Prompt lab: one prompt, run 1 to 5 times; outputs and determinism.",
    )
    config_model = PromptRunConfig
    config: PromptRunConfig


class MemoryConsistencyNode(LabNode):
    LAB = "memory"
    PATH = "/consistency"
    ANSWER = ConsistencyReport
    spec = LabNode.lab_spec(
        "memory_consistency",
        "Memory consistency",
        "Memory lab: the share of recall turns that name the stated fact.",
    )
    config_model = LabModelConfig
    config: LabModelConfig


class SchemaProbeConfig(LabModelConfig):
    schema_fields: list[SchemaField] | None = Field(
        default=None,
        description="The fields to extract. Empty: the lab's built-in CV schema",
    )
    inputs: list[str] | None = Field(
        default=None,
        max_length=20,
        description="Texts with no data to extract. Empty: the lab's own set",
    )


class SchemaProbeNode(LabNode):
    LAB = "schema"
    PATH = "/probe/empty-input"
    ANSWER = ProbeReport
    spec = LabNode.lab_spec(
        "schema_probe",
        "Schema empty-input probe",
        "Schema lab: how often the model refuses to invent data from empty texts.",
    )
    config_model = SchemaProbeConfig
    config: SchemaProbeConfig
