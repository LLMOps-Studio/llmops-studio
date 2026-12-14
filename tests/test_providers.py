"""Providers page of the platform admin, and the tokens and cost of runs."""

import asyncio

import pytest
from gate_setup import GateStudio

from llmops_studio.engine import NodeRunStatus
from llmops_studio.nodes.checks import LatencyProfileNode
from llmops_studio.nodes.payloads import Prediction, Predictions
from llmops_studio.providers import GatewayAdminClient
from llmops_studio.runs import NodeRunRecord
from llmops_studio.runs.usage import UsageMeter

ADMIN = "/api/v1/admin"


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class TestProviderPage:
    def test_admin_sees_key_status_and_egress(self, gates):
        report = gates.admin.get(f"{ADMIN}/providers").json()

        groq = next(item for item in report["providers"] if item["name"] == "groq")
        assert groq["key_set"] is True and groq["allowed"] is True
        assert report["allowlist"] == ["api.groq.com"]

    def test_only_a_platform_admin(self, gates):
        lead = gates.users["lead"]

        assert lead.get(f"{ADMIN}/providers").status_code == 403
        assert lead.put(f"{ADMIN}/egress", json={"allowlist": []}).status_code == 403
        assert lead.get(f"{ADMIN}/prices").status_code == 403
        assert lead.put(f"{ADMIN}/prices", json={"prices": []}).status_code == 403

    def test_allowlist_change_is_audited(self, gates):
        report = gates.admin.put(
            f"{ADMIN}/egress", json={"allowlist": [], "reason": "no remote calls"}
        ).json()

        groq = next(item for item in report["providers"] if item["name"] == "groq")
        assert groq["allowed"] is False
        (entry,) = gates.admin.get("/api/v1/audit?action=gateway.egress").json()
        assert entry["reason"] == "no remote calls"
        assert entry["detail"] == {"before": ["api.groq.com"], "after": []}

    def test_prices_are_kept_and_audited(self, gates):
        body = {"prices": [{"provider": "groq", "input_per_million": 0.29}]}
        gates.admin.put(f"{ADMIN}/prices", json=body)
        gates.admin.put(
            f"{ADMIN}/prices",
            json={"prices": [{"provider": "ollama", "output_per_million": 1}]},
        )

        prices = gates.admin.get(f"{ADMIN}/prices").json()["prices"]
        assert [(p["provider"], p["input_per_million"]) for p in prices] == [
            ("groq", 0.29),
            ("ollama", 0.0),
        ]
        assert len(gates.admin.get("/api/v1/audit?action=provider.prices").json()) == 2

    def test_negative_price_is_refused(self, gates):
        body = {"prices": [{"provider": "groq", "input_per_million": -1}]}
        assert gates.admin.put(f"{ADMIN}/prices", json=body).status_code == 422

    def test_key_file_is_read_and_a_missing_key_is_a_clear_error(self, tmp_path):
        key_file = tmp_path / "studio-admin.env"
        key_file.write_text("LLM_API_KEY=llk_abc\n")

        assert GatewayAdminClient.read_key(str(key_file)) == "llk_abc"
        assert GatewayAdminClient.read_key(str(tmp_path / "none.env")) is None


class TestUsage:
    def test_gate_counts_tokens_per_model(self, gates):
        gate = gates.gate(gates.version("good"))

        usage = gate["usage"]
        (model,) = [m for m in usage["models"] if m["model"] == "good"]
        assert model["provider"] == "ollama"
        assert model["prompt_tokens"] == 20 * model["calls"]
        assert model["completion_tokens"] == 8 * model["calls"]
        assert model["cost"] is None and usage["cost"] is None

    def test_cost_from_the_price_of_the_provider(self, gates):
        gates.admin.put(
            f"{ADMIN}/prices",
            json={
                "prices": [
                    {
                        "provider": "ollama",
                        "input_per_million": 1.0,
                        "output_per_million": 2.0,
                    }
                ]
            },
        )
        gate = gates.gate(gates.version("good"))

        usage = gate["usage"]
        expected = (
            usage["prompt_tokens"] * 1.0 + usage["completion_tokens"] * 2.0
        ) / 1e6
        assert usage["cost"] == pytest.approx(expected)
        run = gates.admin.get(f"/api/v1/runs/{gate['run_id']}").json()
        assert run["usage"]["cost"] == pytest.approx(expected)


class TestUsageMeter:
    @staticmethod
    def node(outputs: dict) -> NodeRunRecord:
        return NodeRunRecord(
            node_id="n",
            node_type="t",
            status=NodeRunStatus.SUCCEEDED,
            attempts=1,
            started_at=None,
            finished_at=None,
            duration_s=None,
            outputs=outputs,
            error_type=None,
            error_message=None,
        )

    def test_judge_tokens_of_the_rag_lab_and_calls_without_tokens(self):
        rag = {
            "result": {
                "lab": "rag",
                "endpoint": "/benchmark",
                "data": {
                    "results": [
                        {
                            "judge_model": "judge",
                            "judge_calls": 4,
                            "judge_prompt_tokens": 100,
                        },
                        {
                            "judge_model": "judge",
                            "judge_calls": 2,
                            "judge_completion_tokens": 9,
                        },
                    ]
                },
            }
        }
        generate = {
            "predictions": {
                "model": "m",
                "rows": [
                    {"prompt_tokens": 5, "completion_tokens": 1},
                    {"prompt_tokens": None, "completion_tokens": None},
                ],
            }
        }

        usage = UsageMeter().count([self.node(rag), self.node(generate)])

        by_model = {m.model: m for m in usage.models}
        assert (by_model["judge"].calls, by_model["judge"].prompt_tokens) == (6, 100)
        assert by_model["judge"].completion_tokens == 9
        assert (by_model["m"].calls, by_model["m"].prompt_tokens) == (1, 5)
        assert (usage.prompt_tokens, usage.completion_tokens) == (105, 10)

    def test_no_counted_call_gives_none(self):
        assert UsageMeter().count([self.node({"rate": {"value": 1}})]) is None


class TestTimeToFirstToken:
    def test_latency_profile_reports_ttft_of_the_calls_that_have_it(self):
        rows = [
            Prediction(
                item_id=str(i),
                rerun=0,
                output="x",
                expected=None,
                latency_s=1.0,
                ttft_s=ttft,
                completion_tokens=10,
            )
            for i, ttft in enumerate([0.1, 0.3, None])
        ]
        predictions = Predictions(
            model="m", prompt="p", dataset_hash="h", reruns=1, rows=rows
        )

        latency = asyncio.run(
            LatencyProfileNode("latency", LatencyProfileNode.config_model()).run(
                {"predictions": predictions}, None
            )
        )["latency"]

        assert latency.ttft_n == 2
        assert latency.ttft_p50 == pytest.approx(0.2)
        assert latency.tokens_per_s == pytest.approx(10.0)
