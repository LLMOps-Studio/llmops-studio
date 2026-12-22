"""Team invite links: a lead shares one link; each person signs up with it
and joins the team (and a project) with the link's roles."""

import pytest
from fastapi.testclient import TestClient
from studio_client import StudioTestClient
from team_world import PASSWORD, Team


@pytest.fixture
def team(tmp_path):
    with StudioTestClient.admin(tmp_path) as (admin, _studio):
        yield Team(admin)


class InviteFlow:
    """Calls of the person who opens a link: no session before the sign-up."""

    def __init__(self, team: Team) -> None:
        self.team = team

    def make(self, by: str = "lena", **body) -> dict:
        response = self.team[by].post("/api/v1/teams/support/invites", json=body)
        assert response.status_code == 201, response.text
        return response.json()

    def guest(self) -> TestClient:
        return TestClient(self.team.admin.app)

    def accept(self, token: str, username: str, client: TestClient | None = None):
        client = client or self.guest()
        return client.post(
            f"/api/v1/invites/{token}/accept",
            json={"username": username, "password": PASSWORD},
        )


@pytest.fixture
def flow(team):
    return InviteFlow(team)


class TestInviteLinks:
    def test_sign_up_joins_team_and_project_and_signs_in(self, flow):
        made = flow.make(role="engineer", project="triage", project_role="reviewer")
        guest = flow.guest()

        preview = guest.get(f"/api/v1/invites/{made['token']}").json()
        assert preview["team_name"] == "Support"
        assert preview["project_role"] == "reviewer"

        response = flow.accept(made["token"], "zeynep", guest)
        assert response.status_code == 201, response.text
        assert response.json()["roles"] == {"support": "engineer"}
        assert response.json()["project_roles"] == {"triage": "reviewer"}
        # The response set the session cookie.
        assert guest.get("/api/v1/me").json()["username"] == "zeynep"

    def test_link_stops_after_max_uses(self, flow):
        made = flow.make(max_uses=1)

        assert flow.accept(made["token"], "first").status_code == 201
        assert flow.accept(made["token"], "second").status_code == 404
        listed = flow.team["lena"].get("/api/v1/teams/support/invites").json()
        assert listed[0]["uses"] == 1 and listed[0]["active"] is False

    def test_taken_username_does_not_use_the_link(self, flow):
        made = flow.make(max_uses=1)

        assert flow.accept(made["token"], "can").status_code == 409
        assert flow.accept(made["token"], "fresh").status_code == 201

    def test_revoked_link_does_not_work(self, flow):
        made = flow.make()
        prefix = made["invite"]["prefix"]

        revoked = flow.team["lena"].delete(f"/api/v1/teams/support/invites/{prefix}")
        assert revoked.status_code == 204
        assert flow.guest().get(f"/api/v1/invites/{made['token']}").status_code == 404
        assert flow.accept(made["token"], "late").status_code == 404

    def test_only_team_leads_and_admins_make_links(self, flow):
        engineer = flow.team["can"].post("/api/v1/teams/support/invites", json={})
        other_lead = flow.team["burak"].post("/api/v1/teams/support/invites", json={})

        assert engineer.status_code == 403
        assert other_lead.status_code == 403
        assert flow.make(by="admin")["invite"]["created_by"] == "admin"

    def test_project_must_belong_to_the_team(self, flow):
        response = flow.team["admin"].post(
            "/api/v1/teams/knowledge/invites",
            json={"project": "triage", "project_role": "viewer"},
        )
        assert response.status_code == 404

    def test_wrong_tokens_are_throttled(self, flow):
        guest = flow.guest()
        codes = [
            flow.accept("bad.token", f"user{n}", guest).status_code for n in range(6)
        ]

        assert codes[:5] == [404] * 5
        assert codes[5] == 429

    def test_each_step_is_audited(self, flow):
        made = flow.make()
        flow.accept(made["token"], "audited")

        actions = {e["action"] for e in flow.team.admin.get("/api/v1/audit").json()}
        assert {"invite.create", "invite.accept"} <= actions
