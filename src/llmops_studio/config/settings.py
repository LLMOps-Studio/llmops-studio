"""Settings of studio-core, read from the environment."""

import os

from pydantic import BaseModel


class StudioConfig(BaseModel):
    # SQLite needs no server, so studio-core also starts alone. The platform
    # stack sets a PostgreSQL URL (postgresql+asyncpg://...).
    database_url: str = "sqlite+aiosqlite:///./studio.db"
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]
    # Folder that dataset_loader reads from; paths outside it are refused.
    datasets_dir: str = "datasets"
    suites_dir: str = "suites"
    # True behind HTTPS: the browser then sends the cookies only over TLS.
    cookie_secure: bool = False
    # The first platform admin, created at start when no user exists.
    admin_username: str | None = None
    admin_password: str | None = None

    @classmethod
    def from_env(cls) -> "StudioConfig":
        config = cls()
        if url := os.getenv("STUDIO_DATABASE_URL"):
            config.database_url = url
        if datasets_dir := os.getenv("STUDIO_DATASETS_DIR"):
            config.datasets_dir = datasets_dir
        config.suites_dir = os.getenv("STUDIO_SUITES_DIR", config.suites_dir)
        config.cookie_secure = os.getenv("STUDIO_COOKIE_SECURE", "").lower() in {
            "1",
            "true",
            "yes",
        }
        config.admin_username = os.getenv("STUDIO_ADMIN_USERNAME") or None
        config.admin_password = os.getenv("STUDIO_ADMIN_PASSWORD") or None
        if origins := os.getenv("CORS_ALLOWED_ORIGINS"):
            config.cors_origins = [
                origin.strip() for origin in origins.split(",") if origin.strip()
            ]
        return config
