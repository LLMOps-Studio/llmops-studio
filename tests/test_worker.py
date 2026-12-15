import asyncio
import shutil
from datetime import UTC, datetime, timedelta

import fakeredis
import pytest
from gate_setup import AGENT, GateStudio
from node_fakes import TicketDataset
from sqlalchemy import update

from llmops_studio.agents import TeamCreate
from llmops_studio.auth import Principal
from llmops_studio.config.settings import StudioConfig
from llmops_studio.db import Migrator
from llmops_studio.db.tables import RunRow
from llmops_studio.engine import RunEvent, RunStatus, Workflow, WorkflowNode
from llmops_studio.runs import (
    CeleryLauncher,
    InlineLauncher,
    RunRequest,
    ValkeyEventBroker,
)
from llmops_studio.services import StudioServices
from llmops_studio.worker.app import app as worker_app
from llmops_studio.worker.tasks import WorkerJobs

LOADER_ONLY = Workflow(
    name="load",
    nodes=[
        WorkflowNode(
            id="data",
            type="dataset_loader",
            config={"path": "tickets.jsonl", "expected_field": "label"},
        )
    ],
)


class FakeValkey:
    """One fake Valkey server shared by every broker of a test."""

    def __init__(self) -> None:
        self.server = fakeredis.FakeServer()

    def broker(self) -> ValkeyEventBroker:
        return ValkeyEventBroker(fakeredis.FakeAsyncRedis(server=self.server))


class TestValkeyEventBroker:
    def test_event_reaches_a_subscriber_of_another_process(self):
        async def scenario() -> RunEvent | None:
            valkey = FakeValkey()
            worker, api = valkey.broker(), valkey.broker()
            subscription = api.subscribe("r1")
            await asyncio.sleep(0.1)  # the pattern subscription starts
            await worker.publish(
                RunEvent(
                    run_id="r1", kind="node_started", node_id="a", status="running"
                )
            )
            await worker.publish(
                RunEvent(
                    run_id="r2", kind="node_started", node_id="b", status="running"
                )
            )
            event = await subscription.next(timeout_s=2)
            other = await subscription.next(timeout_s=0.3)
            subscription.close()
            await worker.close()
            await api.close()
            assert other is None  # r2 is not for this subscriber
            return event

        event = asyncio.run(scenario())
        assert event is not None and event.node_id == "a"


class TestCelery:
    def test_tasks_and_nightly_schedule_are_registered(self):
        assert CeleryLauncher.TASK in worker_app.tasks
        assert "studio.nightly_gates" in worker_app.tasks
        schedule = worker_app.conf.beat_schedule["nightly-gates"]
        assert schedule["task"] == "studio.nightly_gates"
        assert worker_app.conf.worker_prefetch_multiplier == 1

    def test_launcher_sends_the_run_id(self):
        sent = []

        class Recorder:
            def send_task(self, name, args):
                sent.append((name, args))

        CeleryLauncher(Recorder()).launch("abc")
        assert sent == [(CeleryLauncher.TASK, ["abc"])]

    def test_worker_job_executes_a_recorded_run(self, tmp_path, monkeypatch):
        """What a worker does with a task: the run that studio-core
        recorded executes, its result is stored and run_finished goes to
        Valkey."""
        TicketDataset.write(tmp_path)
        valkey = FakeValkey()
        monkeypatch.setattr(
            ValkeyEventBroker, "from_url", classmethod(lambda cls, url: valkey.broker())
        )
        config = StudioConfig(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'studio.db'}",
            datasets_dir=str(tmp_path),
            executor="celery",
        )
        monkeypatch.setattr(CeleryLauncher, "launch", lambda self, run_id: None)

        async def scenario() -> tuple[str, str, list[RunEvent]]:
            api = StudioServices(config)
            await asyncio.to_thread(Migrator(config.database_url).upgrade)
            listener = api.broker
            subscription = listener.subscribe("x")  # starts the listener
            await asyncio.sleep(0.1)
            system = Principal.system()
            await api.registry.create_team(system, TeamCreate(slug="t", name="T"))
            project_id = await api.runs.project_id(system, "t", "run.create")
            accepted = await api.runs.start(
                RunRequest(workflow=LOADER_ONLY), project_id
            )
            subscription.close()
            subscription = listener.subscribe(accepted.run_id)

            status = await WorkerJobs(config).run_workflow(accepted.run_id)
            events = []
            while (event := await subscription.next(timeout_s=2)) is not None:
                events.append(event)
                if event.kind == "run_finished":
                    break
            record = await api.runs.get(accepted.run_id)
            await api.close()
            return status, record.status.value, events

        status, stored, events = asyncio.run(scenario())
        assert status == stored == RunStatus.SUCCEEDED.value
        kinds = [event.kind for event in events]
        assert kinds[0] == "run_started" and kinds[-1] == "run_finished"
        assert "node_finished" in kinds


class TestRecovery:
    def test_restart_closes_runs_and_gates_left_running(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            number = gates.version("good")
            run_id = gates.admin.portal.call(
                gates.studio.runs.prepare,
                RunRequest(workflow=LOADER_ONLY),
                gates.project_id(),
            )
            closed = gates.admin.portal.call(gates.studio.runner.recover, "stopped")
            record = gates.admin.get(f"/api/v1/runs/{run_id}").json()
            assert number == 1
        assert closed == 1
        assert record["status"] == "failed"
        assert record["error"] == "stopped"


class TestNightly:
    def test_production_versions_are_gated_again(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            suites = tmp_path / "suites"
            shutil.copy(suites / "tickets.yaml", suites / "extraction.yaml")
            number = gates.version("good")
            assert gates.gate(number, suite="extraction")["verdict"] == "PASS"
            assert gates.promote(number) == 200
            calls = gates.models.calls

            started = gates.admin.portal.call(gates.studio.gates.nightly)
            gates.admin.portal.call(gates.studio.runs.wait_idle)
            history = gates.admin.get(f"{AGENT}/versions/{number}/gates").json()

        assert len(started) == 1
        assert gates.models.calls > calls  # forced: no reused result
        assert history[0]["verdict"] == "PASS"
        assert history[0]["created_by"] is None  # the system scheduler
        assert history[0]["baseline"] is None


@pytest.fixture(autouse=True)
def _no_real_valkey(monkeypatch):
    monkeypatch.delenv("VALKEY_URL", raising=False)


class RunAges:
    """Sets the clock fields of recorded runs, as if time had passed."""

    def __init__(self, studio) -> None:
        self._studio = studio

    async def set(self, run_id: str, heartbeat_ago: timedelta | None, age: timedelta):
        now = datetime.now(UTC)
        async with self._studio.database.session() as session, session.begin():
            await session.execute(
                update(RunRow)
                .where(RunRow.id == run_id)
                .values(
                    heartbeat_at=now - heartbeat_ago if heartbeat_ago else None,
                    created_at=now - age,
                )
            )


class TestReaper:
    SILENT = timedelta(minutes=3)
    WAITING = timedelta(hours=24)

    def prepare(self, gates) -> str:
        return gates.admin.portal.call(
            gates.studio.runs.prepare,
            RunRequest(workflow=LOADER_ONLY),
            gates.project_id(),
        )

    def test_only_runs_of_lost_workers_are_closed(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            ages = RunAges(gates.studio)
            portal = gates.admin.portal
            lost, alive, queued, forgotten = (self.prepare(gates) for _ in range(4))
            portal.call(ages.set, lost, timedelta(minutes=10), timedelta(minutes=20))
            portal.call(ages.set, alive, timedelta(seconds=20), timedelta(minutes=20))
            portal.call(ages.set, queued, None, timedelta(hours=2))
            portal.call(ages.set, forgotten, None, timedelta(days=2))

            closed = portal.call(gates.studio.runner.reap, self.SILENT, self.WAITING)
            status = {
                run_id: gates.admin.get(f"/api/v1/runs/{run_id}").json()["status"]
                for run_id in (lost, alive, queued, forgotten)
            }
        assert closed == 2
        assert status == {
            lost: "failed",
            alive: "running",
            queued: "running",
            forgotten: "failed",
        }

    def test_reaped_gate_gets_error_and_a_late_result_is_dropped(
        self, tmp_path, monkeypatch
    ):
        with GateStudio.open(tmp_path) as gates:
            portal = gates.admin.portal
            number = gates.version("good")
            # The worker that took the run dies: nothing executes it.
            monkeypatch.setattr(InlineLauncher, "launch", lambda self, run_id: None)
            gate_row = gates.admin.post(
                f"{AGENT}/versions/{number}/gates", json={"suite": "tickets"}
            ).json()
            run_id = gate_row["run_id"]
            ages = RunAges(gates.studio)
            portal.call(ages.set, run_id, timedelta(minutes=10), timedelta(minutes=20))
            assert portal.call(gates.studio.runner.reap, self.SILENT, self.WAITING) == 1

            # A slow worker ends the same run after the reaper closed it.
            portal.call(gates.studio.runner.run, run_id)

            gate = gates.admin.get(f"/api/v1/gates/{gate_row['id']}").json()
            run = gates.admin.get(f"/api/v1/runs/{run_id}").json()
        assert gate["verdict"] == "ERROR"
        assert run["status"] == "failed"
        assert run["error"] == "worker lost: no heartbeat"

    def test_a_running_run_writes_heartbeats(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            number = gates.version("good")
            run_id = gates.gate(number)["run_id"]

            async def heartbeat():
                async with gates.studio.database.session() as session:
                    run = await session.get(RunRow, run_id)
                    return run.heartbeat_at

            assert gates.admin.portal.call(heartbeat) is not None

    def test_reaper_is_scheduled(self):
        assert "studio.reap_runs" in worker_app.tasks
        assert worker_app.conf.beat_schedule["reap-runs"]["schedule"] == 300.0
