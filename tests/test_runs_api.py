import time

import pytest
from engine_fakes import FakeCatalog
from fastapi.testclient import TestClient

from llmops_studio.config.settings import StudioConfig
from llmops_studio.runs import RunEventStream
from llmops_studio.server import StudioApp

PIPELINE = {
    "name": "pipeline",
    "nodes": [
        {"id": "src", "type": "source", "config": {"rows": ["a", "b", "c"]}},
        {"id": "up", "type": "upper"},
        {"id": "count", "type": "count"},
    ],
    "edges": [
        {
            "source": "src",
            "source_port": "dataset",
            "target": "up",
            "target_port": "dataset",
        },
        {
            "source": "up",
            "source_port": "predictions",
            "target": "count",
            "target_port": "predictions",
        },
    ],
}

BROKEN = {
    "name": "broken",
    "nodes": [
        {"id": "src", "type": "source"},
        {"id": "bad", "type": "broken"},
        {"id": "after", "type": "count"},
    ],
    "edges": [
        {
            "source": "src",
            "source_port": "dataset",
            "target": "bad",
            "target_port": "dataset",
        },
        {
            "source": "bad",
            "source_port": "predictions",
            "target": "after",
            "target_port": "predictions",
        },
    ],
}


class RunPoller:
    @staticmethod
    def finished(client: TestClient, run_id: str, timeout_s: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            run = client.get(f"/api/v1/runs/{run_id}").json()
            if run["status"] != "running":
                return run
            time.sleep(0.02)
        raise AssertionError(f"run {run_id} did not finish in {timeout_s} s")


@pytest.fixture
def client(tmp_path):
    config = StudioConfig(database_url=f"sqlite+aiosqlite:///{tmp_path / 'studio.db'}")
    app = StudioApp(config=config, catalog=FakeCatalog.build()).build()
    with TestClient(app) as test_client:
        yield test_client


class TestNodes:
    def test_specs_have_ports_and_config_schema(self, client):
        body = client.get("/api/v1/nodes").json()

        specs = {spec["type"]: spec for spec in body["specs"]}
        assert specs["upper"]["inputs"][0]["type"] == "dataset"
        assert "rows" in specs["source"]["config_schema"]["properties"]
        assert body["nodes"] == []  # no old engine in this app

    def test_validate_reports_issues_with_location(self, client):
        workflow = {
            "name": "w",
            "nodes": [{"id": "count", "type": "count"}],
            "edges": [],
        }
        body = client.post("/api/v1/workflows/validate", json=workflow).json()

        assert body["valid"] is False
        assert body["issues"] == [
            {
                "code": "missing_input",
                "message": "required input 'count.predictions' has no edge",
                "node": "count",
                "port": "predictions",
            }
        ]


class TestRuns:
    def test_run_is_recorded_with_node_outputs(self, client):
        response = client.post("/api/v1/runs", json={"workflow": PIPELINE})
        assert response.status_code == 202
        run_id = response.json()["run_id"]

        run = RunPoller.finished(client, run_id)

        assert run["status"] == "succeeded"
        assert run["workflow"]["name"] == "pipeline"
        nodes = {node["node_id"]: node for node in run["nodes"]}
        assert [node["node_id"] for node in run["nodes"]] == ["src", "up", "count"]
        assert nodes["count"]["outputs"] == {"scores": {"n": 3}}
        assert all(node["attempts"] == 1 for node in run["nodes"])
        assert all(node["duration_s"] is not None for node in run["nodes"])

    def test_failed_node_is_recorded_and_downstream_skipped(self, client):
        run_id = client.post("/api/v1/runs", json={"workflow": BROKEN}).json()["run_id"]

        run = RunPoller.finished(client, run_id)

        assert run["status"] == "failed"
        nodes = {node["node_id"]: node for node in run["nodes"]}
        assert nodes["src"]["status"] == "succeeded"
        assert nodes["bad"]["status"] == "failed"
        assert nodes["bad"]["error_type"] == "RuntimeError"
        assert nodes["bad"]["error_message"] == "model is down"
        assert nodes["after"]["status"] == "skipped"

    def test_invalid_workflow_is_rejected_before_a_run(self, client):
        workflow = {"name": "w", "nodes": [{"id": "x", "type": "nope"}]}
        response = client.post("/api/v1/runs", json={"workflow": workflow})

        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "invalid_workflow"
        assert error["details"][0]["code"] == "unknown_type"
        assert client.get("/api/v1/runs").json() == []

    def test_list_is_newest_first(self, client):
        first = client.post("/api/v1/runs", json={"workflow": PIPELINE}).json()[
            "run_id"
        ]
        RunPoller.finished(client, first)
        second = client.post("/api/v1/runs", json={"workflow": BROKEN}).json()["run_id"]
        RunPoller.finished(client, second)

        runs = client.get("/api/v1/runs").json()

        assert [run["id"] for run in runs] == [second, first]
        assert [run["status"] for run in runs] == ["failed", "succeeded"]

    def test_unknown_run_is_404(self, client):
        response = client.get("/api/v1/runs/does-not-exist")

        assert response.status_code == 404
        assert response.json()["error"]["code"] == "run_not_found"

    def test_health(self, client):
        assert client.get("/health").json() == {
            "status": "healthy",
            "service": "llmops-studio",
        }


SLOW = {
    "name": "slow",
    "nodes": [
        {"id": "src", "type": "source", "config": {"delay_s": 0.3}},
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


class TestEventStream:
    def read(self, client, run_id: str) -> list[tuple[str, dict]]:
        with client.stream("GET", f"/api/v1/runs/{run_id}/events") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            body = "".join(response.iter_text())
        return RunEventStream.parse(body)

    def test_live_run_streams_snapshot_node_events_and_end(self, client):
        run_id = client.post("/api/v1/runs", json={"workflow": SLOW}).json()["run_id"]

        messages = self.read(client, run_id)

        kinds = [(kind, data.get("node_id")) for kind, data in messages]
        assert kinds[0] == ("snapshot", None)
        assert messages[0][1]["status"] == "running"
        assert kinds[-1] == ("run_finished", None)
        assert messages[-1][1]["status"] == "succeeded"
        assert ("node_finished", "up") in kinds
        # The record is final when run_finished arrives.
        assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "succeeded"

    def test_finished_run_sends_only_the_snapshot(self, client):
        run_id = client.post("/api/v1/runs", json={"workflow": PIPELINE}).json()[
            "run_id"
        ]
        RunPoller.finished(client, run_id)

        messages = self.read(client, run_id)

        assert [kind for kind, _ in messages] == ["snapshot"]
        assert messages[0][1]["status"] == "succeeded"
        assert len(messages[0][1]["nodes"]) == 3

    def test_unknown_run_is_404(self, client):
        response = client.get("/api/v1/runs/nope/events")

        assert response.status_code == 404
