"""Suites (gate profiles as code) and gate run records."""

from datetime import datetime
from typing import Any

from llmops_common.eval.scorer_models import ScorerConfig
from pydantic import BaseModel, Field, model_validator


class SuiteDataset(BaseModel):
    path: str
    expected_field: str | None = None
    fields: list[str] = Field(default_factory=list)


class RateThreshold(BaseModel):
    min_ci_lower: float = Field(ge=0.0, le=1.0)


class LatencyThreshold(BaseModel):
    p95_max_s: float = Field(gt=0)


class PairedSettings(BaseModel):
    alpha: float = Field(default=0.05, gt=0.0, lt=1.0)


class SuiteChecks(BaseModel):
    """Each check that is set here runs; each needs a threshold."""

    json_valid: RateThreshold | None = None
    schema_valid: RateThreshold | None = None
    enum_valid: RateThreshold | None = None
    match: RateThreshold | None = None
    determinism: RateThreshold | None = None
    latency: LatencyThreshold | None = None
    vs_baseline: PairedSettings | None = None


class MinimumSamples(BaseModel):
    rate: int = Field(default=30, ge=1)
    latency: int = Field(default=20, ge=1)
    paired: int = Field(default=30, ge=1)


class Suite(BaseModel):
    """A gate profile: data, scoring and thresholds. Versioned in git."""

    name: str
    version: str = "1"
    description: str = ""
    dataset: SuiteDataset
    scorer: ScorerConfig | None = None
    json_schema: dict[str, Any] | None = None
    reruns: int = Field(default=1, ge=1, le=10)
    concurrency: int = Field(default=4, ge=1, le=64)
    checks: SuiteChecks
    min_n: MinimumSamples = MinimumSamples()

    @model_validator(mode="after")
    def _check_consistency(self) -> "Suite":
        checks = self.checks
        schema_checks = (checks.json_valid, checks.schema_valid, checks.enum_valid)
        if any(schema_checks) and self.json_schema is None:
            raise ValueError("json/schema/enum checks need json_schema")
        if checks.match is not None and self.scorer is None:
            raise ValueError("the match check needs a scorer")
        if checks.match is not None and not self.dataset.expected_field:
            raise ValueError("the match check needs dataset.expected_field")
        if checks.vs_baseline is not None and checks.match is None:
            raise ValueError("vs_baseline compares the match scores; set match")
        if checks.determinism is not None and self.reruns < 2:
            raise ValueError("the determinism check needs reruns of 2 or more")
        return self

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"


class GateRequest(BaseModel):
    # Suite name; empty: the suite named like the agent type.
    suite: str = ""
    # "production", a version number, or None for no baseline.
    baseline: str | int | None = "production"
    # Run even when the same version, suite and data already have a result.
    force: bool = False


class RateSummary(BaseModel):
    """A proportion with its Wilson interval."""

    name: str
    k: int
    n: int
    proportion: float
    lower: float
    upper: float


class LatencySummary(BaseModel):
    n: int
    p50: float
    p95: float


class CheckSummary(BaseModel):
    name: str
    kind: str
    verdict: str
    n: int
    observed: float | None = None
    threshold: float | None = None


class GateSummary(BaseModel):
    """The figures of a finished gate run, kept with the run for list views."""

    rates: list[RateSummary]
    latency: LatencySummary | None
    checks: list[CheckSummary]


class GateRunRecord(BaseModel):
    id: int
    version: str
    baseline: str | None
    suite: str
    suite_hash: str
    run_id: str | None
    verdict: str | None
    created_by: str | None
    created_at: datetime
    # True when a result for the same inputs was reused (change detection).
    reused: bool = False
    # None while the gate runs, or when it stopped before the gate node.
    summary: GateSummary | None = None


class SuiteDetail(BaseModel):
    name: str
    # Hash of the suite and its dataset: gate results are bound to it.
    suite_hash: str
    suite: Suite
