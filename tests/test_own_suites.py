"""A project makes its own gate: draft, proposed, published."""

import pytest
from gate_setup import AGENT, GateStudio

SUITES = "/api/v1/projects/support/suites"


class TestOwnSuites:
    @pytest.fixture
    def gates(self, tmp_path):
        with GateStudio.open(tmp_path) as setup:
            setup.add_user("can", "engineer")
            yield setup

    @staticmethod
    def content(gates, match: float) -> dict:
        suite = gates.admin.get("/api/v1/suites/tickets").json()["suite"]
        suite["checks"]["match"]["min_ci_lower"] = match
        return {"base": "tickets@1", "suite": suite}

    def test_from_draft_to_a_gate(self, gates):
        can, lead = gates.users["can"], gates.users["lead"]
        gates.gate(gates.version("bad"))  # 26 of 40 right: FAIL at 0.6
        url = f"{SUITES}/tickets-soft"
        saved = can.put(url, json=self.content(gates, 0.4))
        assert saved.status_code == 200, saved.text
        assert saved.json()["state"] == "draft"
        assert saved.json()["draft"]["name"] == "tickets-soft"

        trial = can.get(f"{url}/trial").json()
        assert [(t["version"], t["before"], t["after"]) for t in trial] == [
            ("triage@v1", "FAIL", "PASS")
        ]
        # A draft is not a gate yet, and an engineer cannot publish it.
        body = {"suite": "tickets-soft"}
        settings = f"{AGENT}/gate-settings"
        assert lead.put(settings, json=body).status_code == 404
        assert can.post(f"{url}/publish").status_code == 403
        assert can.post(f"{url}/propose").json()["state"] == "proposed"
        waiting = lead.get("/api/v1/projects/*/suites").json()
        assert [s["state"] for s in waiting] == ["proposed"]

        published = lead.post(f"{url}/publish").json()
        assert published["state"] == "published"
        assert published["versions"][0]["published_by"] == "lead"
        assert lead.put(settings, json=body).status_code == 200
        gate = gates.gate(gates.version("bad"), suite="", force=True)
        assert (gate["suite"], gate["verdict"]) == ("tickets-soft@1", "PASS")
        names = can.get("/api/v1/suites", params={"project": "support"}).json()
        assert names == ["tickets", "tickets-soft"]
        assert can.get("/api/v1/suites").json() == ["tickets"]
        assert lead.delete(url).status_code == 409  # triage uses it

    def test_change_takes_a_proposal_back(self, gates):
        can, lead = gates.users["can"], gates.users["lead"]
        url = f"{SUITES}/mine"
        can.put(url, json=self.content(gates, 0.7))
        can.post(f"{url}/propose")
        returned = lead.post(f"{url}/return", json={"reason": "why 0.7?"})
        assert returned.json()["state"] == "draft"
        notes = can.get(
            "/api/v1/notes",
            params={"project": "support", "target_kind": "suite", "target": "mine"},
        ).json()
        assert [n["body"] for n in notes] == ["why 0.7?"]
        can.post(f"{url}/propose")
        assert can.put(url, json=self.content(gates, 0.8)).json()["state"] == "draft"
        assert lead.delete(url).status_code == 204
        assert can.get(url).status_code == 404

    def test_built_in_names_and_viewers_are_refused(self, gates):
        body = self.content(gates, 0.7)
        assert (
            gates.users["lead"].put(f"{SUITES}/tickets", json=body).status_code == 409
        )
        assert gates.users["viewer"].put(f"{SUITES}/x", json=body).status_code == 403
        assert gates.users["lead"].put(f"{SUITES}/A B", json=body).status_code == 422
