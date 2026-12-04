"""The report node: the artefact a reviewer reads."""

from typing import Any

from llmops_common.stats.gate_models import CheckResult

from llmops_studio.engine import Node, NodeSpec, Port, PortType, RunContext

from .payloads import GateVerdict, Latency, Rate, Report


class ReportNode(Node):
    """Markdown for a PR comment and JSON for machines, from one verdict."""

    spec = NodeSpec(
        type="report",
        title="Report",
        category="output",
        description="Markdown and JSON report of the gate result.",
        inputs=[
            Port(name="verdict", type=PortType.VERDICT),
            Port(name="rates", type=PortType.RATE, multiple=True, required=False),
            Port(name="latency", type=PortType.LATENCY, required=False),
        ],
        outputs=[Port(name="report", type=PortType.REPORT)],
        timeout_s=60,
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        verdict: GateVerdict = inputs["verdict"]
        rates: list[Rate] = inputs.get("rates", [])
        latency: Latency | None = inputs.get("latency")
        lines = [
            f"## Release gate: {verdict.verdict.value}",
            "",
            f"Workflow `{context.workflow}`, run `{context.run_id}`.",
            "",
            "| Check | Verdict | n | Observed | Threshold |",
            "|---|---|---|---|---|",
            *(self._check_row(check) for check in verdict.checks),
        ]
        if rates:
            lines += [
                "",
                "| Rate | k / n | Rate | 95% CI |",
                "|---|---|---|---|",
                *(self._rate_row(rate) for rate in rates),
            ]
        if latency is not None:
            lines += [
                "",
                (
                    f"Latency (n={latency.n}): p50 {latency.p50:.2f} s, "
                    f"p95 {latency.p95:.2f} s, p99 {latency.p99:.2f} s."
                ),
            ]
        return {
            "report": Report(
                markdown="\n".join(lines) + "\n",
                data={
                    "workflow": context.workflow,
                    "run_id": context.run_id,
                    "verdict": verdict.model_dump(mode="json"),
                    "rates": [rate.model_dump(mode="json") for rate in rates],
                    "latency": (
                        latency.model_dump(mode="json", exclude={"samples_s"})
                        if latency
                        else None
                    ),
                },
            )
        }

    @staticmethod
    def _check_row(check: CheckResult) -> str:
        observed = "–" if check.observed is None else f"{check.observed:.3f}"
        threshold = "–" if check.threshold is None else f"{check.threshold:g}"
        return (
            f"| {check.name} | {check.verdict.value} | {check.n} "
            f"| {observed} | {threshold} |"
        )

    @staticmethod
    def _rate_row(rate: Rate) -> str:
        return (
            f"| {rate.name} | {rate.k} / {rate.n} | {rate.proportion:.1%} "
            f"| [{rate.lower:.1%}, {rate.upper:.1%}] |"
        )
