from datetime import UTC, datetime, timedelta

from engine_fakes import FakeCatalog
from studio_client import StudioTestClient

from llmops_studio.runs import RunQueue
from llmops_studio.runs.models import QueuedRunRow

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


class QueueRows:
    """Queued runs, oldest first: (run id, project id)."""

    @staticmethod
    def of(*runs: tuple[str, int]) -> list[QueuedRunRow]:
        start = datetime(2026, 12, 17, tzinfo=UTC)
        return [
            QueuedRunRow(
                run_id=run_id,
                project_id=project_id,
                workflow="w",
                created_at=start + timedelta(seconds=index),
            )
            for index, (run_id, project_id) in enumerate(runs)
        ]


class TestChoice:
    def queue(self, max_running: int = 0, max_per_project: int = 0) -> RunQueue:
        return RunQueue(None, None, max_running, max_per_project)

    def test_the_project_with_fewest_running_runs_goes_first(self):
        queued = QueueRows.of(("a1", 1), ("a2", 1), ("b1", 2))
        assert self.queue().next(queued, {1: 1}).run_id == "b1"

    def test_oldest_run_first_between_equal_projects(self):
        queued = QueueRows.of(("a1", 1), ("b1", 2))
        assert self.queue().next(queued, {}).run_id == "a1"

    def test_no_run_starts_over_the_machine_limit(self):
        queued = QueueRows.of(("a1", 1))
        assert self.queue(max_running=2).next(queued, {2: 2}) is None

    def test_a_project_at_its_limit_waits(self):
        queued = QueueRows.of(("a1", 1), ("a2", 1))
        assert self.queue(max_per_project=1).next(queued, {1: 1}) is None

    def test_start_order_takes_turns_between_projects(self):
        queued = QueueRows.of(("a1", 1), ("a2", 1), ("a3", 1), ("b1", 2), ("b2", 2))
        order = RunQueue.order(queued, {})
        assert [run.run_id for run in order] == ["a1", "b1", "a2", "b2", "a3"]


class TestQueueApi:
    def test_runs_over_the_limit_wait_and_then_run(self, tmp_path):
        with StudioTestClient.admin(tmp_path, FakeCatalog.build(), max_running=1) as (
            client,
            studio,
        ):
            first = client.post("/api/v1/runs", json={"workflow": SLOW}).json()
            second = client.post("/api/v1/runs", json={"workflow": SLOW}).json()
            queue = client.get("/api/v1/runs/queue").json()
            client.portal.call(studio.runs.wait_idle)
            done = client.get(f"/api/v1/runs/{second['run_id']}").json()
            empty = client.get("/api/v1/runs/queue").json()
        assert first["status"] == "running"
        assert second["status"] == "queued"
        assert [(run["run_id"], run["position"]) for run in queue] == [
            (second["run_id"], 1)
        ]
        assert done["status"] == "succeeded"
        assert empty == []

    def test_system_status_counts_queued_runs_as_waiting(self, tmp_path):
        with StudioTestClient.admin(tmp_path, FakeCatalog.build(), max_running=1) as (
            client,
            studio,
        ):
            client.post("/api/v1/runs", json={"workflow": SLOW})
            client.post("/api/v1/runs", json={"workflow": SLOW})
            waiting, _ = client.portal.call(studio.store.counts)
            client.portal.call(studio.runs.wait_idle)
        assert waiting >= 1
