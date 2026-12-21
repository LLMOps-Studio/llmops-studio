"""``python -m evenbeam.db``: bring the database to the latest schema."""

from evenbeam.config.settings import StudioConfig
from evenbeam.db.migrator import Migrator

Migrator(StudioConfig.from_env().database_url).upgrade()
