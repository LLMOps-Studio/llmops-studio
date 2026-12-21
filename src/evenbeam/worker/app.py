"""The worker entry point.

celery -A evenbeam.worker.app worker -Q runs --concurrency 2
celery -A evenbeam.worker.app beat
"""

from evenbeam.config.settings import StudioConfig

from .celery_app import StudioCelery
from .tasks import NightlyGatesTask, ReapRunsTask, RunWorkflowTask

app = StudioCelery.create(StudioConfig.from_env())
app.register_task(RunWorkflowTask())
app.register_task(NightlyGatesTask())
app.register_task(ReapRunsTask())
