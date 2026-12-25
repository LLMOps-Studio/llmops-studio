"""Settings of studio-core, read from the environment."""

import os
from typing import Literal

from pydantic import BaseModel


class StudioConfig(BaseModel):
    # SQLite needs no server, so studio-core also starts alone. The platform
    # stack sets a PostgreSQL URL (postgresql+asyncpg://...).
    database_url: str = "sqlite+aiosqlite:///./studio.db"
    # Other origins that may call the API with the session of a user. None:
    # the UI and `npm run dev` have the API on their own origin.
    cors_origins: list[str] = []
    # Folder that dataset_loader reads from; paths outside it are refused.
    datasets_dir: str = "datasets"
    suites_dir: str = "suites"
    # Uploaded datasets and corpora, one file per sha256. studio-core and
    # the workers must see the same folder.
    uploads_dir: str = "uploads"
    # True behind HTTPS: the browser then sends the cookies only over TLS.
    cookie_secure: bool = False
    # The first platform admin, created at start when no user exists.
    admin_username: str | None = None
    admin_password: str | None = None
    # inline: runs execute in the API process (development, tests).
    # celery: runs go to the Celery workers through Valkey (platform).
    executor: Literal["inline", "celery"] = "inline"
    valkey_url: str = "redis://localhost:6379/0"
    # Hour (UTC) of the nightly gate runs of production versions.
    nightly_hour_utc: int = 2
    # The nightly check runs a gate again when its last gate is this old,
    # also with the same inputs: a remote model can change without notice.
    nightly_max_age_days: int = 7
    # Runs that execute at the same time, on all workers, and of one
    # project. More runs wait in the queue. 0: no limit.
    max_running: int = 4
    max_running_per_project: int = 2

    @classmethod
    def from_env(cls) -> "StudioConfig":
        config = cls()
        if url := os.getenv("STUDIO_DATABASE_URL"):
            config.database_url = url
        if datasets_dir := os.getenv("STUDIO_DATASETS_DIR"):
            config.datasets_dir = datasets_dir
        config.suites_dir = os.getenv("STUDIO_SUITES_DIR", config.suites_dir)
        config.uploads_dir = os.getenv("STUDIO_UPLOADS_DIR", config.uploads_dir)
        config.cookie_secure = os.getenv("STUDIO_COOKIE_SECURE", "").lower() in {
            "1",
            "true",
            "yes",
        }
        config.admin_username = os.getenv("STUDIO_ADMIN_USERNAME") or None
        config.admin_password = os.getenv("STUDIO_ADMIN_PASSWORD") or None
        if executor := os.getenv("STUDIO_EXECUTOR"):
            config.executor = executor  # type: ignore[assignment]
        config.valkey_url = os.getenv("VALKEY_URL", config.valkey_url)
        if hour := os.getenv("STUDIO_NIGHTLY_HOUR_UTC"):
            config.nightly_hour_utc = int(hour)
        if days := os.getenv("STUDIO_NIGHTLY_MAX_AGE_DAYS"):
            config.nightly_max_age_days = int(days)
        if running := os.getenv("STUDIO_MAX_RUNNING"):
            config.max_running = int(running)
        if per_project := os.getenv("STUDIO_MAX_RUNNING_PER_PROJECT"):
            config.max_running_per_project = int(per_project)
        if origins := os.getenv("CORS_ALLOWED_ORIGINS"):
            config.cors_origins = [
                origin.strip() for origin in origins.split(",") if origin.strip()
            ]
        return cls.model_validate(config.model_dump())
