import shutil
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient
from gate_setup import AGENT, PASSWORD, GateStudio
from studio_client import StudioTestClient

from evenbeam.demo.fleet import FleetSeeder
from evenbeam.demo.models import DemoData, DemoTeam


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

    def test_a_newer_version_that_failed_is_named(self, gates):
        good = gates.version("good")
        gates.gate(good)
        gates.promote(good)
        bad = gates.version("bad")
        gates.gate(bad)

        (live,) = gates.admin.get("/api/v1/fleet").json()

        assert live["ref"] == "support/triage@v1"
        assert live["failed_newest"]["ref"] == "support/triage@v2"
        assert live["failed_newest"]["gate"]["verdict"] == "FAIL"

        # A new version without a gate: nothing failed yet.
        gates.version("other")
        (live,) = gates.admin.get("/api/v1/fleet").json()
        assert live["failed_newest"] is None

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

    def test_model_list_is_empty_without_a_gateway(self, gates):
        body = gates.users["viewer"].get("/api/v1/models").json()
        assert body == {"models": [], "reachable": False, "details": []}

    def test_only_admins_list_users(self, gates):
        users = gates.admin.get("/api/v1/users").json()
        assert [user["username"] for user in users] == ["admin", "lead", "viewer"]
        assert gates.users["lead"].get("/api/v1/users").status_code == 403


class TestRecentGatesAndSuites:
    def test_recent_gates_newest_first_for_readers_only(self, gates):
        first = gates.gate(gates.version("good"))
        second = gates.gate(gates.version("bad"))

        recent = gates.users["viewer"].get("/api/v1/gates").json()
        assert [g["id"] for g in recent] == [second["id"], first["id"]]
        assert (
            gates.admin.get("/api/v1/gates", params={"limit": 1}).json()[0]["id"]
            == second["id"]
        )

        gates.admin.post(
            "/api/v1/users", json={"username": "outsider", "password": PASSWORD}
        )
        outsider = TestClient(gates.admin.app)
        StudioTestClient.sign_in(outsider, "outsider", PASSWORD)
        assert outsider.get("/api/v1/gates").json() == []

    def test_times_carry_their_utc_offset(self, gates):
        # SQLite drops the zone; browsers read a bare time as local time.
        gates.gate(gates.version("good"))
        gate = gates.admin.get("/api/v1/gates").json()[0]
        version = gates.admin.get(AGENT + "/versions").json()[0]
        assert gate["created_at"].endswith("Z")
        assert version["created_at"].endswith("Z")

    def test_suite_detail_carries_its_hash(self, gates):
        detail = gates.users["viewer"].get("/api/v1/suites/tickets").json()
        assert detail["name"] == "tickets"
        assert detail["suite"]["checks"]["match"] == {"min_ci_lower": 0.6}
        assert len(detail["suite_hash"]) == 64
        gate = gates.gate(gates.version("good"))
        assert gate["suite_hash"] == detail["suite_hash"]
        assert gates.admin.get("/api/v1/suites/missing").status_code == 404


class TicketFleetSeeder(FleetSeeder):
    """The demo fleet on the test suite: extraction agents only."""

    TYPES: ClassVar[tuple[str, ...]] = ("extraction",)
    PROMPT: ClassVar[dict[str, str]] = {"extraction": "Ticket: {text}"}


class TestFleetPages:
    def seed(self, gates, folder, size: int) -> list[str]:
        shutil.copy(
            folder / "suites" / "tickets.yaml", folder / "suites" / "extraction.yaml"
        )
        data = DemoData(
            team=DemoTeam(slug="support", name="Support"), users=[], agents=[]
        )
        log = TicketFleetSeeder(gates.admin, data, size, "good").seed()
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        return log

    def test_the_demo_fleet_gets_one_gate_per_agent(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            first = self.seed(gates, tmp_path, 3)
            second = self.seed(gates, tmp_path, 3)
            fleet = gates.admin.get("/api/v1/fleet", params={"verdict": "PASS"})
        assert first[0].startswith("support/fleet-001@v1: created, gate #")
        assert all(line.endswith("exists") for line in second)
        assert fleet.headers["X-Total-Count"] == "3"

    def test_filters_and_pages(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            self.seed(gates, tmp_path, 3)
            gates.version("bad")
            page = gates.admin.get("/api/v1/fleet", params={"offset": 1, "limit": 2})
            no_gate = gates.admin.get("/api/v1/fleet", params={"verdict": "none"})
            chat = gates.admin.get("/api/v1/fleet", params={"agent_type": "chat"})
        assert page.headers["X-Total-Count"] == "4"
        assert [e["agent"] for e in page.json()] == ["fleet-002", "fleet-003"]
        assert [e["ref"] for e in no_gate.json()] == ["support/triage@v1"]
        assert chat.json() == []


class TestGateList:
    def test_pages_and_filters(self, tmp_path):
        """The header counts every match, not only the page."""
        with GateStudio.open(tmp_path) as gates:
            good, bad = gates.version("good"), gates.version("bad")
            first = gates.gate(good)["id"]
            second = gates.gate(bad)["id"]
            third = gates.gate(good, force=True)["id"]

            def listed(**params):
                response = gates.users["viewer"].get("/api/v1/gates", params=params)
                assert response.status_code == 200, response.text
                ids = [gate["id"] for gate in response.json()]
                return ids, response.headers["X-Total-Count"]

            page = listed(limit=2)
            rest = listed(limit=2, offset=2)
            failed = listed(
                verdict=gates.admin.get(f"/api/v1/gates/{second}").json()["verdict"]
            )
            by_agent = listed(agent="TRI")
            no_agent = listed(agent="%")
            nightly = listed(trigger="nightly")
            runs = gates.admin.get(
                "/api/v1/runs", params={"limit": 1, "offset": 1, "project": "support"}
            )
        assert page == ([third, second], "3")
        assert rest == ([first], "3")
        assert failed == ([second], "1")
        assert by_agent[1] == "3"
        assert no_agent == ([], "0")
        assert nightly == ([], "0")
        assert (len(runs.json()), runs.headers["X-Total-Count"]) == (1, "3")
