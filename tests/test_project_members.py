"""Project members: a team member opens a team project only with a project
role; a team lead opens every project of the team (S3, S17, S19)."""

import pytest
from fastapi.testclient import TestClient
from studio_client import StudioTestClient
from team_world import AGENT, Team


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


class TestProjectKeys:
    """S15: a CI key of one project works there only, with at most its role."""

    @staticmethod
    def key(client: TestClient, **body) -> TestClient:
        created = client.post("/api/v1/me/api-keys", json={"name": "ci", **body})
        assert created.status_code == 201, created.text
        bearer = TestClient(client.app)
        bearer.headers["Authorization"] = f"Bearer {created.json()['key']}"
        return bearer

    def test_key_works_in_its_project_only(self, team):
        team.give("support", "can", "engineer")
        team.give("triage", "can", "engineer")
        ci = self.key(team["can"], project="support")

        assert (
            ci.get("/api/v1/agents", params={"project": "support"}).status_code == 200
        )
        assert ci.get("/api/v1/agents", params={"project": "triage"}).status_code == 404
        assert [a["project"] for a in ci.get("/api/v1/agents").json()] == ["support"]

    def test_key_role_caps_what_it_may_do(self, team):
        team.give("support", "can", "engineer")
        ci = self.key(team["can"], project="support", role="viewer")

        other = {"slug": "other", "type": "chat"}
        created = ci.post("/api/v1/agents", params={"project": "support"}, json=other)
        assert created.status_code == 403

    def test_key_cannot_have_more_than_the_user(self, team):
        team.give("support", "murat", "reviewer")

        response = team["murat"].post(
            "/api/v1/me/api-keys",
            json={"name": "ci", "project": "support", "role": "engineer"},
        )
        assert response.status_code == 403
        listed = team["murat"].get("/api/v1/me/api-keys").json()
        assert listed == []

    def test_admin_project_key_is_not_an_admin_key(self, team):
        team.admin.post("/api/v1/projects", json={"slug": "adm-lab", "name": "Lab"})
        ci = self.key(team.admin, project="adm-lab")

        assert ci.get("/api/v1/users").status_code == 403
