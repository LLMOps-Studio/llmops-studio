"""Inputs and results of the ``llmops`` command line tool."""

import re
from enum import IntEnum
from typing import ClassVar

from pydantic import BaseModel

from .errors import CliError


class ExitCode(IntEnum):
    PASS = 0
    # FAIL and NOT_ENOUGH_DATA: the change must not ship.
    BLOCKED = 1
    # The gate could not decide: bad input, no access, error or timeout.
    ERROR = 2


class AgentTarget(BaseModel):
    """``team/agent`` or ``team/agent@vN``."""

    PATTERN: ClassVar[re.Pattern[str]] = re.compile(
        r"^([a-z0-9][a-z0-9-]*)/([a-z0-9][a-z0-9-]*)(?:@v(\d+))?$"
    )

    team: str
    agent: str
    number: int | None = None

    @classmethod
    def parse(cls, text: str) -> "AgentTarget":
        match = cls.PATTERN.match(text)
        if match is None:
            raise CliError(f"'{text}' is not team/agent or team/agent@vN")
        team, agent, number = match.groups()
        return cls(team=team, agent=agent, number=int(number) if number else None)

    @property
    def path(self) -> str:
        return f"/api/v1/teams/{self.team}/agents/{self.agent}"


class GateOutcome(BaseModel):
    gate: dict
    report_markdown: str
    report_data: dict

    @property
    def exit_code(self) -> ExitCode:
        verdict = self.gate["verdict"]
        if verdict == "PASS":
            return ExitCode.PASS
        if verdict in {"FAIL", "NOT_ENOUGH_DATA"}:
            return ExitCode.BLOCKED
        return ExitCode.ERROR
