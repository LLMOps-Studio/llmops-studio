"""Project members: a team member opens a team project only with a project
role; a team lead opens every project of the team (S3, S17, S19)."""

import pytest
from fastapi.testclient import TestClient
from studio_client import StudioTestClient

PASSWORD = "a-long-password-1"
AGENT = {"slug": "bot", "type": "chat"}


class Team:
    """Team "support" with the projects "support" (made with the team) and
    "triage". lena leads the team; can, murat and ali are members without a
    project role; burak is in team "knowledge"."""

    def __init__(self, admin: TestClient) -> None:
        self.admin = admin
        self.clients: dict[str, TestClient] = {"admin": admin}
        admin.post("/api/v1/teams", json={"slug": "support", "name": "Support"})
        admin.post("/api/v1/teams", json={"slug": "knowledge", "name": "Knowledge"})
        for username, team, role in (
            ("lena", "support", "lead"),
            ("can", "support", "engineer"),
            ("murat", "support", "engineer"),
            ("ali", "support", "engineer"),
            ("burak", "knowledge", "lead"),
        ):
            admin.post(
                "/api/v1/users", json={"username": username, "password": PASSWORD}
            )
            admin.put(f"/api/v1/teams/{team}/members/{username}", json={"role": role})
            client = TestClient(admin.app)
            StudioTestClient.sign_in(client, username, PASSWORD)
            self.clients[username] = client
        lena = self.clients["lena"]
        lena.post(
            "/api/v1/projects",
            json={"slug": "triage", "name": "Triage", "team": "support"},
        )
        lena.post("/api/v1/agents", params={"project": "support"}, json=AGENT)

    def __getitem__(self, username: str) -> TestClient:
        return self.clients[username]

    def give(self, project: str, username: str, role: str) -> int:
        return (
            self.clients["lena"]
            .put(f"/api/v1/projects/{project}/members/{username}", json={"role": role})
            .status_code
        )


@pytest.fixture
def team(tmp_path):
    with StudioTestClient.admin(tmp_path) as (admin, _studio):
        yield Team(admin)


class TestProjectRoles:
    def test_team_lead_gives_roles_and_each_change_is_audited(self, team):
        assert team.give("support", "can", "engineer") == 200
        assert team.give("triage", "murat", "reviewer") == 200

        members = team["lena"].get("/api/v1/projects/support/members").json()
        assert {m["username"]: (m["role"], m["team_lead"]) for m in members} == {
            "can": ("engineer", False),
            "lena": ("lead", True),
        }
        actions = [
            entry["action"]
            for entry in team.admin.get("/api/v1/audit").json()
            if entry["action"].startswith("project.member")
        ]
        assert actions.count("project.member_set") == 2

    def test_engineer_works_in_own_project_only(self, team):
        team.give("support", "can", "engineer")
        can = team["can"]

        assert (
            can.get("/api/v1/agents", params={"project": "support"}).status_code == 200
        )
        created = can.post("/api/v1/agents", params={"project": "triage"}, json=AGENT)
        assert created.status_code == 403
        assert (
            can.get("/api/v1/agents", params={"project": "triage"}).status_code == 403
        )

    def test_reviewer_reads_but_does_not_change(self, team):
        team.give("support", "murat", "reviewer")
        murat = team["murat"]

        assert (
            murat.get("/api/v1/agents", params={"project": "support"}).status_code
            == 200
        )
        other = {"slug": "other", "type": "chat"}
        created = murat.post(
            "/api/v1/agents", params={"project": "support"}, json=other
        )
        assert created.status_code == 403

    def test_only_project_lead_manages_members(self, team):
        team.give("support", "can", "engineer")

        response = team["can"].put(
            "/api/v1/projects/support/members/ali", json={"role": "viewer"}
        )
        assert response.status_code == 403

    def test_user_outside_the_team_cannot_get_a_role(self, team):
        response = team["lena"].put(
            "/api/v1/projects/support/members/burak", json={"role": "viewer"}
        )
        assert response.status_code == 409

    def test_me_shows_the_project_roles(self, team):
        team.give("triage", "can", "engineer")

        me = team["can"].get("/api/v1/me").json()
        assert me["project_roles"] == {"triage": "engineer"}
        assert "agent.create" in me["project_permissions"]["triage"]


class TestVisibility:
    def test_team_member_without_role_sees_the_name_only(self, team):
        """S19: ali is in the team but in no project."""
        ali = team["ali"]

        listed = {p["slug"]: p["member"] for p in ali.get("/api/v1/projects").json()}
        assert listed["support"] is False
        assert ali.get("/api/v1/projects/support").status_code == 200
        assert (
            ali.get("/api/v1/agents", params={"project": "support"}).status_code == 403
        )
        assert (
            ali.get("/api/v1/agents/bot", params={"project": "support"}).status_code
            == 403
        )
        assert all(a["project"] != "support" for a in ali.get("/api/v1/agents").json())

    def test_user_outside_the_team_gets_404(self, team):
        burak = team["burak"]

        assert burak.get("/api/v1/projects/support").status_code == 404
        assert (
            burak.get("/api/v1/agents", params={"project": "support"}).status_code
            == 404
        )

    def test_leaving_the_team_ends_project_access(self, team):
        """S17: out of the team, out of its projects; the audit stays."""
        team.give("support", "can", "engineer")
        assert (
            team["lena"].delete("/api/v1/teams/support/members/can").status_code == 204
        )

        can = team["can"]
        assert (
            can.get("/api/v1/agents", params={"project": "support"}).status_code == 404
        )
        team.admin.put("/api/v1/teams/support/members/can", json={"role": "engineer"})
        assert (
            can.get("/api/v1/agents", params={"project": "support"}).status_code == 403
        )
        audit = team.admin.get("/api/v1/audit").json()
        assert any(entry["action"] == "project.member_set" for entry in audit)

    def test_removing_the_project_role_keeps_the_team(self, team):
        team.give("support", "can", "engineer")
        assert (
            team["lena"].delete("/api/v1/projects/support/members/can").status_code
            == 204
        )

        can = team["can"]
        assert can.get("/api/v1/projects/support").status_code == 200
        assert (
            can.get("/api/v1/agents", params={"project": "support"}).status_code == 403
        )
