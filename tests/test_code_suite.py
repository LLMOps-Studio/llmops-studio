"""The code gate profile: review lab on each snippet, findings against the
expected security lines."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from studio_client import StudioTestClient

from llmops_studio.client.labs import LabClient
from llmops_studio.nodes import StudioCatalog
from llmops_studio.nodes.payloads import Prediction, Predictions
from llmops_studio.nodes.review import FindingsScorerConfig, FindingsScorerNode

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = [json.loads(line) for line in (ROOT / "datasets/suites/code.jsonl").open()]
AGENT = "/api/v1/teams/platform/agents/reviewer"


def finding(line: int, severity: str = "high", agent: str = "security") -> dict:
    return {
        "severity": severity,
        "agent": agent,
        "line": line,
        "rule": "r",
        "message": "m",
        "source": "llm",
    }


def row(item_id: str, expected: str, findings: list[dict] | None) -> Prediction:
    return Prediction(
        item_id=item_id,
        rerun=0,
        output=None if findings is None else json.dumps(findings),
        expected=expected,
        latency_s=1.0,
    )


class TestFindingsScorer:
    @staticmethod
    def score(rows: list[Prediction], **config):
        node = FindingsScorerNode("findings", FindingsScorerConfig(**config))
        predictions = Predictions(
            model="m", prompt="p", dataset_hash="h", reruns=1, rows=rows
        )
        out = asyncio.run(node.run({"predictions": predictions}, None))
        return out["security_recall"], out["finding_precision"]

    def test_lines_within_one_count_and_others_do_not(self):
        recall, precision = self.score(
            [
                row("a", "4,9", [finding(5), finding(20)]),
                row("b", "", [finding(2)]),
                row("c", "3", []),
            ]
        )

        assert (recall.k, recall.n) == (1, 3)
        assert (precision.k, precision.n) == (1, 3)

    def test_low_severity_and_other_categories_do_not_count(self):
        recall, precision = self.score(
            [row("a", "1", [finding(1, "low"), finding(1, agent="style")])]
        )

        assert (recall.k, precision.n) == (0, 0)
        recall, _ = self.score([row("a", "1", [finding(1, "low")])], min_severity="low")
        assert recall.k == 1

    def test_failed_review_misses_its_lines(self):
        recall, precision = self.score([row("a", "2,7", None)])

        assert (recall.k, recall.n, precision.n) == (0, 2, 0)

    def test_expected_lines_must_be_numbers(self):
        with pytest.raises(ValueError, match="expected lines must be numbers"):
            self.score([row("a", "line four", [])])


class FakeReviewLab:
    """Model "good" names each expected line as a high security finding;
    "blind" names none. The tools find nothing."""

    def __init__(self) -> None:
        self.truth = {item["code"]: item["security_lines"] for item in GOLDEN}
        self.bodies: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        lines = [int(x) for x in self.truth[body["code_snippet"]].split(",") if x]
        findings = [finding(line) for line in lines] if body["model"] == "good" else []
        return httpx.Response(
            200, json={"review": "ok", "model": body["model"], "findings": findings}
        )

    def client(self) -> LabClient:
        urls = {lab: default for lab, (_, default) in LabClient.LABS.items()}
        return LabClient(urls, transport=httpx.MockTransport(self.handle))


class TestCodeGate:
    def test_reviewer_versions_pass_and_fail_on_the_golden_set(self, tmp_path):
        lab = FakeReviewLab()
        catalog = StudioCatalog.build(
            {"lab_client": lab.client(), "datasets_dir": str(ROOT / "datasets")}
        )
        with StudioTestClient.admin(
            tmp_path,
            catalog,
            datasets_dir=str(ROOT / "datasets"),
            suites_dir=str(ROOT / "suites"),
        ) as (admin, studio):
            admin.post("/api/v1/teams", json={"slug": "platform", "name": "Platform"})
            StudioTestClient.join(admin, "platform")
            admin.post(
                "/api/v1/teams/platform/agents",
                json={"slug": "reviewer", "type": "code"},
            )
            verdicts = {}
            for model in ("good", "blind"):
                spec = {
                    "model": model,
                    "prompt": {"name": "rules", "template": "Flag every use of eval."},
                }
                number = admin.post(f"{AGENT}/versions", json=spec).json()["number"]
                started = admin.post(
                    f"{AGENT}/versions/{number}/gates", json={"baseline": None}
                )
                assert started.status_code == 202, started.text
                admin.portal.call(studio.runs.wait_idle)
                verdicts[model] = admin.get(
                    f"/api/v1/gates/{started.json()['id']}"
                ).json()

        good, blind = verdicts["good"], verdicts["blind"]
        assert good["suite"] == "code@1"
        assert good["verdict"] == "PASS", good["summary"]
        rates = {rate["name"]: rate for rate in good["summary"]["rates"]}
        assert rates["security_recall"]["k"] == rates["security_recall"]["n"] == 36
        assert blind["verdict"] == "FAIL"
        assert len(lab.bodies) == 100
        assert lab.bodies[0]["instructions"] == "Flag every use of eval."
