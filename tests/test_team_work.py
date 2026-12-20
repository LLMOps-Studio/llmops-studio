"""Project activity, the official golden set (G7) and notes (G8)."""

import pytest
from studio_client import StudioTestClient
from team_world import Team

ROWS = b'{"text": "a", "label": "x"}\n'
MORE = b'{"text": "b", "label": "y"}\n'
NOTE = {"target_kind": "agent", "target": "bot", "body": "Check refunds over 500."}


@pytest.fixture
def team(tmp_path):
    with StudioTestClient.admin(tmp_path, uploads_dir=str(tmp_path / "up")) as (
        admin,
        _,
    ):
        yield Team(admin)


class Golden:
    """A golden set with two versions in project "support"."""

    @staticmethod
    def make(team: Team) -> int:
        lena = team["lena"]
        created = lena.post(
            "/api/v1/assets",
            params={"project": "support"},
            data={"kind": "dataset", "name": "golden"},
            files={"file": ("golden.jsonl", ROWS)},
        ).json()
        lena.post(
            f"/api/v1/assets/{created['id']}/versions",
            files={"file": ("golden.jsonl", MORE)},
        )
        return created["id"]


class TestActivity:
    def test_members_read_who_did_what(self, team):
        team.give("support", "can", "viewer")

        activity = team["can"].get("/api/v1/projects/support/activity").json()
        assert [(e["actor"], e["action"]) for e in activity][-1] == (
            "lena",
            "agent.create",
        )
        assert all(e["action"] != "project.create" for e in activity)

    def test_filters_by_kind_and_user(self, team):
        team.give("support", "can", "engineer")
        team["can"].post(
            "/api/v1/agents",
            params={"project": "support"},
            json={"slug": "b2", "type": "chat"},
        )

        by_can = (
            team["lena"]
            .get("/api/v1/projects/support/activity", params={"user": "can"})
            .json()
        )
        assert [e["action"] for e in by_can] == ["agent.create"]
        members = (
            team["lena"]
            .get("/api/v1/projects/support/activity", params={"kind": "project"})
            .json()
        )
        assert {e["action"] for e in members} == {"project.member_set"}

    def test_no_role_no_activity(self, team):
        assert team["ali"].get("/api/v1/projects/support/activity").status_code == 403


class TestOfficialGoldenSet:
    def test_lead_marks_and_clears_the_official_version(self, team):
        asset = Golden.make(team)

        marked = team["lena"].put(
            f"/api/v1/assets/{asset}/official",
            json={"version": 1, "reason": "reviewed"},
        )
        assert marked.json()["official"] == 1
        cleared = team["lena"].put(f"/api/v1/assets/{asset}/official", json={})
        assert cleared.json()["official"] is None
        audit = team.admin.get(
            "/api/v1/audit", params={"action": "asset.official"}
        ).json()
        assert audit[-1]["reason"] == "reviewed"

    def test_engineer_cannot_mark(self, team):
        asset = Golden.make(team)
        team.give("support", "can", "engineer")

        response = team["can"].put(
            f"/api/v1/assets/{asset}/official", json={"version": 2}
        )
        assert response.status_code == 403

    def test_unknown_version_is_404(self, team):
        asset = Golden.make(team)

        response = team["lena"].put(
            f"/api/v1/assets/{asset}/official", json={"version": 9}
        )
        assert response.status_code == 404


class TestNotes:
    def test_reviewer_writes_and_members_read(self, team):
        team.give("support", "murat", "reviewer")
        team.give("support", "can", "viewer")

        added = team["murat"].post(
            "/api/v1/notes", params={"project": "support"}, json=NOTE
        )
        assert added.status_code == 201
        notes = (
            team["can"]
            .get(
                "/api/v1/notes",
                params={"project": "support", "target_kind": "agent", "target": "bot"},
            )
            .json()
        )
        assert [(n["author"], n["body"]) for n in notes] == [
            ("murat", "Check refunds over 500.")
        ]

    def test_viewer_cannot_write(self, team):
        team.give("support", "can", "viewer")

        response = team["can"].post(
            "/api/v1/notes", params={"project": "support"}, json=NOTE
        )
        assert response.status_code == 403

    def test_note_is_in_the_activity(self, team):
        team["lena"].post("/api/v1/notes", params={"project": "support"}, json=NOTE)

        activity = (
            team["lena"]
            .get("/api/v1/projects/support/activity", params={"kind": "note"})
            .json()
        )
        assert [e["target"] for e in activity] == ["agent:bot"]
