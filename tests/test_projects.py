"""Personal and team projects: who sees what, and the old team addresses."""

import json

import pytest
from fastapi.testclient import TestClient
from studio_client import StudioTestClient

PASSWORD = "a-long-password-1"
SPEC = {"model": "llama3.2:3b", "prompt": {"name": "p", "template": "T: {text}"}}
ROWS = b'{"text": "a", "label": "x"}\n'
LOADER = {
    "name": "load",
    "nodes": [{"id": "load", "type": "dataset_loader", "config": {"sha256": "SHA"}}],
    "edges": [],
}


class World:
    """Team "support" (alice lead, vic viewer), team "ops" (carol lead) and
    elif without a team. Support has an agent, a dataset, a prompt, a
    workflow and a run."""

    def __init__(self, admin: TestClient, studio) -> None:
        self.admin = admin
        self.studio = studio
        self.clients: dict[str, TestClient] = {"admin": admin}
        admin.post("/api/v1/teams", json={"slug": "support", "name": "Support"})
        admin.post("/api/v1/teams", json={"slug": "ops", "name": "Ops"})
        for username, team, role in (
            ("alice", "support", "lead"),
            ("vic", "support", "viewer"),
            ("carol", "ops", "lead"),
            ("elif", None, None),
        ):
            admin.post(
                "/api/v1/users", json={"username": username, "password": PASSWORD}
            )
            if team:
                admin.put(
                    f"/api/v1/teams/{team}/members/{username}", json={"role": role}
                )
                if role != "lead":
                    admin.put(
                        f"/api/v1/projects/{team}/members/{username}",
                        json={"role": role},
                    )
            client = TestClient(admin.app)
            StudioTestClient.sign_in(client, username, PASSWORD)
            self.clients[username] = client
        alice = self.clients["alice"]
        support = {"project": "support"}
        alice.post(
            "/api/v1/agents", params=support, json={"slug": "bot", "type": "chat"}
        )
        alice.post("/api/v1/agents/bot/versions", params=support, json=SPEC)
        dataset = alice.post(
            "/api/v1/assets",
            params=support,
            data={"kind": "dataset", "name": "golden"},
            files={"file": ("golden.jsonl", ROWS)},
        ).json()
        self.dataset_id = dataset["id"]
        self.dataset_version = dataset["latest"]["id"]
        self.sha = dataset["latest"]["sha256"]
        self.prompt_id = alice.post(
            "/api/v1/prompts", params=support, json={"name": "p", "template": "T"}
        ).json()["id"]
        workflow = json.loads(json.dumps(LOADER).replace("SHA", self.sha))
        saved = alice.post(
            "/api/v1/workflows", params=support, json={"workflow": workflow}
        ).json()
        self.workflow_id = saved["id"]
        self.run_id = alice.post(
            "/api/v1/runs", params=support, json={"workflow": workflow}
        ).json()["run_id"]

    def __getitem__(self, username: str) -> TestClient:
        return self.clients[username]


@pytest.fixture
def world(tmp_path):
    uploads = str(tmp_path / "uploads")
    with StudioTestClient.admin(tmp_path, uploads_dir=uploads) as (admin, studio):
        yield World(admin, studio)


class TestVisibility:
    def test_each_user_lists_own_and_team_projects(self, world):
        listed = {
            name: sorted(p["slug"] for p in world[name].get("/api/v1/projects").json())
            for name in ("alice", "carol", "elif", "admin")
        }

        assert listed == {
            "alice": ["alice-personal", "support"],
            "carol": ["carol-personal", "ops"],
            # No team: only the personal project, made at the first sign-in.
            "elif": ["elif-personal"],
            # An admin who is not in a team does not see its projects.
            "admin": ["admin-personal"],
        }

    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/projects/support",
            "/api/v1/agents/bot?project=support",
            "/api/v1/agents/bot/versions?project=support",
            "/api/v1/agents/bot/gate-settings?project=support",
            "/api/v1/assets/{dataset}",
            "/api/v1/assets/{dataset}/versions/1/rows",
            "/api/v1/prompts/{prompt}",
            "/api/v1/workflows/{workflow}",
            "/api/v1/runs/{run}",
            "/api/v1/fleet?project=support",
            "/api/v1/gates?project=support",
        ],
    )
    def test_another_team_gets_404(self, world, path):
        path = path.format(
            dataset=world.dataset_id,
            prompt=world.prompt_id,
            workflow=world.workflow_id,
            run=world.run_id,
        )

        assert world["alice"].get(path).status_code == 200
        for outsider in ("carol", "elif", "admin"):
            response = world[outsider].get(path)
            assert response.status_code == 404, (outsider, response.text)

    def test_an_admin_outside_a_team_learns_only_that_they_are_not_in_it(self, world):
        """An admin sees every team, so the team is no secret; its agents are."""
        path = "/api/v1/teams/support/agents/"
        assert world["alice"].get(path + "bot").status_code == 200
        for outsider in ("carol", "elif"):
            assert world[outsider].get(path + "bot").status_code == 404
        real = world["admin"].get(path + "bot")
        unknown = world["admin"].get(path + "no-such-agent")
        assert real.status_code == unknown.status_code == 403
        assert real.json() == unknown.json()

    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/agents",
            "/api/v1/assets",
            "/api/v1/prompts",
            "/api/v1/workflows",
            "/api/v1/runs",
            "/api/v1/fleet",
            "/api/v1/prompts/in-use",
        ],
    )
    def test_lists_leave_out_other_projects(self, world, path):
        assert world["alice"].get(path).json() != []
        assert world["carol"].get(path).json() == []

    def test_personal_project_is_only_for_its_owner(self, world):
        elif_ = world["elif"]
        elif_.post("/api/v1/agents", json={"slug": "mine", "type": "chat"})

        mine = elif_.get("/api/v1/agents/mine")
        assert mine.status_code == 200
        assert mine.json()["project"] == "elif-personal"
        assert mine.json()["team"] is None
        for other in ("alice", "admin"):
            response = world[other].get("/api/v1/agents/mine?project=elif-personal")
            assert response.status_code == 404, response.text


class TestAddresses:
    def test_old_team_address_and_new_address_give_the_same_agent(self, world):
        alice = world["alice"]
        old = alice.get("/api/v1/teams/support/agents/bot/versions/1").json()
        new = alice.get("/api/v1/agents/bot/versions/1?project=support").json()

        assert old == new
        assert new["ref"] == "support/bot@v1"

    def test_old_address_asks_for_a_project_when_the_team_has_two(self, world):
        alice = world["alice"]
        alice.post(
            "/api/v1/projects",
            json={"slug": "support-2", "name": "Two", "team": "support"},
        )

        assert alice.get("/api/v1/teams/support/agents/bot").status_code == 409
        picked = alice.get("/api/v1/teams/support/agents/bot?project=support")
        assert picked.status_code == 200

    def test_old_address_refuses_a_project_of_another_team(self, world):
        carol = world["carol"]
        response = carol.get("/api/v1/teams/ops/agents/bot?project=support")

        assert response.status_code == 404


class TestProjectWrites:
    def test_team_project_needs_membership_and_engineer(self, world):
        body = {"slug": "new-one", "name": "New", "team": "support"}

        assert world["carol"].post("/api/v1/projects", json=body).status_code == 404
        assert world["vic"].post("/api/v1/projects", json=body).status_code == 403
        created = world["alice"].post("/api/v1/projects", json=body)
        assert created.status_code == 201
        assert created.json()["kind"] == "team"
        assert world["alice"].post("/api/v1/projects", json=body).status_code == 409

    def test_personal_project_and_counts(self, world):
        created = (
            world["elif"]
            .post("/api/v1/projects", json={"slug": "docs-rag", "name": "Docs"})
            .json()
        )

        assert created["kind"] == "personal"
        assert created["owner"] == "elif"
        support = world["alice"].get("/api/v1/projects/support").json()
        assert support["counts"] == {
            "agents": 1,
            "datasets": 1,
            "corpora": 0,
            "prompts": 1,
            "workflows": 1,
        }

    def test_archived_project_refuses_writes(self, world):
        alice = world["alice"]
        archived = alice.patch("/api/v1/projects/support", json={"archived": True})
        assert archived.json()["archived"] is True

        response = alice.post(
            "/api/v1/agents?project=support", json={"slug": "late", "type": "chat"}
        )
        assert response.status_code == 409
        assert "support" not in [
            p["slug"] for p in alice.get("/api/v1/projects").json()
        ]
        assert alice.get("/api/v1/agents/bot?project=support").status_code == 200

    def test_first_personal_project_cannot_be_archived(self, world):
        response = world["elif"].patch(
            "/api/v1/projects/elif-personal", json={"archived": True}
        )

        assert response.status_code == 409


class TestAcrossProjects:
    def test_gate_settings_take_a_dataset_of_the_own_project_only(self, world):
        carol = world["carol"]
        carol.post(
            "/api/v1/agents?project=ops", json={"slug": "ops-bot", "type": "chat"}
        )

        response = carol.put(
            "/api/v1/agents/ops-bot/gate-settings?project=ops",
            json={"dataset_version_id": world.dataset_version},
        )

        assert response.status_code == 422

    def test_a_run_reads_files_of_its_own_project_only(self, world):
        workflow = json.loads(json.dumps(LOADER).replace("SHA", world.sha))

        response = world["carol"].post(
            "/api/v1/runs?project=ops", json={"workflow": workflow}
        )

        assert response.status_code == 422
        assert "sha256" in response.json()["error"]["message"]

    def test_a_saved_workflow_runs_in_its_project(self, world):
        alice = world["alice"]
        detail = alice.get(f"/api/v1/workflows/{world.workflow_id}").json()
        version = alice.get(f"/api/v1/workflows/{world.workflow_id}/versions/1").json()

        started = alice.post(
            "/api/v1/runs",
            json={
                "workflow": version["workflow"],
                "workflow_version_id": version["id"],
            },
        )

        assert detail["project"] == "support"
        run = alice.get(f"/api/v1/runs/{started.json()['run_id']}").json()
        assert run["project"] == "support"


class TestTeamKeepsALead:
    """Without a lead nobody manages the members; when everyone leaves,
    nobody sees the team's projects."""

    def test_the_last_lead_cannot_leave_or_step_down(self, world):
        alice, admin = world["alice"], world["admin"]
        members = "/api/v1/teams/support/members"

        assert alice.delete(f"{members}/alice").status_code == 409
        assert (
            alice.put(f"{members}/alice", json={"role": "engineer"}).status_code == 409
        )
        assert admin.delete(f"{members}/alice").status_code == 409

        assert alice.put(f"{members}/vic", json={"role": "lead"}).status_code == 200
        assert alice.delete(f"{members}/alice").status_code == 204
        assert world["vic"].get("/api/v1/projects/support").status_code == 200
