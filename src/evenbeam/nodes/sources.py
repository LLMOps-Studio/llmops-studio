"""Source nodes: dataset_loader, model_ref, prompt_template."""

import hashlib
import json
import string
from pathlib import Path
from typing import Any

from pydantic import Field, model_validator

from evenbeam.assets.models import MediaType
from evenbeam.assets.storage import UploadStorage
from evenbeam.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext

from .payloads import Dataset, DatasetItem, ModelRef, PromptTemplate


class DatasetLoaderConfig(NodeConfig):
    # Path under the datasets folder: a JSON list or a JSONL file of objects.
    path: str = ""
    # An uploaded dataset version; when set, the node reads it, not ``path``.
    sha256: str | None = None
    name: str = ""
    version: str = "1"
    id_field: str = "id"
    expected_field: str | None = None
    # Fields given to the prompt template. Empty: every other field.
    fields: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_source(self) -> "DatasetLoaderConfig":
        if not self.path and not self.sha256:
            raise ValueError("set path or sha256")
        return self


class DatasetLoaderNode(Node):
    """Loads a versioned golden set. The content hash goes into the report."""

    spec = NodeSpec(
        type="dataset_loader",
        title="Dataset",
        category="source",
        description="Loads a JSON or JSONL dataset and computes its content hash.",
        outputs=[Port(name="dataset", type=PortType.DATASET)],
        timeout_s=60,
    )
    config_model = DatasetLoaderConfig
    config: DatasetLoaderConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        path = self.file()
        records = self._read(path)
        items = [self._item(index, record) for index, record in enumerate(records)]
        canonical = json.dumps(
            [item.model_dump() for item in items], sort_keys=True, ensure_ascii=False
        )
        return {
            "dataset": Dataset(
                name=self.config.name or path.stem,
                version=self.config.version,
                content_hash=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                items=items,
            )
        }

    def file(self) -> Path:
        """The file that the node reads."""
        if self.config.sha256:
            return self._upload(self.config.sha256)
        return self._resolve(self.config.path)

    def _resolve(self, relative: str) -> Path:
        root = Path(self.resources.get("datasets_dir", "datasets")).resolve()
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError(
                f"dataset path '{relative}' is outside the datasets folder"
            )
        if not path.is_file():
            raise FileNotFoundError(f"dataset '{relative}' does not exist")
        return path

    def _upload(self, sha256: str) -> Path:
        storage = UploadStorage(self.resources.get("uploads_dir", "uploads"))
        path = storage.path(sha256, MediaType.JSONL)
        if not path.is_file():
            raise FileNotFoundError(f"uploaded dataset {sha256[:12]} does not exist")
        return path

    @staticmethod
    def _read(path: Path) -> list[dict[str, Any]]:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".jsonl":
            records = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            records = json.loads(text)
        if not isinstance(records, list) or not all(
            isinstance(record, dict) for record in records
        ):
            raise ValueError(f"dataset '{path.name}' is not a list of objects")
        return records

    def _item(self, index: int, record: dict[str, Any]) -> DatasetItem:
        config = self.config
        excluded = {config.id_field, config.expected_field}
        names = config.fields or [key for key in record if key not in excluded]
        missing = [name for name in names if name not in record]
        if missing:
            raise ValueError(f"item {index}: fields {missing} are missing")
        expected = record.get(config.expected_field) if config.expected_field else None
        return DatasetItem(
            id=str(record.get(config.id_field, index)),
            fields={name: record[name] for name in names},
            expected=None if expected is None else str(expected),
        )


class ModelRefConfig(NodeConfig):
    alias: str = Field(description="Registry alias or gateway model name")
    model: str = ""
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=1, le=32768)


class ModelRefNode(Node):
    """Connects a model to the graph by alias, so one workflow runs on any model."""

    spec = NodeSpec(
        type="model_ref",
        title="Model",
        category="source",
        description="A model by alias, with sampling settings.",
        outputs=[Port(name="model", type=PortType.MODEL)],
        timeout_s=10,
    )
    config_model = ModelRefConfig
    config: ModelRefConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        return {
            "model": ModelRef(
                alias=self.config.alias,
                model=self.config.model or self.config.alias,
                temperature=self.config.temperature,
                max_tokens=self.config.max_tokens,
            )
        }


class PromptTemplateConfig(NodeConfig):
    name: str
    version: str = "1"
    system: str = ""
    # Python format fields name dataset fields, e.g. "Q: {question}".
    template: str

    @model_validator(mode="after")
    def _check_template(self) -> "PromptTemplateConfig":
        PromptTemplateNode.variables(self.template)
        return self


class PromptTemplateNode(Node):
    """A versioned prompt with declared variables."""

    spec = NodeSpec(
        type="prompt_template",
        title="Prompt",
        category="source",
        description="A prompt template; {field} takes a dataset field.",
        outputs=[Port(name="prompt", type=PortType.PROMPT)],
        timeout_s=10,
    )
    config_model = PromptTemplateConfig
    config: PromptTemplateConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        return {
            "prompt": PromptTemplate(
                name=self.config.name,
                version=self.config.version,
                system=self.config.system,
                template=self.config.template,
                variables=self.variables(self.config.template),
            )
        }

    @staticmethod
    def variables(template: str) -> list[str]:
        """Field names in the template, in order, without repeats.

        Raises ValueError for a malformed template or a field with an
        index, attribute or format spec ("{0}", "{a.b}", "{x:>3}"): only
        plain field names are allowed.
        """
        names: list[str] = []
        for _, field, spec, conversion in string.Formatter().parse(template):
            if field is None:
                continue
            if not field.isidentifier() or spec or conversion:
                raise ValueError(f"template field '{{{field}}}' is not a plain name")
            if field not in names:
                names.append(field)
        return names
