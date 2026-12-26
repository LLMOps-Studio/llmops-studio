"""A person pauses a run; the same run goes on later."""

import time

from engine_fakes import FakeCatalog
from gate_setup import AGENT
from studio_client import StudioTestClient
from test_continue import ContinueSetup, StopsAfter, TestContinueRun
from test_stop import RUNS, SlowRun

WORKFLOW = TestContinueRun.WORKFLOW


class PauseSetup(ContinueSetup):
    def answered(self, gates, run_id: str, node_id: str, count: int) -> dict:
        for _ in range(200):
            run = gates.admin.get(f"{RUNS}/{run_id}").json()
            node = next(n for n in run["nodes"] if n["node_id"] == node_id)
            if node["answered"] == count:
                return run
            time.sleep(0.05)
        raise AssertionError(f"{node['answered']} answers, not {count}")

    def model(self, gates, count: int) -> StopsAfter:
        model = StopsAfter(gates.models, count)
        gates.studio.catalog._resources["chat_client"] = model
        return model


class TestPauseRun(PauseSetup):
    def test_the_same_run_goes_on_with_its_answers(self, gates):
        model = self.model(gates, 12)
        run_id = gates.admin.post(
            f"{RUNS}?project=support", json={"workflow": WORKFLOW}
        ).json()["run_id"]
        self.answered(gates, run_id, "ask", 12)
        viewer = gates.users["viewer"]
        assert viewer.post(f"{RUNS}/{run_id}/pause").status_code == 403
        paused = gates.admin.post(f"{RUNS}/{run_id}/pause")
        assert paused.status_code == 200, paused.text
        assert (paused.json()["status"], paused.json()["finished_at"]) == (
            "paused",
            None,
        )
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        held = self.answered(gates, run_id, "ask", 12)
        assert held["status"] == "paused" and held["error"] is None
        assert gates.admin.post(f"{RUNS}/{run_id}/pause").status_code == 409
        assert viewer.post(f"{RUNS}/{run_id}/resume").status_code == 403

        model.open = True
        before = gates.models.calls
        resumed = gates.admin.post(f"{RUNS}/{run_id}/resume")
        assert resumed.status_code == 202, resumed.text
        assert resumed.json()["run_id"] == run_id
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        after = gates.admin.get(f"{RUNS}/{run_id}").json()
        assert after["status"] == "succeeded"
        assert gates.models.calls - before == 28
        assert gates.admin.post(f"{RUNS}/{run_id}/resume").status_code == 409
        actions = [e["action"] for e in gates.admin.get("/api/v1/audit").json()]
        assert {"run.pause", "run.resume"} <= set(actions)

    def test_resume_at_once_does_not_run_twice(self, gates):
        """The first executor has not seen the pause yet."""
        gates.studio.runner.STOP_CHECK_S = 0.5
        model = self.model(gates, 5)
        run_id = gates.admin.post(
            f"{RUNS}?project=support", json={"workflow": WORKFLOW}
        ).json()["run_id"]
        self.answered(gates, run_id, "ask", 5)
        gates.admin.post(f"{RUNS}/{run_id}/pause")
        model.open = True
        gates.admin.post(f"{RUNS}/{run_id}/resume")
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        after = gates.admin.get(f"{RUNS}/{run_id}").json()
        assert (after["status"], after["error"]) == ("succeeded", None)
        ask = next(n for n in after["nodes"] if n["node_id"] == "ask")
        assert len(ask["outputs"]["predictions"]["rows"]) == 40

    def test_a_paused_gate_gives_its_verdict_later(self, gates):
        model = self.model(gates, 12)
        number = gates.version("good")
        gate = gates.admin.post(
            f"{AGENT}/versions/{number}/gates", json={"suite": "tickets"}
        ).json()
        self.answered(gates, gate["run_id"], "candidate_generate", 12)
        gates.admin.post(f"{RUNS}/{gate['run_id']}/pause")
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        path = f"/api/v1/gates/{gate['id']}"
        assert gates.admin.get(path).json()["verdict"] is None
        model.open = True
        gates.admin.post(f"{RUNS}/{gate['run_id']}/resume")
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        assert gates.admin.get(path).json()["verdict"] == "PASS"


class TestPauseAndQueue:
    def test_a_paused_run_gives_its_place_and_can_stop(self, tmp_path):
        with StudioTestClient.admin(tmp_path, FakeCatalog.build(), max_running=1) as (
            client,
            studio,
        ):
            studio.runner.STOP_CHECK_S = 0.05
            first, second = SlowRun.start(client), SlowRun.start(client)
            client.post(f"{RUNS}/{first}/pause")
            assert client.get(f"{RUNS}/{second}").json()["status"] == "running"
            # The place is taken: the paused run waits in the queue again.
            assert client.post(f"{RUNS}/{first}/resume").json()["status"] == "queued"
            assert client.post(f"{RUNS}/{first}/pause").status_code == 200
            assert client.post(f"{RUNS}/{first}/stop").json()["status"] == "stopped"
            client.post(f"{RUNS}/{second}/stop")
            client.portal.call(studio.runs.wait_idle)
