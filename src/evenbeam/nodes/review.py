"""The code gate profile: the review lab on each item of a golden set, and
the scores of its security findings against the expected lines."""

import json
from typing import Any, ClassVar, Literal

from pydantic import Field

from evenbeam.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext

from .lab_results import ReviewReport
from .lab_sets import LabSetConfig, LabSetNode
from .payloads import (
    DatasetItem,
    ModelRef,
    Prediction,
    Predictions,
    PromptTemplate,
)
from .rates import RateBuilder


class CodeReviewSetConfig(LabSetConfig):
    code_field: str = Field(default="code", description="The item field with the code")


class CodeReviewSetNode(LabSetNode):
    """Reviews every dataset item with the review lab.

    The model of the version reviews the code; the prompt of the version
    goes to the lab as the team's instructions. Each row has the findings
    as JSON.
    """

    spec = NodeSpec(
        type="code_review_set",
        title="Code review (dataset)",
        category="labs",
        description="Review lab on each item: tool and model findings, as predictions.",
        inputs=[*LabSetNode.IN, Port(name="prompt", type=PortType.PROMPT)],
        outputs=LabSetNode.OUT,
        timeout_s=3600,
        lab="review",
    )
    config_model = CodeReviewSetConfig
    config: CodeReviewSetConfig

    @property
    def field(self) -> str:
        return self.config.code_field

    async def answer(
        self,
        model: ModelRef,
        prompt: PromptTemplate | None,
        item: DatasetItem,
        context: RunContext,
    ) -> str:
        parts = (prompt.system, prompt.template) if prompt else ()
        instructions = "\n".join(part for part in parts if part.strip())
        body = {
            "code_snippet": str(item.fields[self.field]),
            "model": model.model,
            "instructions": instructions or None,
        }
        report = ReviewReport.model_validate(
            await self.client.post("review", "/review", body)
        )
        return json.dumps([f.model_dump(mode="json") for f in report.findings])


class FindingsScorerConfig(NodeConfig):
    # A finding counts for an expected line when it is at most this far.
    line_tolerance: int = Field(default=1, ge=0, le=5)
    category: str = Field(
        default="security", description="The finding agent that counts"
    )
    # Findings below this severity do not count (e.g. bandit's low notes on
    # an import of subprocess or pickle).
    min_severity: Literal["low", "medium", "high"] = "medium"


class FindingsScorerNode(Node):
    """Scores the findings of each item against its expected lines.

    The expected output of an item lists the lines with a security issue,
    e.g. "4,9"; empty means clean code.

    - security_recall: expected lines that a security finding names.
    - finding_precision: security findings that name an expected line.

    Only findings of ``min_severity`` or more count.

    A failed review names no line: its expected lines count as missed.
    """

    SEVERITIES: ClassVar[tuple[str, ...]] = ("low", "medium", "high")

    spec = NodeSpec(
        type="findings_scorer",
        title="Findings scorer",
        category="check",
        description="Security recall and finding precision against the expected lines.",
        inputs=[Port(name="predictions", type=PortType.PREDICTIONS)],
        outputs=[
            Port(name="security_recall", type=PortType.RATE),
            Port(name="finding_precision", type=PortType.RATE),
        ],
        timeout_s=120,
    )
    config_model = FindingsScorerConfig
    config: FindingsScorerConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        predictions: Predictions = inputs["predictions"]
        found_expected = expected_total = 0
        matching = reported = 0
        for row in predictions.first_run():
            expected = self.lines(row)
            named = self.named_lines(row)
            expected_total += len(expected)
            found_expected += sum(1 for line in expected if self.near(line, named))
            reported += len(named)
            matching += sum(1 for line in named if self.near(line, expected))
        rates = RateBuilder()
        return {
            "security_recall": rates.of(
                "security_recall", found_expected, expected_total
            ),
            "finding_precision": rates.of("finding_precision", matching, reported),
        }

    def near(self, line: int, lines: list[int] | set[int]) -> bool:
        return any(abs(line - other) <= self.config.line_tolerance for other in lines)

    @staticmethod
    def lines(row: Prediction) -> set[int]:
        if row.expected is None:
            raise ValueError(
                f"item '{row.item_id}' has no expected lines; set expected_field on the dataset"
            )
        try:
            return {
                int(part)
                for part in str(row.expected).replace(" ", "").split(",")
                if part
            }
        except ValueError:
            raise ValueError(
                f"item '{row.item_id}': expected lines must be numbers, e.g. \"4,9\"; "
                f"got {row.expected!r}"
            ) from None

    def named_lines(self, row: Prediction) -> list[int]:
        """Lines of the findings of the category; one entry per finding."""
        if row.output is None:
            return []
        findings = json.loads(row.output)
        floor = self.SEVERITIES.index(self.config.min_severity)
        return [
            int(finding["line"])
            for finding in findings
            if finding.get("agent") == self.config.category
            and finding.get("line") is not None
            and self.SEVERITIES.index(finding.get("severity", "low")) >= floor
        ]
