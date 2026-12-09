"""The answers of the labs, as typed models.

A lab node checks the answer of its lab against one of these models. An
answer without the fields below fails the node: a changed lab API shows as
an error, not as an empty result. Other fields of the answer stay in the
result (extra="allow").
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class LabAnswer(BaseModel):
    model_config = ConfigDict(extra="allow")


class ReviewFinding(LabAnswer):
    severity: Literal["high", "medium", "low"]
    agent: Literal["security", "style", "performance"]
    line: int | None = None
    rule: str
    message: str
    source: Literal["bandit", "pylint", "ast", "llm"]


class ReviewReport(LabAnswer):
    review: str
    model: str
    findings: list[ReviewFinding]


class Extraction(LabAnswer):
    extracted_data: dict[str, Any]
    model: str
    latency_s: float


class ProbeReport(LabAnswer):
    model: str
    n: int
    refused: int
    refusal_rate: float
    ci_lower: float
    ci_upper: float


class ChatTurn(LabAnswer):
    response: str
    session_id: str
    saved_fact: str | None = None
    recalled_facts: list[str] = []


class ConsistencyReport(LabAnswer):
    consistent_count: int
    total_recall_turns: int
    consistency_rate: float
    consistency_rate_ci_lower: float
    consistency_rate_ci_upper: float
    turn_results: list[dict[str, Any]]


class PromptRunReport(LabAnswer):
    outputs: list[str]
    identical: int
    latency_p50_s: float
    model: str


class PromptEvaluation(LabAnswer):
    prompt_version: str
    model: str
    results: dict[str, Any]


class RagBenchmarkReport(LabAnswer):
    best_run: str | None = None
    results: list[dict[str, Any]]
