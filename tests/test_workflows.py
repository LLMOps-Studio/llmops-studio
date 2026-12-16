import asyncio
import copy
from datetime import UTC, datetime, timedelta

import pytest
from engine_fakes import FakeCatalog
from fastapi.testclient import TestClient
from studio_client import StudioTestClient
from test_runs_api import PIPELINE, RunPoller

from llmops_studio.engine import NodeRunStatus, RunStatus, Workflow
from llmops_studio.runs import NodeRunRecord, RunComparer, RunRecord

WORKFLOWS = "/api/v1/workflows"


@pytest.fixture
def studio(tmp_path):
    with StudioTestClient.admin(tmp_path, FakeCatalog.build()) as pair:
        yield pair


class Saved:
    @staticmethod
    def edited(rows: list[str]) -> dict:
        workflow = copy.deepcopy(PIPELINE)
        workflow["nodes"][0]["config"]["rows"] = rows
        return workflow

    @staticmethod
    def create(client: TestClient, workflow: dict = PIPELINE, layout=None) -> dict:
        response = client.post(
            WORKFLOWS,
            json={"workflow": workflow, "layout": layout or {}, "note": "first"},
        )
        assert response.status_code == 201, response.text
        return response.json()


class TestWorkflowStore:
    def test_create_gives_version_1(self, studio):
        client, _ = studio

        saved = Saved.create(client, layout={"src": {"x": 1, "y": 2}})

        assert saved["name"] == "pipeline" and saved["project"] == "admin-personal"
        assert saved["latest"]["number"] == 1 and saved["latest"]["nodes"] == 3
        assert saved["latest"]["id"] > 0
        version = client.get(f"{WORKFLOWS}/{saved['id']}/versions/1").json()
        assert version["workflow"]["nodes"][0]["id"] == "src"
        assert version["layout"] == {"src": {"x": 1, "y": 2}}
        assert "name: pipeline" in version["yaml"]

    def test_an_edit_is_a_new_version_but_the_layout_alone_is_not(self, studio):
        client, _ = studio
        saved = Saved.create(client)
        versions = f"{WORKFLOWS}/{saved['id']}/versions"

        moved = client.post(
            versions, json={"workflow": PIPELINE, "layout": {"src": {"x": 99, "y": 0}}}
        ).json()
        edited = client.post(
            versions, json={"workflow": Saved.edited(["x"]), "note": "one row"}
        ).json()

        assert moved["created"] is False and moved["number"] == 1
        assert edited["created"] is True and edited["number"] == 2
        detail = client.get(f"{WORKFLOWS}/{saved['id']}").json()
        assert [v["number"] for v in detail["history"]] == [2, 1]
        assert detail["history"][0]["note"] == "one row"

    def test_same_name_twice_conflicts(self, studio):
        client, _ = studio
        Saved.create(client)
        assert client.post(WORKFLOWS, json={"workflow": PIPELINE}).status_code == 409

    def test_viewer_reads_but_cannot_save(self, studio):
        client, _ = studio
        viewer = TestClient(client.app)
        StudioTestClient.sign_in(viewer, *self.viewer(client))
        saved = client.post(
            WORKFLOWS, params={"project": "t"}, json={"workflow": PIPELINE}
        ).json()

        assert viewer.get(f"{WORKFLOWS}/{saved['id']}").status_code == 200
        response = viewer.post(
            f"{WORKFLOWS}/{saved['id']}/versions", json={"workflow": PIPELINE}
        )
        assert response.status_code == 403

    @staticmethod
    def viewer(client: TestClient) -> tuple[str, str]:
        client.post("/api/v1/teams", json={"slug": "t", "name": "T"})
        StudioTestClient.join(client, "t")
        client.post(
            "/api/v1/users",
            json={
                "username": "vic",
                "password": "viewer-password-1",
                "display_name": "Vic",
            },
        )
        client.put("/api/v1/teams/t/members/vic", json={"role": "viewer"})
        client.put("/api/v1/projects/t/members/vic", json={"role": "viewer"})
        return "vic", "viewer-password-1"


class TestRunsOfSavedWorkflows:
    def start(self, client: TestClient, workflow: dict, version_id: int | None) -> dict:
        response = client.post(
            "/api/v1/runs",
            json={"workflow": workflow, "workflow_version_id": version_id},
        )
        assert response.status_code == 202, response.text
        return RunPoller.finished(client, response.json()["run_id"])

    @staticmethod
    def version_id(studio_app, workflow_id: int, number: int) -> int:
        return asyncio.run(studio_app.workflows.version_id(workflow_id, number))

    def test_run_shows_its_saved_version_and_the_filter_finds_it(self, studio):
        client, studio_app = studio
        saved = Saved.create(client)
        version_id = self.version_id(studio_app, saved["id"], 1)

        run = self.start(client, PIPELINE, version_id)
        self.start(client, PIPELINE, None)

        assert run["workflow_version"] == "pipeline@v1"
        assert run["workflow_id"] == saved["id"]
        listed = client.get("/api/v1/runs", params={"workflow_id": saved["id"]}).json()
        assert [item["id"] for item in listed] == [run["id"]]
        assert len(client.get("/api/v1/runs").json()) == 2

    def test_a_workflow_other_than_the_version_is_refused(self, studio):
        client, studio_app = studio
        saved = Saved.create(client)
        version_id = self.version_id(studio_app, saved["id"], 1)

        response = client.post(
            "/api/v1/runs",
            json={"workflow": Saved.edited(["x"]), "workflow_version_id": version_id},
        )

        assert response.status_code == 422
        assert "save it first" in response.json()["error"]["message"]

    def test_compare_two_runs(self, studio):
        client, _ = studio
        a = self.start(client, PIPELINE, None)
        b = self.start(client, Saved.edited(["x"]), None)

        response = client.get(
            "/api/v1/runs/compare", params={"a": a["id"], "b": b["id"]}
        )

        assert response.status_code == 200, response.text
        comparison = response.json()
        assert comparison["settings"] == [
            {"node_id": "src", "field": "rows", "a": ["a", "b", "c"], "b": ["x"]}
        ]
        assert comparison["only_a"] == [] and comparison["only_b"] == []
        assert comparison["a"]["id"] == a["id"]

    def test_compare_of_a_missing_run_is_404(self, studio):
        client, _ = studio
        a = self.start(client, PIPELINE, None)
        response = client.get(
            "/api/v1/runs/compare", params={"a": a["id"], "b": "nope"}
        )
        assert response.status_code == 404


class TestRunComparer:
    START = datetime(2026, 12, 9, tzinfo=UTC)

    def record(
        self, outputs: dict, config: dict, seconds: float, nodes=("gen", "gate")
    ) -> RunRecord:
        workflow = Workflow(
            name="w",
            nodes=[
                {"id": node, "type": "t", "config": config if node == "gen" else {}}
                for node in nodes
            ],
        )
        return RunRecord(
            id=f"r{seconds}",
            workflow_name="w",
            status=RunStatus.SUCCEEDED,
            created_at=self.START,
            finished_at=self.START + timedelta(seconds=seconds),
            error=None,
            workflow=workflow,
            params={},
            nodes=[
                NodeRunRecord(
                    node_id=node_id,
                    node_type="t",
                    status=NodeRunStatus.SUCCEEDED,
                    attempts=1,
                    started_at=None,
                    finished_at=None,
                    duration_s=None,
                    outputs=value,
                    error_type=None,
                    error_message=None,
                )
                for node_id, value in outputs.items()
            ],
        )

    def test_rates_latency_verdict_and_lab_numbers(self):
        rate = {
            "name": "match",
            "k": 29,
            "n": 40,
            "proportion": 0.725,
            "lower": 0.57,
            "upper": 0.84,
            "confidence": 0.95,
        }
        latency = {
            "n": 40,
            "p50": 0.8,
            "p90": 1.1,
            "p95": 1.3,
            "p99": 2.0,
            "tokens_per_s": None,
            "samples_s": [],
        }
        lab = {
            "lab": "memory",
            "endpoint": "/consistency",
            "data": {"consistency_rate": 0.75, "ok": True, "model": "m"},
        }
        a = self.record(
            {
                "gen": {"rate": rate, "latency": latency, "result": lab},
                "gate": {"verdict": {"verdict": "FAIL"}},
            },
            {"temperature": 0.0},
            60,
        )
        b = self.record(
            {
                "gen": {"rate": {**rate, "k": 36, "proportion": 0.9}},
                "gate": {"verdict": {"verdict": "PASS"}},
            },
            {"temperature": 0.2},
            30,
        )

        comparison = RunComparer().compare(a, b)

        metrics = {(m.node_id, m.metric): m for m in comparison.metrics}
        match = metrics[("gen", "rate · match")]
        assert (match.a.value, match.a.lower, match.a.n) == (0.725, 0.57, 40)
        assert match.b.value == 0.9
        assert metrics[("gen", "latency p95 s")].a.value == 1.3
        assert metrics[("gen", "latency p95 s")].b is None
        assert metrics[("gen", "consistency_rate")].a.value == 0.75
        assert ("gen", "ok") not in metrics
        assert (
            metrics[("gate", "verdict")].a.text,
            metrics[("gate", "verdict")].b.text,
        ) == ("FAIL", "PASS")
        assert comparison.duration_s == (60.0, 30.0)
        assert [(d.field, d.a, d.b) for d in comparison.settings] == [
            ("temperature", 0.0, 0.2)
        ]

    def test_nodes_in_one_run_only(self):
        a = self.record({}, {}, 1, nodes=("gen", "gate"))
        b = self.record({}, {}, 1, nodes=("gen", "judge"))

        comparison = RunComparer().compare(a, b)

        assert (comparison.only_a, comparison.only_b) == (["gate"], ["judge"])
