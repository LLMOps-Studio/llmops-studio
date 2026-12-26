"""Edits of agents, teams, users and descriptions, and deletes that keep
the row."""

import pytest
from sqlalchemy import func, select
from studio_client import StudioTestClient
from team_world import Team

from evenbeam.db.tables import CandidateRow, NoteRow, TraceImportRow

SUPPORT = {"project": "support"}
ARCHIVE = "/api/v1/archive"
TRACES = b'{"question": "Refund?", "answer": "yes"}\n'
MAPPING = {"fields": {"text": "source.question", "label": "source.answer"}}


class TestEdit:
    @pytest.fixture
    def world(self, tmp_path):
        with StudioTestClient.admin(tmp_path, uploads_dir=str(tmp_path / "up")) as (
            admin,
            studio,
        ):
            yield Team(admin), studio

    def test_agent_owner_and_contact(self, world) -> None:
        team, _ = world
        body = {"owner": "can", "on_call": "#support", "description": "Refunds"}
        url = "/api/v1/agents/bot"
        assert team["can"].patch(url, params=SUPPORT, json=body).status_code == 403
        done = team["lena"].patch(url, params=SUPPORT, json=body)
        assert done.status_code == 200, done.text
        assert {key: done.json()[key] for key in body} == body
        # A field that is not sent keeps its value.
        done = team["lena"].patch(url, params=SUPPORT, json={"on_call": ""}).json()
        assert (done["owner"], done["on_call"]) == ("can", "")
        gone = team["lena"].patch(url, params=SUPPORT, json={"owner": "nobody"})
        assert gone.status_code == 404

    def test_team_name(self, world) -> None:
        team, _ = world
        url = "/api/v1/teams/support"
        assert team["can"].patch(url, json={"name": "Help"}).status_code == 403
        done = team["lena"].patch(url, json={"name": "Help"}).json()
        assert (done["name"], done["rollback_needs_gate"]) == ("Help", False)

    def test_admin_rights(self, world) -> None:
        team, _ = world
        admin, lena = team.admin, team["lena"]
        done = admin.patch("/api/v1/users/lena", json={"is_admin": True})
        assert done.json()["is_admin"] is True
        assert lena.get("/api/v1/users").status_code == 200
        assert admin.patch("/api/v1/users/lena", json={}).status_code == 422
        own = admin.patch("/api/v1/users/admin", json={"is_admin": False})
        assert own.status_code == 409
        admin.patch("/api/v1/users/lena", json={"is_admin": False})
        assert lena.get("/api/v1/users").status_code == 403

    def test_description(self, world) -> None:
        team, _ = world
        prompt = team["lena"].post(
            "/api/v1/prompts", params=SUPPORT, json={"name": "p", "template": "Hi"}
        )
        key = str(prompt.json()["id"])
        body = {"kind": "prompt", "key": key, "description": "Greets"}
        assert team["burak"].put("/api/v1/descriptions", json=body).status_code == 404
        assert team["lena"].put("/api/v1/descriptions", json=body).status_code == 200
        shown = team["lena"].get(f"/api/v1/prompts/{key}").json()
        assert (shown["description"], len(shown["history"])) == ("Greets", 1)

    def test_a_deleted_note_stays_in_the_database(self, world) -> None:
        team, studio = world
        team.give("support", "can", "engineer")
        note = team["can"].post(
            "/api/v1/notes",
            params=SUPPORT,
            json={"target_kind": "agent", "target": "bot", "body": "hello"},
        )
        url = f"/api/v1/notes/{note.json()['id']}"
        assert team["can"].delete(url).status_code == 204
        assert team["can"].get("/api/v1/notes", params=SUPPORT).json() == []
        assert team["can"].delete(url).status_code == 404
        assert team.admin.portal.call(self.count, studio, NoteRow) == 1

    def test_an_import_goes_and_its_rows_can_come_again(self, world) -> None:
        team, studio = world
        lena = team["lena"]
        first = self.upload(lena)
        gone = {"kind": "import", "key": str(first), "archived": True}
        assert lena.put(ARCHIVE, json=gone).status_code == 200
        assert lena.get("/api/v1/imports", params=SUPPORT).json() == []
        assert lena.get(f"/api/v1/imports/{first}").status_code == 404
        (thing,) = lena.get(ARCHIVE, params=SUPPORT).json()
        assert (thing["kind"], thing["name"]) == ("import", "traces.jsonl")
        # The same file again: its row is not a duplicate of the deleted one.
        second = self.upload(lena)
        rows = lena.get(f"/api/v1/imports/{second}/candidates").json()
        assert [row["status"] for row in rows] == ["pending"]
        assert team.admin.portal.call(self.count, studio, TraceImportRow) == 2
        assert team.admin.portal.call(self.count, studio, CandidateRow) == 1

    @staticmethod
    def upload(client) -> int:
        made = client.post(
            "/api/v1/imports",
            params=SUPPORT,
            data={"format": "jsonl"},
            files={"file": ("traces.jsonl", TRACES)},
        ).json()["id"]
        mapped = client.put(f"/api/v1/imports/{made}/mapping", json=MAPPING)
        assert mapped.json()["created"] == 1, mapped.text
        return made

    @staticmethod
    async def count(studio, table) -> int:
        async with studio.database.session() as session:
            return await session.scalar(select(func.count()).select_from(table))
