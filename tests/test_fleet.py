import pytest
from fastapi.testclient import TestClient
from gate_setup import AGENT, PASSWORD, GateStudio
from studio_client import StudioTestClient


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class TestFleet:
    def test_production_then_candidates_with_their_latest_gate(self, gates):
        good = gates.version("good")
        gates.gate(good)
        gates.promote(good)
        bad = gates.version("bad")
        gates.gate(bad)
        gates.users["lead"].post(
            f"{AGENT}/versions/{bad}/stage", json={"stage": "candidate"}
        )

        fleet = gates.users["viewer"].get("/api/v1/fleet").json()

        assert [(e["ref"], e["stage"]) for e in fleet] == [
            ("support/triage@v1", "production"),
            ("support/triage@v2", "candidate"),
        ]
        assert fleet[0]["gate"]["verdict"] == "PASS"
        assert fleet[1]["gate"]["verdict"] == "FAIL"
        assert fleet[1]["model"] == "bad"

    def test_agent_without_release_shows_its_latest_version(self, gates):
        gates.version("good")
        gates.version("bad")
        fleet = gates.admin.get("/api/v1/fleet").json()
        assert [(e["ref"], e["stage"], e["gate"]) for e in fleet] == [
            ("support/triage@v2", "dev", None)
        ]

    def test_user_without_a_team_sees_no_agents(self, gates):
        gates.version("good")
        gates.admin.post(
            "/api/v1/users", json={"username": "outsider", "password": PASSWORD}
        )
        outsider = TestClient(gates.admin.app)
        StudioTestClient.sign_in(outsider, "outsider", PASSWORD)
        assert outsider.get("/api/v1/fleet").json() == []

    def test_needs_sign_in(self, gates):
        assert TestClient(gates.admin.app).get("/api/v1/fleet").status_code == 401


class TestSystemAndUsers:
    def test_status_reports_executor_gateway_and_queue(self, gates):
        status = gates.users["viewer"].get("/api/v1/system/status").json()
        assert status["executor"] == "inline"
        # No gateway runs in the tests: the status says so instead of failing.
        assert status["gateway"]["reachable"] is False
        assert status["runs"] == {"waiting": 0, "running": 0}

    def test_only_admins_list_users(self, gates):
        users = gates.admin.get("/api/v1/users").json()
        assert [user["username"] for user in users] == ["admin", "lead", "viewer"]
        assert gates.users["lead"].get("/api/v1/users").status_code == 403
