from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from studio_client import StudioTestClient

from llmops_studio.db.tables import AgentVersionRow, GateRunRow
from llmops_studio.server import StudioApp

PASSWORD = "a-long-password-1"
SPEC = {
    "model": "llama3.2:3b",
    "prompt": {"name": "refund", "template": "Ticket: {text}"},
    "params": {"temperature": 0},
}
AGENT = "/api/v1/teams/support/agents/refund-bot"


class GateFixture:
    """Writes a gate result directly; the gate service has its own tests."""

    @staticmethod
    async def record(studio: StudioApp, number: int, verdict: str) -> None:
        async with studio.database.session() as session, session.begin():
            version = await session.scalar(
                select(AgentVersionRow).where(AgentVersionRow.number == number)
            )
            session.add(
                GateRunRow(
                    agent_version_id=version.id,
                    suite="chat@1",
                    suite_hash="0" * 64,
                    verdict=verdict,
                    created_at=datetime.now(UTC),
                )
            )


@pytest.fixture
def team(tmp_path):
    """Team "support" with alice (lead), bob (engineer) and vic (viewer)."""
    with StudioTestClient.admin(tmp_path) as (admin, studio):
        admin.post("/api/v1/teams", json={"slug": "support", "name": "Support"})
        admin.post("/api/v1/teams", json={"slug": "ops", "name": "Ops"})
        clients = {"admin": admin}
        for username, role in (
            ("alice", "lead"),
            ("bob", "engineer"),
            ("vic", "viewer"),
        ):
            admin.post(
                "/api/v1/users", json={"username": username, "password": PASSWORD}
            )
            admin.put(f"/api/v1/teams/support/members/{username}", json={"role": role})
            user = TestClient(admin.app)
            StudioTestClient.sign_in(user, username, PASSWORD)
            clients[username] = user
            if role != "lead":
                # The admin is not in the team; the team lead gives the role.
                assert (
                    clients["alice"]
                    .put(
                        f"/api/v1/projects/support/members/{username}",
                        json={"role": role},
                    )
                    .status_code
                    == 200
                )
        clients["bob"].post(
            "/api/v1/teams/support/agents", json={"slug": "refund-bot", "type": "chat"}
        )
        yield clients, studio


class TestTeams:
    def test_members_and_visibility(self, team):
        clients, _ = team
        teams = clients["admin"].get("/api/v1/teams").json()
        support = next(t for t in teams if t["slug"] == "support")
        assert support["members"] == {
            "alice": "lead",
            "bob": "engineer",
            "vic": "viewer",
        }
        # Members see only their teams.
        assert [t["slug"] for t in clients["vic"].get("/api/v1/teams").json()] == [
            "support"
        ]

    def test_only_admin_creates_teams_and_only_lead_sets_members(self, team):
        clients, _ = team
        assert (
            clients["alice"]
            .post("/api/v1/teams", json={"slug": "x", "name": "X"})
            .status_code
            == 403
        )
        assert (
            clients["bob"]
            .put("/api/v1/teams/support/members/vic", json={"role": "lead"})
            .status_code
            == 403
        )
        assert (
            clients["alice"]
            .put("/api/v1/teams/support/members/vic", json={"role": "engineer"})
            .status_code
            == 200
        )

    def test_no_access_to_another_team(self, team):
        clients, _ = team
        # Another team's projects are hidden, not only closed.
        assert clients["bob"].get("/api/v1/teams/ops/agents").status_code == 404


class TestAgentsAndVersions:
    def test_agent_record(self, team):
        clients, _ = team
        agent = clients["vic"].get(AGENT).json()
        assert agent["type"] == "chat"
        assert agent["owner"] == "bob"
        assert agent["latest"] is None

    def test_viewer_cannot_create(self, team):
        clients, _ = team
        assert clients["vic"].post(AGENT + "/versions", json=SPEC).status_code == 403
        assert (
            clients["vic"]
            .post("/api/v1/teams/support/agents", json={"slug": "x", "type": "rag"})
            .status_code
            == 403
        )

    def test_same_spec_same_version_new_spec_new_version(self, team):
        clients, _ = team
        bob = clients["bob"]
        first = bob.post(AGENT + "/versions", json=SPEC)
        again = bob.post(AGENT + "/versions", json=SPEC)
        changed = bob.post(
            AGENT + "/versions", json={**SPEC, "params": {"temperature": 0.2}}
        )

        assert (
            first.status_code == 201 and first.json()["ref"] == "support/refund-bot@v1"
        )
        assert again.status_code == 200 and again.json()["number"] == 1
        assert again.json()["created"] is False
        assert changed.json()["number"] == 2
        assert changed.json()["content_hash"] != first.json()["content_hash"]

    def test_duplicate_agent_is_409(self, team):
        clients, _ = team
        response = clients["bob"].post(
            "/api/v1/teams/support/agents", json={"slug": "refund-bot", "type": "chat"}
        )
        assert response.status_code == 409


class TestStages:
    def stage(self, client: TestClient, number: int, stage: str, reason: str = ""):
        return client.post(
            f"{AGENT}/versions/{number}/stage", json={"stage": stage, "reason": reason}
        )

    def test_production_needs_a_pass(self, team):
        clients, studio = team
        clients["bob"].post(AGENT + "/versions", json=SPEC)
        assert self.stage(clients["bob"], 1, "candidate").status_code == 200
        # An engineer may not promote; a lead may, but only after a PASS.
        assert self.stage(clients["bob"], 1, "production").status_code == 403
        blocked = self.stage(clients["alice"], 1, "production")
        assert blocked.status_code == 403
        assert "latest gate result is missing" in blocked.json()["error"]["message"]

        clients["admin"].portal.call(GateFixture.record, studio, 1, "FAIL")
        assert "is FAIL" in self.stage(clients["alice"], 1, "production").text

        clients["admin"].portal.call(GateFixture.record, studio, 1, "PASS")
        promoted = self.stage(clients["alice"], 1, "production")
        assert promoted.status_code == 200
        assert promoted.json()["stage"] == "production"
        assert clients["vic"].get(AGENT).json()["production"] == 1

    def test_new_production_retires_the_old_one(self, team):
        clients, studio = team
        bob, alice = clients["bob"], clients["alice"]
        for number, spec in ((1, SPEC), (2, {**SPEC, "model": "qwen2.5:3b"})):
            bob.post(AGENT + "/versions", json=spec)
            self.stage(bob, number, "candidate")
            clients["admin"].portal.call(GateFixture.record, studio, number, "PASS")
            self.stage(alice, number, "production")

        versions = {
            v["number"]: v["stage"] for v in bob.get(AGENT + "/versions").json()
        }
        assert versions == {1: "retired", 2: "production"}

    def test_admin_override_needs_a_reason_and_is_audited(self, team):
        clients, _ = team
        admin = clients["admin"]
        # The admin sees the team's project only as a member; the override
        # comes from the admin flag, not from the team role.
        StudioTestClient.join(admin, "support", role="viewer")
        clients["bob"].post(AGENT + "/versions", json=SPEC)
        self.stage(clients["bob"], 1, "candidate")

        assert self.stage(admin, 1, "production").status_code == 409
        done = self.stage(admin, 1, "production", reason="incident fix, gate next run")
        assert done.status_code == 200

        audit = admin.get("/api/v1/audit?action=version.gate_override").json()
        assert audit[0]["target"] == "version:support/refund-bot@v1"
        assert audit[0]["reason"] == "incident fix, gate next run"

    def test_invalid_transitions_are_409(self, team):
        clients, _ = team
        bob = clients["bob"]
        bob.post(AGENT + "/versions", json=SPEC)
        assert self.stage(bob, 1, "production").status_code == 403  # not a lead
        assert self.stage(clients["alice"], 1, "production").status_code == 409
        assert self.stage(clients["alice"], 1, "retired").status_code == 200
        assert self.stage(bob, 1, "candidate").status_code == 409
