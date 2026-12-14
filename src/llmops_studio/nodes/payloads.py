"""The data that moves on edges, one model per port type.

A node returns these models; the engine passes them to downstream nodes
unchanged, and the run store saves them as JSON.
"""

from typing import Any

from llmops_common.stats.gate_models import CheckResult, Verdict
from pydantic import BaseModel


class DatasetItem(BaseModel):
    id: str
    # Fields that a prompt template can use, e.g. {"question": ..., "context": ...}.
    fields: dict[str, Any]
    expected: str | None = None


class Dataset(BaseModel):
    """port type: dataset"""

    name: str
    version: str
    # SHA-256 of the items, so a report says exactly which data it used.
    content_hash: str
    items: list[DatasetItem]


class ModelRef(BaseModel):
    """port type: model"""

    alias: str
    # Name the gateway routes on (an alias or "provider/model").
    model: str
    temperature: float = 0.0
    max_tokens: int = 512


class PromptTemplate(BaseModel):
    """port type: prompt"""

    name: str
    version: str
    system: str = ""
    template: str
    variables: list[str]


class Prediction(BaseModel):
    item_id: str
    rerun: int
    output: str | None
    expected: str | None
    latency_s: float | None
    ttft_s: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    error: str | None = None


class Predictions(BaseModel):
    """port type: predictions. One row per item and rerun."""

    model: str
    prompt: str
    dataset_hash: str
    reruns: int
    rows: list[Prediction]

    def first_run(self) -> list[Prediction]:
        return [row for row in self.rows if row.rerun == 0]

    def by_item(self) -> dict[str, list[Prediction]]:
        grouped: dict[str, list[Prediction]] = {}
        for row in self.rows:
            grouped.setdefault(row.item_id, []).append(row)
        return grouped


class Rate(BaseModel):
    """port type: rate. A proportion with its Wilson interval; never a bare %."""

    name: str
    k: int
    n: int
    proportion: float
    lower: float
    upper: float
    confidence: float


class Latency(BaseModel):
    """port type: latency"""

    n: int
    p50: float
    p90: float
    p95: float
    p99: float
    tokens_per_s: float | None
    # Raw values, so the gate can apply its own minimum sample size.
    samples_s: list[float]
    # Time to the first token, of the calls that report it.
    ttft_n: int = 0
    ttft_p50: float | None = None
    ttft_p95: float | None = None


class Scores(BaseModel):
    """port type: scores. Pass/fail per item for one metric."""

    name: str
    model: str
    passed: dict[str, bool]


class Comparison(BaseModel):
    """port type: comparison. Paired non-inferiority checks, one per metric."""

    baseline: str
    candidate: str
    checks: list[CheckResult]


class GateVerdict(BaseModel):
    """port type: verdict"""

    verdict: Verdict
    checks: list[CheckResult]
    exit_code: int


class Report(BaseModel):
    """port type: report"""

    markdown: str
    data: dict[str, Any]


class LabResult(BaseModel):
    """port type: lab_result. The JSON answer of one lab call."""

    lab: str
    endpoint: str
    data: dict[str, Any]
