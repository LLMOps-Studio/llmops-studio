"""When each lab runs."""

from enum import StrEnum

from pydantic import BaseModel, Field


class LabMode(StrEnum):
    ALWAYS = "always"
    # The first request starts the lab; it stops after a time without use.
    NEEDED = "needed"
    OFF = "off"


class LabPowerSettings(BaseModel):
    # A lab that is not here runs always.
    modes: dict[str, LabMode] = Field(default_factory=dict)
    sleep_after_min: int = Field(default=15, ge=1, le=1440)


class LabPowerChange(LabPowerSettings):
    reason: str = Field(default="", max_length=500)


class LabPower(BaseModel):
    name: str
    installed: bool
    mode: LabMode
    # False: the container has no switch (an own installation); it always runs.
    switchable: bool
    running: bool
    # Memory of the lab now; None: unknown.
    memory_mb: int | None = None
    # Live versions whose gate uses the lab, e.g. "support/bot@v2".
    needed_by: list[str] = []


class LabPowerReport(BaseModel):
    labs: list[LabPower]
    sleep_after_min: int
