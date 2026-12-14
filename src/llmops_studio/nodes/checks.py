"""Check nodes: schema_check, match_scorer, determinism_check, latency_profile.

Rows of failed calls count as failures: a model that does not answer
does not pass a check.
"""

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from llmops_common.eval.scorer_models import ScorerConfig
from llmops_common.eval.scorers import AnswerScorer
from llmops_common.stats.percentiles import Percentiles
from pydantic import Field, model_validator

from llmops_studio.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext

from .payloads import Latency, Predictions, Scores
from .rates import RateBuilder


class SchemaCheckConfig(NodeConfig):
    json_schema: dict[str, Any] = Field(description="JSON Schema of one output")

    @model_validator(mode="after")
    def _check_schema(self) -> "SchemaCheckConfig":
        try:
            Draft202012Validator.check_schema(self.json_schema)
        except SchemaError as error:
            raise ValueError(f"invalid JSON Schema: {error.message}") from error
        return self


class SchemaCheckNode(Node):
    """JSON validity, schema compliance and enum compliance as three rates.

    Enum compliance is separate because a wrong label is the most common
    structured-output failure of small and fine-tuned models.
    """

    spec = NodeSpec(
        type="schema_check",
        title="Schema check",
        category="check",
        description="JSON, schema and enum compliance of each output.",
        inputs=[Port(name="predictions", type=PortType.PREDICTIONS)],
        outputs=[
            Port(name="json_valid", type=PortType.RATE),
            Port(name="schema_valid", type=PortType.RATE),
            Port(name="enum_valid", type=PortType.RATE),
        ],
        timeout_s=120,
    )
    config_model = SchemaCheckConfig
    config: SchemaCheckConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        predictions: Predictions = inputs["predictions"]
        validator = Draft202012Validator(self.config.json_schema)
        rows = predictions.first_run()
        json_ok = schema_ok = enum_ok = 0
        for row in rows:
            value = AnswerScorer.first_json_object(row.output or "")
            if value is None:
                continue
            json_ok += 1
            kinds = {error.validator for error in validator.iter_errors(value)}
            schema_ok += not kinds
            enum_ok += "enum" not in kinds
        rates = RateBuilder()
        return {
            "json_valid": rates.of("json_valid", json_ok, len(rows)),
            "schema_valid": rates.of("schema_valid", schema_ok, len(rows)),
            "enum_valid": rates.of("enum_valid", enum_ok, len(rows)),
        }


class MatchScorerConfig(NodeConfig):
    name: str = Field(default="match", description="Metric name in the report")
    scorer: ScorerConfig = ScorerConfig()


class MatchScorerNode(Node):
    """Compares each output with the expected output of its dataset item."""

    spec = NodeSpec(
        type="match_scorer",
        title="Match scorer",
        category="check",
        description="contains, exact, label_set, regex or json_field against the expected output.",
        inputs=[Port(name="predictions", type=PortType.PREDICTIONS)],
        outputs=[
            Port(name="rate", type=PortType.RATE),
            Port(name="scores", type=PortType.SCORES),
        ],
        timeout_s=120,
    )
    config_model = MatchScorerConfig
    config: MatchScorerConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        predictions: Predictions = inputs["predictions"]
        scorer = AnswerScorer(self.config.scorer)
        passed: dict[str, bool] = {}
        for row in predictions.first_run():
            if row.expected is None:
                raise ValueError(
                    f"item '{row.item_id}' has no expected output; "
                    "set expected_field on the dataset"
                )
            passed[row.item_id] = row.output is not None and scorer.passes(
                row.output, row.expected
            )
        name = self.config.name
        return {
            "rate": RateBuilder().of(name, sum(passed.values()), len(passed)),
            "scores": Scores(name=name, model=predictions.model, passed=passed),
        }


class DeterminismCheckNode(Node):
    """Share of items whose outputs are identical across all reruns.

    Quantised fine-tunes drift even at temperature 0, which breaks caching
    and reproducible audits.
    """

    spec = NodeSpec(
        type="determinism_check",
        title="Determinism",
        category="check",
        description="Identical-output rate across reruns (generate.reruns >= 2).",
        inputs=[Port(name="predictions", type=PortType.PREDICTIONS)],
        outputs=[Port(name="rate", type=PortType.RATE)],
        timeout_s=60,
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        predictions: Predictions = inputs["predictions"]
        if predictions.reruns < 2:
            raise ValueError("determinism needs generate.reruns of 2 or more")
        groups = predictions.by_item()
        stable = sum(
            1
            for rows in groups.values()
            if all(row.output is not None for row in rows)
            and len({row.output.strip() for row in rows if row.output is not None}) == 1
        )
        return {"rate": RateBuilder().of("determinism", stable, len(groups))}


class LatencyProfileNode(Node):
    """p50/p90/p95/p99 and throughput of the successful calls."""

    spec = NodeSpec(
        type="latency_profile",
        title="Latency profile",
        category="check",
        description="Latency percentiles, time to first token and tokens per second.",
        inputs=[Port(name="predictions", type=PortType.PREDICTIONS)],
        outputs=[Port(name="latency", type=PortType.LATENCY)],
        timeout_s=60,
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        predictions: Predictions = inputs["predictions"]
        rows = [row for row in predictions.rows if row.latency_s is not None]
        if not rows:
            raise ValueError("no successful call to measure")
        samples = [row.latency_s for row in rows if row.latency_s is not None]
        timed = [row for row in rows if row.completion_tokens]
        seconds = sum(row.latency_s or 0.0 for row in timed)
        firsts = [row.ttft_s for row in rows if row.ttft_s is not None]
        return {
            "latency": Latency(
                n=len(samples),
                p50=Percentiles.of(samples, 50),
                p90=Percentiles.of(samples, 90),
                p95=Percentiles.of(samples, 95),
                p99=Percentiles.of(samples, 99),
                tokens_per_s=(
                    sum(row.completion_tokens or 0 for row in timed) / seconds
                    if seconds > 0
                    else None
                ),
                samples_s=samples,
                ttft_n=len(firsts),
                ttft_p50=Percentiles.of(firsts, 50) if firsts else None,
                ttft_p95=Percentiles.of(firsts, 95) if firsts else None,
            )
        }
