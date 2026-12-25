"""When the nightly check runs, and how many runs execute at a time."""

from pydantic import BaseModel, Field


class OperationSettings(BaseModel):
    # False: no check starts by itself; an admin can still start one.
    nightly_on: bool = True
    # Hour (UTC) of the nightly check.
    nightly_hour_utc: int = Field(ge=0, le=23)
    # Runs at the same time, in total and of one project. 0: no limit.
    max_running: int = Field(ge=0, le=100)
    max_running_per_project: int = Field(ge=0, le=100)
    # A live version without a proof for longer shows NOT CHECKED.
    proof_hours: int = Field(default=26, ge=1, le=720)
    # The gate of a live version runs again after this time, also when no
    # input changed: a remote provider can change a model silently.
    max_age_days: int = Field(default=7, ge=1, le=365)
    # Hour (UTC) of the morning message.
    morning_hour_utc: int = Field(default=6, ge=0, le=23)
    # The address of this app for the links in messages; empty: no links.
    public_url: str = Field(default="", max_length=300, pattern=r"^(https?://\S+)?$")


class OperationChange(OperationSettings):
    reason: str = Field(default="", max_length=500)
