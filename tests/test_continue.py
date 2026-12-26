"""A gate that stopped continues with the answers that it has."""

import asyncio
import time
from typing import ClassVar

import pytest
from gate_setup import AGENT, GateStudio


class StopsAfter:
    """Answers ``count`` times; then it hangs until ``open``."""

    def __init__(self, models, count: int) -> None:
        self.models = models
        self.left = count
        self.open = False

    async def chat(self, *args):
        if not self.open:
            if self.left <= 0:
                await asyncio.sleep(600)
            self.left -= 1
        return await self.models.chat(*args)


class ContinueSetup:
    @pytest.fixture
    def gates(self, tmp_path):
        with GateStudio.open(tmp_path) as setup:
            setup.studio.runner.STOP_CHECK_S = 0.05
            yield setup

    def stopped(self, gates, answers: int = 12) -> tuple[dict, StopsAfter]:
        model = StopsAfter(gates.models, answers)
        gates.studio.catalog._resources["chat_client"] = model
        number = gates.version("good")
        gate = gates.admin.post(
            f"{AGENT}/versions/{number}/gates", json={"suite": "tickets"}
        ).json()
        for _ in range(200):
            run = gates.admin.get(f"/api/v1/runs/{gate['run_id']}").json()
            node = next(n for n in run["nodes"] if n["node_id"] == "candidate_generate")
            if node["answered"] == answers:
                break
            time.sleep(0.05)
        assert (node["answered"], node["total"]) == (answers, 40)
        assert node["last_answer_at"]
        gates.admin.post(f"/api/v1/runs/{gate['run_id']}/stop")
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        return gates.admin.get(f"/api/v1/gates/{gate['id']}").json(), model


class TestContinue(ContinueSetup):
    def test_only_the_missing_rows_are_asked(self, gates):
        gate, model = self.stopped(gates)
        assert (gate["verdict"], gate["can_continue"]) == ("STOPPED", True)
        model.open = True
        before = gates.models.calls
        viewer = gates.users["viewer"].post(f"/api/v1/gates/{gate['id']}/continue")
        assert viewer.status_code == 403
        response = gates.admin.post(f"/api/v1/gates/{gate['id']}/continue")
        assert response.status_code == 202, response.text
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        after = gates.admin.get(f"/api/v1/gates/{response.json()['id']}").json()
        assert after["verdict"] == "PASS"
        assert after["summary"]["rates"][0]["n"] == 40
        assert gates.models.calls - before == 28
        assert after["can_continue"] is False

    def test_changed_dataset_needs_a_new_start(self, gates, tmp_path):
        gate, _ = self.stopped(gates, answers=3)
        with (tmp_path / "tickets.jsonl").open("a", encoding="utf-8") as data:
            data.write('{"id": "extra", "text": "ticket #40", "label": "refund"}\n')
        response = gates.admin.post(f"/api/v1/gates/{gate['id']}/continue")
        assert response.status_code == 409
        assert "do not mix" in response.text

    def test_a_finished_gate_does_not_continue(self, gates):
        gate = gates.gate(gates.version("good"))
        response = gates.admin.post(f"/api/v1/gates/{gate['id']}/continue")
        assert response.status_code == 409


class TestContinueRun(ContinueSetup):
    """The same for a workflow that a person runs in the Studio."""

    WORKFLOW: ClassVar[dict] = {
        "name": "triage-check",
        "nodes": [
            {
                "id": "data",
                "type": "dataset_loader",
                "config": {
                    "path": "tickets.jsonl",
                    "expected_field": "label",
                    "fields": ["text"],
                },
            },
            {"id": "model", "type": "model_ref", "config": {"alias": "good"}},
            {
                "id": "prompt",
                "type": "prompt_template",
                "config": {"name": "triage", "template": "Ticket: {text}"},
            },
            {"id": "ask", "type": "generate"},
        ],
        "edges": [
            {
                "source": source,
                "source_port": port,
                "target": "ask",
                "target_port": port,
            }
            for source, port in (
                ("data", "dataset"),
                ("model", "model"),
                ("prompt", "prompt"),
            )
        ],
    }

    def stopped_run(self, gates, answers: int = 12) -> tuple[dict, StopsAfter]:
        model = StopsAfter(gates.models, answers)
        gates.studio.catalog._resources["chat_client"] = model
        run_id = gates.admin.post(
            "/api/v1/runs?project=support", json={"workflow": self.WORKFLOW}
        ).json()["run_id"]
        for _ in range(200):
            run = gates.admin.get(f"/api/v1/runs/{run_id}").json()
            node = next(node for node in run["nodes"] if node["node_id"] == "ask")
            if node["answered"] == answers:
                break
            time.sleep(0.05)
        assert node["answered"] == answers
        assert run["can_continue"] is False
        gates.admin.post(f"/api/v1/runs/{run_id}/stop")
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        return gates.admin.get(f"/api/v1/runs/{run_id}").json(), model

    def test_a_run_asks_only_the_missing_rows(self, gates):
        run, model = self.stopped_run(gates)
        assert (run["status"], run["can_continue"]) == ("stopped", True)
        model.open = True
        before = gates.models.calls
        path = f"/api/v1/runs/{run['id']}/continue"
        assert gates.users["viewer"].post(path).status_code == 403
        response = gates.admin.post(path)
        assert response.status_code == 202, response.text
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        after = gates.admin.get(f"/api/v1/runs/{response.json()['run_id']}").json()
        assert (after["status"], after["can_continue"]) == ("succeeded", False)
        rows = next(node for node in after["nodes"] if node["node_id"] == "ask")
        assert len(rows["outputs"]["predictions"]["rows"]) == 40
        assert gates.models.calls - before == 28
        assert gates.admin.post(path.replace(run["id"], after["id"])).status_code == 409

    def test_a_changed_dataset_needs_a_new_run(self, gates, tmp_path):
        run, _ = self.stopped_run(gates, answers=3)
        with (tmp_path / "tickets.jsonl").open("a", encoding="utf-8") as data:
            data.write('{"id": "extra", "text": "ticket #40", "label": "refund"}\n')
        response = gates.admin.post(f"/api/v1/runs/{run['id']}/continue")
        assert response.status_code == 409
        assert "do not mix" in response.text

    def test_the_run_of_a_gate_continues_as_a_gate(self, gates):
        gate, _ = self.stopped(gates, answers=3)
        run = gates.admin.get(f"/api/v1/runs/{gate['run_id']}").json()
        assert run["can_continue"] is False
        response = gates.admin.post(f"/api/v1/runs/{run['id']}/continue")
        assert response.status_code == 409
