"""A person stops a queued or a running run."""

import asyncio
import time
from typing import Any, ClassVar

from engine_fakes import FakeCatalog
from gate_setup import AGENT, GateStudio
from studio_client import StudioTestClient

RUNS = "/api/v1/runs"


class SlowRun:
    """A workflow whose first node takes a minute."""

    WORKFLOW: ClassVar[dict[str, Any]] = {
        "name": "slow",
        "nodes": [
            {"id": "src", "type": "source", "config": {"delay_s": 60}},
            {"id": "up", "type": "upper"},
        ],
        "edges": [
            {
                "source": "src",
                "source_port": "dataset",
                "target": "up",
                "target_port": "dataset",
            }
        ],
    }

    @classmethod
    def start(cls, client) -> str:
        return client.post(RUNS, json={"workflow": cls.WORKFLOW}).json()["run_id"]


class HangingModel:
    """A model that never answers. It counts the calls that were cancelled."""

    def __init__(self) -> None:
        self.calls = 0
        self.cancelled = 0

    async def chat(self, *_args, **_kwargs):
        self.calls += 1
        try:
            await asyncio.sleep(600)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise


class TestStopRun:
    def test_a_running_run_stops_and_frees_its_place(self, tmp_path):
        with StudioTestClient.admin(tmp_path, FakeCatalog.build(), max_running=1) as (
            client,
            studio,
        ):
            studio.runner.STOP_CHECK_S = 0.05
            first, second = SlowRun.start(client), SlowRun.start(client)
            stopped = client.post(f"{RUNS}/{first}/stop")
            next_run = client.get(f"{RUNS}/{second}").json()
            client.post(f"{RUNS}/{second}/stop")
            begin = time.monotonic()
            client.portal.call(studio.runs.wait_idle)
            waited = time.monotonic() - begin
            again = client.post(f"{RUNS}/{first}/stop")
            record = client.get(f"{RUNS}/{first}").json()
            audit = client.get("/api/v1/audit").json()
        assert stopped.status_code == 200
        assert next_run["status"] == "running"  # the queue went on at once
        assert waited < 10  # the executor did not wait for the slow node
        assert again.status_code == 409
        assert record["status"] == "stopped"
        assert record["error"] == "stopped by admin"
        assert {node["status"] for node in record["nodes"]} == {"skipped"}
        assert [e["action"] for e in audit].count("run.stop") == 2

    def test_a_queued_run_never_starts(self, tmp_path):
        with StudioTestClient.admin(tmp_path, FakeCatalog.build(), max_running=1) as (
            client,
            studio,
        ):
            studio.runner.STOP_CHECK_S = 0.05
            first, second = SlowRun.start(client), SlowRun.start(client)
            client.post(f"{RUNS}/{second}/stop")
            client.post(f"{RUNS}/{first}/stop")
            client.portal.call(studio.runs.wait_idle)
            record = client.get(f"{RUNS}/{second}").json()
            queue = client.get(f"{RUNS}/queue").json()
        assert record["status"] == "stopped"
        assert all(node["started_at"] is None for node in record["nodes"])
        assert queue == []


class TestStopGate:
    def test_a_stopped_gate_keeps_the_earlier_verdict(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            studio, path = gates.studio, f"{AGENT}/versions"
            studio.runner.STOP_CHECK_S = 0.05
            number = gates.version("good")
            assert gates.gate(number)["verdict"] == "PASS"

            hanging, chat = HangingModel(), gates.models.chat
            gates.models.chat = hanging.chat
            gate = gates.admin.post(
                f"{path}/{number}/gates", json={"suite": "tickets", "force": True}
            ).json()
            while not hanging.calls:
                time.sleep(0.02)
            refused = gates.users["viewer"].post(f"{RUNS}/{gate['run_id']}/stop")
            stopped = gates.users["lead"].post(f"{RUNS}/{gate['run_id']}/stop")
            gates.admin.portal.call(studio.runs.wait_idle)
            record = gates.admin.get(f"/api/v1/gates/{gate['id']}").json()
            gates.models.chat = chat

            promoted = gates.promote(number)
            again = gates.gate(number)
        assert refused.status_code == 403
        assert stopped.status_code == 200
        assert record["verdict"] == "STOPPED"
        assert record["summary"] is None
        assert hanging.cancelled == hanging.calls  # no model call goes on
        assert promoted == 200  # the PASS before still counts
        assert (again["verdict"], again["reused"]) == ("PASS", True)
