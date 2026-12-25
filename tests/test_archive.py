"""Archive agents, datasets, prompts, workflows and teams, and bring them back."""

import pytest
from fastapi.testclient import TestClient
from studio_client import StudioTestClient
from team_world import Team

SUPPORT = {"project": "support"}
SPEC = {"model": "llama3.2:3b", "prompt": {"name": "p", "template": "T: {text}"}}
ROWS = b'{"text": "a", "label": "x"}\n'
WORKFLOW = {
    "name": "load",
    "nodes": [{"id": "load", "type": "dataset_loader", "config": {"path": "a.jsonl"}}],
    "edges": [],
}


class TestArchive:
    @pytest.fixture
    def team(self, tmp_path):
        with StudioTestClient.admin(tmp_path, uploads_dir=str(tmp_path / "up")) as (
            admin,
            _,
        ):
            yield Team(admin)

    @staticmethod
    def put(client: TestClient, kind: str, key: object, archived: bool = True):
        body = {"kind": kind, "key": str(key), "archived": archived, **SUPPORT}
        return client.put("/api/v1/archive", json=body)

    @staticmethod
    def names(client: TestClient, path: str, field: str = "name") -> list[str]:
        return [item[field] for item in client.get(path, params=SUPPORT).json()]

    def test_agent(self, team: Team) -> None:
        lena = team["lena"]
        assert self.put(lena, "agent", "bot").status_code == 200
        assert self.names(lena, "/api/v1/agents", "slug") == []
        assert lena.get("/api/v1/agents/bot", params=SUPPORT).status_code == 200
        refused = lena.post("/api/v1/agents/bot/versions", params=SUPPORT, json=SPEC)
        assert refused.status_code == 409
        assert "archived" in refused.text
        assert self.names(lena, "/api/v1/archive") == ["bot"]
        assert self.put(lena, "agent", "bot", False).status_code == 200
        assert self.names(lena, "/api/v1/agents", "slug") == ["bot"]

    def test_a_live_agent_stays(self, team: Team) -> None:
        lena = team["lena"]
        lena.post("/api/v1/agents/bot/versions", params=SUPPORT, json=SPEC)
        for stage in ("candidate", "production"):
            team.admin.put("/api/v1/teams/support/members/admin", json={"role": "lead"})
            moved = team.admin.post(
                "/api/v1/agents/bot/versions/1/stage",
                params=SUPPORT,
                json={"stage": stage, "reason": "test", "override": True},
            )
            assert moved.status_code == 200, moved.text
        refused = self.put(lena, "agent", "bot")
        assert refused.status_code == 409
        assert "v1 is live" in refused.text

    def test_things_of_a_project(self, team: Team) -> None:
        lena = team["lena"]
        asset = lena.post(
            "/api/v1/assets",
            params=SUPPORT,
            data={"kind": "dataset", "name": "golden"},
            files={"file": ("golden.jsonl", ROWS)},
        ).json()["id"]
        prompt = lena.post(
            "/api/v1/prompts", params=SUPPORT, json={"name": "p", "template": "T"}
        ).json()["id"]
        workflow = lena.post(
            "/api/v1/workflows", params=SUPPORT, json={"workflow": WORKFLOW}
        ).json()["id"]
        for kind, key, path in (
            ("asset", asset, "/api/v1/assets"),
            ("prompt", prompt, "/api/v1/prompts"),
            ("workflow", workflow, "/api/v1/workflows"),
        ):
            assert self.put(team["burak"], kind, key).status_code == 404
            assert self.put(lena, kind, key).status_code == 200
            assert self.names(lena, path) == []
            assert lena.get(f"{path}/{key}").status_code == 200
        text = {"system": "", "template": "new"}
        changed = lena.post(f"/api/v1/prompts/{prompt}/versions", json=text)
        assert changed.status_code == 409
        assert len(self.names(lena, "/api/v1/archive")) == 3
        assert self.put(lena, "prompt", "x").status_code == 404

    def test_a_dataset_of_a_gate_stays(self, team: Team) -> None:
        lena = team["lena"]
        rows = b"".join(b'{"question": "q%d", "label": "yes"}\n' % n for n in range(40))
        dataset = lena.post(
            "/api/v1/assets",
            params=SUPPORT,
            data={"kind": "dataset", "name": "golden"},
            files={"file": ("golden.jsonl", rows)},
        ).json()
        saved = lena.put(
            "/api/v1/agents/bot/gate-settings",
            params=SUPPORT,
            json={"dataset_version_id": dataset["latest"]["id"]},
        )
        assert saved.status_code == 200, saved.text
        refused = self.put(lena, "asset", dataset["id"])
        assert refused.status_code == 409
        assert "the gates of bot use it" in refused.text

    def test_team(self, team: Team) -> None:
        assert self.put(team["lena"], "team", "support").status_code == 403
        refused = self.put(team.admin, "team", "support")
        assert refused.status_code == 409
        assert "support, triage" in refused.text
        for project in ("support", "triage"):
            team["lena"].patch(f"/api/v1/projects/{project}", json={"archived": True})
        assert self.put(team.admin, "team", "support").status_code == 200
        assert "support" not in [
            item["slug"] for item in team.admin.get("/api/v1/teams").json()
        ]
        things = team.admin.get("/api/v1/archive").json()
        assert [(item["kind"], item["key"]) for item in things] == [("team", "support")]
