"""Decision nodes: compare_paired and gate."""

from typing import Any

from llmops_common.stats.gate_models import CheckResult
from llmops_common.stats.release_gate import ReleaseGate
from pydantic import Field

from llmops_studio.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext

from .payloads import Comparison, GateVerdict, Latency, Rate, Scores


class ComparePairedConfig(NodeConfig):
    alpha: float = Field(default=0.05, gt=0.0, lt=0.5)
    # The candidate may be at most this much worse than the baseline.
    margin: float = Field(default=0.05, ge=0.0, lt=1.0)
    min_n: int = Field(default=30, ge=1)


class ComparePairedNode(Node):
    """Is the candidate at most ``margin`` worse than the baseline on the
    same items?

    Per metric: the one-sided lower bound of p_candidate - p_baseline
    (Newcombe's paired score interval, level 1 - alpha) must be at least
    -margin. Each metric passes on its own (intersection-union).
    """

    spec = NodeSpec(
        type="compare_paired",
        title="Compare paired",
        category="stats",
        description="Non-inferiority: candidate at most margin worse than baseline, same items.",
        inputs=[
            Port(name="baseline", type=PortType.SCORES, multiple=True),
            Port(name="candidate", type=PortType.SCORES, multiple=True),
        ],
        outputs=[Port(name="comparison", type=PortType.COMPARISON)],
        timeout_s=60,
    )
    config_model = ComparePairedConfig
    config: ComparePairedConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        baseline = {scores.name: scores for scores in inputs["baseline"]}
        if not baseline:
            raise ValueError("no metric to compare")
        candidate = {scores.name: scores for scores in inputs["candidate"]}
        if baseline.keys() != candidate.keys():
            raise ValueError(
                f"metrics differ: baseline {sorted(baseline)}, "
                f"candidate {sorted(candidate)}"
            )
        paired_base: dict[str, list[bool]] = {}
        paired_cand: dict[str, list[bool]] = {}
        for name, base_scores in baseline.items():
            cand_scores = candidate[name]
            items = self._same_items(base_scores, cand_scores)
            paired_base[name] = [base_scores.passed[item] for item in items]
            paired_cand[name] = [cand_scores.passed[item] for item in items]

        gate = ReleaseGate(
            alpha=self.config.alpha,
            min_n_paired=self.config.min_n,
            margin=self.config.margin,
        )
        first_metric = next(iter(baseline))
        return {
            "comparison": Comparison(
                baseline=baseline[first_metric].model,
                candidate=candidate[first_metric].model,
                checks=gate.non_inferiority(paired_base, paired_cand),
            )
        }

    @staticmethod
    def _same_items(baseline: Scores, candidate: Scores) -> list[str]:
        if baseline.passed.keys() != candidate.passed.keys():
            raise ValueError(
                f"metric '{baseline.name}': baseline and candidate scored "
                "different items; a paired test needs the same items"
            )
        return sorted(baseline.passed)


class GateConfig(NodeConfig):
    # Minimum lower Wilson bound per rate name, e.g. {"schema_valid": 0.95}.
    rates: dict[str, float] = Field(default_factory=dict)
    p95_max_s: float | None = Field(default=None, gt=0)
    confidence: float = Field(default=0.95, gt=0.5, lt=1.0)
    min_n_rate: int = Field(default=30, ge=1)
    min_n_latency: int = Field(default=20, ge=1)


class GateNode(Node):
    """PASS, FAIL or NOT_ENOUGH_DATA for a release.

    - each rate: lower Wilson bound at least its threshold
    - latency: p95 at most ``p95_max_s``
    - comparison: no metric significantly worse than the baseline

    Every connected rate needs a threshold, and every threshold needs a
    rate: a check that silently does not run is worse than an error.
    """

    spec = NodeSpec(
        type="gate",
        title="Gate",
        category="decide",
        description="Wilson lower bounds, p95 SLO and paired comparison: one verdict.",
        inputs=[
            Port(name="rates", type=PortType.RATE, multiple=True, required=False),
            Port(name="latency", type=PortType.LATENCY, required=False),
            Port(name="comparison", type=PortType.COMPARISON, required=False),
        ],
        outputs=[Port(name="verdict", type=PortType.VERDICT)],
        timeout_s=60,
    )
    config_model = GateConfig
    config: GateConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        config = self.config
        gate = ReleaseGate(
            confidence=config.confidence,
            min_n_rate=config.min_n_rate,
            min_n_latency=config.min_n_latency,
        )
        checks = self._rate_checks(gate, inputs.get("rates", []))

        latency: Latency | None = inputs.get("latency")
        if config.p95_max_s is not None:
            if latency is None:
                raise ValueError("p95_max_s is set but no latency is connected")
            checks.append(
                gate.latency("latency_p95", latency.samples_s, config.p95_max_s)
            )

        comparison = inputs.get("comparison")
        if comparison is not None:
            checks.extend(comparison.checks)

        decision = gate.decide(checks)
        return {
            "verdict": GateVerdict(
                verdict=decision.verdict,
                checks=decision.checks,
                exit_code=decision.exit_code,
            )
        }

    def _rate_checks(self, gate: ReleaseGate, rates: list[Rate]) -> list[CheckResult]:
        by_name = {rate.name: rate for rate in rates}
        unchecked = sorted(by_name.keys() - self.config.rates.keys())
        if unchecked:
            raise ValueError(f"rates without a threshold: {unchecked}")
        missing = sorted(self.config.rates.keys() - by_name.keys())
        if missing:
            raise ValueError(f"thresholds without a connected rate: {missing}")
        return [
            gate.rate(name, by_name[name].k, by_name[name].n, threshold)
            for name, threshold in self.config.rates.items()
        ]
