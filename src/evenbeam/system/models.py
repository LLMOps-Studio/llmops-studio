"""The system status for the header of the UI."""

from typing import Literal

from pydantic import BaseModel

from evenbeam.client.models import LabStatus
from evenbeam.providers import ModelPlace


class GatewayStatus(BaseModel):
    reachable: bool
    egress_mode: str | None = None
    providers: list[str] = []


class RunCounts(BaseModel):
    # Accepted runs that no executor has started yet (no heartbeat).
    waiting: int
    running: int


class SystemStatus(BaseModel):
    executor: Literal["inline", "celery"]
    gateway: GatewayStatus
    runs: RunCounts
    labs: list[LabStatus] = []
    # False: an admin switched the nightly check off.
    nightly_on: bool = True


class ModelList(BaseModel):
    # Empty when the gateway does not answer.
    models: list[str]
    reachable: bool
    # The same models with the place where each one runs.
    details: list[ModelPlace] = []
