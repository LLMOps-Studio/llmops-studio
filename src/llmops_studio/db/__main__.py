"""``python -m llmops_studio.db``: bring the database to the latest schema."""

from llmops_studio.config.settings import StudioConfig
from llmops_studio.db.migrator import Migrator

Migrator(StudioConfig.from_env().database_url).upgrade()
