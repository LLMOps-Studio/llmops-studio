"""Change, delete and answer notes."""

import pytest
from studio_client import StudioTestClient
from team_world import Team

NOTES = "/api/v1/notes"


class TestNoteChanges:
    @pytest.fixture
    def team(self, tmp_path):
        with StudioTestClient.admin(tmp_path) as (admin, _):
            world = Team(admin)
            for name in ("can", "murat"):
                world.give("support", name, "engineer")
            world.give("support", "ali", "viewer")
            yield world

    @staticmethod
    def write(team, who: str = "can", **more) -> dict:
        body = {"target_kind": "agent", "target": "bot", "body": "why?", **more}
        params = {"project": "support"}
        return team[who].post(NOTES, params=params, json=body).json()

    def test_the_author_changes_and_deletes(self, team):
        note = self.write(team)
        assert (note["can_edit"], note["can_delete"]) == (True, True)
        url = f"{NOTES}/{note['id']}"
        changed = team["can"].patch(url, json={"body": "because"}).json()
        assert changed["body"] == "because" and changed["edited_at"]
        assert team["murat"].patch(url, json={"body": "x"}).status_code == 403
        assert team["murat"].delete(url).status_code == 403
        assert team["can"].delete(url).status_code == 204
        assert team["can"].delete(url).status_code == 404

    def test_a_lead_deletes_but_does_not_rewrite(self, team):
        note = self.write(team)
        seen = team["lena"].get(NOTES, params={"project": "support"}).json()[0]
        assert (seen["can_edit"], seen["can_delete"]) == (False, True)
        url = f"{NOTES}/{note['id']}"
        assert team["lena"].patch(url, json={"body": "x"}).status_code == 403
        assert team["lena"].delete(url).status_code == 204

    def test_a_question_is_open_until_solved(self, team):
        note = self.write(team, needs_answer=True)
        self.write(team)
        opened = {"project": "*", "open": True}
        assert [n["id"] for n in team["lena"].get(NOTES, params=opened).json()] == [
            note["id"]
        ]
        solve = f"{NOTES}/{note['id']}/solve"
        assert team["ali"].post(solve, json={}).status_code == 403
        assert team["murat"].post(solve, json={}).json()["solved_by"] == "murat"
        assert team["lena"].get(NOTES, params=opened).json() == []
        team["murat"].post(solve, json={"solved": False})
        assert len(team["lena"].get(NOTES, params=opened).json()) == 1

    def test_other_teams_do_not_see_it(self, team):
        note = self.write(team)
        assert team["burak"].delete(f"{NOTES}/{note['id']}").status_code == 404
