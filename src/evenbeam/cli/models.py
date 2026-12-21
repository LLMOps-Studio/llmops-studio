"""Inputs and results of the ``evenbeam`` command line tool."""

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
    """``project/agent[@vN]``, as a gate report names a version, or
    ``agent[@vN]`` with ``--project``. A team project has the slug of its
    team, so ``team/agent`` still names the agent of the team's project."""

    PATTERN: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:([a-z0-9][a-z0-9-]*)/)?([a-z0-9][a-z0-9-]*)(?:@v(\d+))?$"
    )

    project: str
    agent: str
    number: int | None = None

    @classmethod
    def parse(cls, text: str, project: str | None = None) -> "AgentTarget":
        match = cls.PATTERN.match(text)
        if match is None or (match.group(1) is None and project is None):
            raise CliError(
                f"'{text}' is not project/agent or project/agent@vN"
                " (or agent@vN with --project)"
            )
        prefix, agent, number = match.groups()
        if prefix and project and prefix != project:
            raise CliError(
                f"the target names project '{prefix}' and --project names '{project}'"
            )
        return cls(
            project=prefix or project,
            agent=agent,
            number=int(number) if number else None,
        )

    @property
    def path(self) -> str:
        return f"/api/v1/agents/{self.agent}"

    @property
    def params(self) -> dict[str, str]:
        return {"project": self.project}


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
