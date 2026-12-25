"""Changes of an admin that need no restart: keys, models, Ollama, egress
mode, nightly hour and run limits; and the Try models question."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from gate_setup import GateStudio

from evenbeam.client.gateway import GatewayChatClient
from evenbeam.providers import GatewayAdminClient, GatewayRefusedError

ADMIN = "/api/v1/admin"
KEY = "gsk_a_secret_of_the_admin"
OPERATION = {
    "nightly_on": True,
    "nightly_hour_utc": 5,
    "max_running": 6,
    "max_running_per_project": 3,
    "proof_hours": 50,
    "max_age_days": 14,
    "morning_hour_utc": 7,
    "public_url": "https://evenbeam.example.com",
}


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class TestProviderChanges:
    def test_a_key_goes_to_the_gateway_and_nowhere_else(self, gates):
        answer = gates.admin.put(f"{ADMIN}/providers/groq/key", json={"key": KEY})

        assert answer.status_code == 200 and KEY not in answer.text
        assert gates.studio.providers.admin.keys == {"groq": KEY}
        audit = gates.admin.get("/api/v1/audit?action=provider.key.set")
        assert audit.json()[0]["target"] == "provider:groq"
        assert KEY not in audit.text

        gates.admin.delete(f"{ADMIN}/providers/groq/key")
        assert gates.studio.providers.admin.keys == {}

    def test_a_server_and_a_model_are_added_and_removed(self, gates):
        url = {"base_url": "http://192.168.1.9:8000/v1"}
        gates.admin.put(f"{ADMIN}/providers/vllm", json=url)
        model = {"name": "org/mine", "provider": "vllm", "model": "org/mine-3b"}
        report = gates.admin.post(f"{ADMIN}/models", json=model).json()
        assert report["models"] == [{**model, "added": True}]
        assert [p["name"] for p in report["providers"] if p["added"]] == ["vllm"]

        assert gates.admin.delete(f"{ADMIN}/models/org/mine").json()["models"] == []
        report = gates.admin.delete(f"{ADMIN}/providers/vllm").json()
        assert not any(p["added"] for p in report["providers"])

    def test_the_egress_mode_changes_and_the_list_stays(self, gates):
        body = {"mode": "local-only", "reason": "audit week"}
        report = gates.admin.put(f"{ADMIN}/egress", json=body).json()

        assert report["egress_mode"] == "local-only"
        assert report["allowlist"] == ["api.groq.com"]
        (entry,) = gates.admin.get("/api/v1/audit?action=gateway.egress").json()
        assert entry["detail"]["mode"] == ["allowlist", "local-only"]

    def test_the_ollama_address_changes(self, gates):
        url = "http://host.docker.internal:11434"
        report = gates.admin.put(f"{ADMIN}/ollama", json={"url": url}).json()
        assert report["url"] == url and report["changed"] is True
        assert gates.admin.get(f"{ADMIN}/ollama").json()["url"] == url

    def test_only_a_platform_admin(self, gates):
        lead = gates.users["lead"]
        calls = [
            ("PUT", "providers/groq/key", {"key": KEY}),
            ("DELETE", "providers/groq/key", None),
            ("PUT", "providers/vllm", {"base_url": "http://vllm/v1"}),
            ("DELETE", "providers/vllm", None),
            ("GET", "providers/groq/models", None),
            ("POST", "models", {"name": "m", "provider": "groq", "model": "m"}),
            ("DELETE", "models/m", None),
            ("GET", "ollama", None),
            ("PUT", "ollama", {"url": None}),
            ("GET", "operation", None),
            ("PUT", "operation", OPERATION),
        ]
        for method, path, body in calls:
            answer = lead.request(method, f"{ADMIN}/{path}", json=body)
            assert answer.status_code == 403, (method, path)


class TestGatewayAnswers:
    """What the gateway refuses reaches the user as a reason."""

    @staticmethod
    def client(status: int, body: object) -> GatewayAdminClient:
        answer = httpx.MockTransport(lambda _: httpx.Response(status, json=body))
        return GatewayAdminClient("http://gateway", "llk_x", answer)

    async def _error(self, status: int, code: str) -> GatewayRefusedError:
        body = {"error": {"code": code, "message": "because"}}
        with pytest.raises(GatewayRefusedError) as caught:
            await self.client(status, body).set_ollama("http://x:1")
        return caught.value

    @pytest.mark.parametrize(
        ("given", "expected"), [(409, 409), (422, 422), (401, 502), (403, 502)]
    )
    def test_the_status_never_looks_like_a_sign_out(self, gates, given, expected):
        error = gates.admin.portal.call(self._error, given, "why")
        assert (error.status, error.code, error.message) == (expected, "why", "because")


class TestOperation:
    def test_values_change_without_a_restart(self, gates):
        first = gates.admin.get(f"{ADMIN}/operation").json()
        assert first["nightly_hour_utc"] == 2

        gates.admin.put(f"{ADMIN}/operation", json=OPERATION)

        assert gates.admin.get(f"{ADMIN}/operation").json() == OPERATION
        portal, operation = gates.admin.portal, gates.studio.operation
        assert portal.call(operation.limits) == (6, 3)
        five = datetime(2026, 12, 24, 5, 0, tzinfo=UTC)
        assert portal.call(operation.is_night, five) is True
        assert portal.call(operation.is_night, five.replace(hour=2)) is False
        (entry,) = gates.admin.get("/api/v1/audit?action=operation.settings").json()
        assert entry["detail"]["before"]["nightly_hour_utc"] == 2

    def test_the_nightly_check_can_be_off(self, gates):
        gates.admin.put(f"{ADMIN}/operation", json={**OPERATION, "nightly_on": False})
        portal, operation = gates.admin.portal, gates.studio.operation
        five = datetime(2026, 12, 24, 5, 0, tzinfo=UTC)
        assert portal.call(operation.is_night, five) is False
        # Only a gate renews the proof now, so it is good for longer.
        days = OPERATION.get("max_age_days", 7)
        assert portal.call(operation.proof_for) == timedelta(days=days)
        status = gates.admin.get("/api/v1/system/status").json()
        assert status["nightly_on"] is False

    def test_the_queue_uses_the_new_limits(self, gates):
        gates.admin.put(f"{ADMIN}/operation", json=OPERATION)
        gates.admin.portal.call(gates.studio.queue.dispatch)
        assert gates.studio.queue._max_running == 6

    def test_a_wrong_hour_is_refused(self, gates):
        body = {**OPERATION, "nightly_hour_utc": 24}
        assert gates.admin.put(f"{ADMIN}/operation", json=body).status_code == 422


class TestTry:
    TRY = "/api/v1/projects/support/try"

    @pytest.fixture(autouse=True)
    def _models(self, gates):
        gates.studio.trials.chat_client = gates.models

    def test_one_question_gives_an_answer_with_its_speed(self, gates):
        body = {"model": "good", "question": "ticket #1", "system": "Label it."}
        answer = gates.admin.post(self.TRY, json=body).json()

        assert answer["output"] == '{"label": "refund"}'
        assert answer["latency_s"] == 0.2
        assert answer["tokens_per_s"] == 40.0
        assert gates.admin.get("/api/v1/runs").json() == []

    def test_it_counts_in_the_daily_limits(self, gates):
        limits = {"requests_per_day": 1, "tokens_per_day": None}
        gates.admin.put(f"{ADMIN}/projects/support/quota", json=limits)
        body = {"model": "good", "question": "ticket #1"}

        assert gates.admin.post(self.TRY, json=body).status_code == 200
        assert gates.admin.post(self.TRY, json=body).status_code == 429

    def test_a_provider_that_the_project_may_not_use(self, gates):
        limited = {"projects": []}
        gates.admin.put(f"{ADMIN}/provider-access/ollama", json=limited)
        body = {"model": "good", "question": "ticket #1"}
        assert gates.admin.post(self.TRY, json=body).status_code == 403

    def test_a_viewer_does_not_use_models(self, gates):
        body = {"model": "good", "question": "ticket #1"}
        assert gates.users["viewer"].post(self.TRY, json=body).status_code == 403

    def test_a_model_that_is_down_is_a_clear_error(self, gates):
        body = {"model": "down", "question": "ticket #1"}
        answer = gates.admin.post(self.TRY, json=body)
        assert answer.status_code == 502
        assert "'down' did not answer" in answer.json()["error"]["message"]

    def test_the_reason_of_the_gateway_is_shown(self, gates):
        refused = {"error": {"code": "egress_blocked", "message": "groq is blocked"}}
        gates.studio.trials.chat_client = GatewayChatClient(
            "http://gateway",
            transport=httpx.MockTransport(lambda _: httpx.Response(403, json=refused)),
        )
        body = {"model": "good", "question": "hi"}
        answer = gates.admin.post(self.TRY, json=body)
        assert answer.status_code == 502
        assert answer.json()["error"]["message"] == "groq is blocked"
