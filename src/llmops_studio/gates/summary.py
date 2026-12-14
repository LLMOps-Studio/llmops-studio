"""Reads the figures of a finished gate workflow for the gate record."""

from typing import Any, TypeVar

from pydantic import BaseModel

from llmops_studio.engine import NodeRunStatus, RunResult
from llmops_studio.nodes.payloads import GateVerdict, Latency, Rate

from .models import CheckSummary, GateSummary, LatencySummary, RateSummary

ModelT = TypeVar("ModelT", bound=BaseModel)


class GateSummarizer:
    """Collects the candidate's rates, its latency and the gate checks.

    The node ids come from ``SuiteCompiler``: the candidate branch has no
    ``baseline_`` prefix, the gate node is ``gate``, latency is ``latency``.
    """

    GATE_NODE = "gate"
    LATENCY_NODE = "latency"
    BASELINE_PREFIX = "baseline_"

    def summarize(self, result: RunResult | None) -> GateSummary | None:
        if result is None:
            return None
        gate = result.nodes.get(self.GATE_NODE)
        if gate is None or gate.status is not NodeRunStatus.SUCCEEDED:
            return None
        verdict = self._as(GateVerdict, gate.outputs.get("verdict"))
        return GateSummary(
            rates=self._rates(result),
            latency=self._latency(result),
            checks=[
                CheckSummary(
                    **check.model_dump(include=set(CheckSummary.model_fields)),
                    difference=check.details.get("difference"),
                    n_needed=check.details.get("n_needed"),
                )
                for check in (verdict.checks if verdict else [])
            ],
        )

    def _rates(self, result: RunResult) -> list[RateSummary]:
        rates: list[RateSummary] = []
        for node_id, node in sorted(result.nodes.items()):
            if node_id.startswith(self.BASELINE_PREFIX):
                continue
            for value in node.outputs.values():
                rate = self._as(Rate, value)
                if rate is not None:
                    rates.append(
                        RateSummary(
                            **rate.model_dump(include=set(RateSummary.model_fields))
                        )
                    )
        return rates

    def _latency(self, result: RunResult) -> LatencySummary | None:
        node = result.nodes.get(self.LATENCY_NODE)
        latency = self._as(Latency, node.outputs.get("latency")) if node else None
        if latency is None:
            return None
        return LatencySummary(
            n=latency.n,
            p50=latency.p50,
            p95=latency.p95,
            tokens_per_s=latency.tokens_per_s,
            ttft_n=latency.ttft_n,
            ttft_p50=latency.ttft_p50,
            ttft_p95=latency.ttft_p95,
        )

    @staticmethod
    def _as(model: type[ModelT], value: Any) -> ModelT | None:
        """Outputs are models in the executor and dicts after a reload."""
        if isinstance(value, model):
            return value
        if isinstance(value, dict):
            try:
                return model.model_validate(value)
            except ValueError:
                return None
        return None
