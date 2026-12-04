"""Settings of studio-core, read from the environment."""

import os

from pydantic import BaseModel


class StudioConfig(BaseModel):
    # SQLite needs no server, so studio-core also starts alone. The platform
    # stack sets a PostgreSQL URL (postgresql+asyncpg://...).
    database_url: str = "sqlite+aiosqlite:///./studio.db"
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    @classmethod
    def from_env(cls) -> "StudioConfig":
        config = cls()
        if url := os.getenv("STUDIO_DATABASE_URL"):
            config.database_url = url
        if origins := os.getenv("CORS_ALLOWED_ORIGINS"):
            config.cors_origins = [
                origin.strip() for origin in origins.split(",") if origin.strip()
            ]
        return config
