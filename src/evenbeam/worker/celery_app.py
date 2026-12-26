"""The Celery application of studio-core: queue, tasks and schedule."""

from celery import Celery
from celery.schedules import crontab

from evenbeam.config.settings import StudioConfig
from evenbeam.runs import CeleryLauncher


class StudioCelery:
    NIGHTLY_TASK = "studio.nightly_gates"
    REAP_TASK = "studio.reap_runs"
    REAP_EVERY_S = 300.0

    @classmethod
    def create(cls, config: StudioConfig) -> Celery:
        """A Celery app on Valkey. studio-core uses it only to send tasks;
        the worker also registers the tasks (``evenbeam.worker.app``)."""
        app = Celery("studio", broker=config.valkey_url)
        app.conf.update(
            task_serializer="json",
            accept_content=["json"],
            # A gate run is long: a worker takes one task at a time, so
            # queued runs go to free workers.
            worker_prefetch_multiplier=1,
            task_ignore_result=True,
            timezone="UTC",
            broker_connection_retry_on_startup=True,
            task_routes={CeleryLauncher.TASK: {"queue": "runs"}},
            beat_schedule={
                "nightly-gates": {
                    "task": cls.NIGHTLY_TASK,
                    # Each hour: the task runs the check in the hour that
                    # the admin set, so a change needs no restart.
                    "schedule": crontab(minute=0),
                    "options": {"queue": "runs"},
                },
                # Closes runs whose worker died (see RunRunner.reap).
                "reap-runs": {
                    "task": cls.REAP_TASK,
                    "schedule": cls.REAP_EVERY_S,
                    "options": {"queue": "runs"},
                },
            },
        )
        return app
