"""Models of the project quotas."""

from datetime import date

from pydantic import BaseModel, Field


class QuotaSettings(BaseModel):
    """The daily limits of a project. None: no limit."""

    requests_per_day: int | None = Field(default=None, ge=0)
    tokens_per_day: int | None = Field(default=None, ge=0)


class ProjectQuota(QuotaSettings):
    """The limits of a project and its use today (UTC)."""

    project: str
    day: date
    requests_today: int
    tokens_today: int
