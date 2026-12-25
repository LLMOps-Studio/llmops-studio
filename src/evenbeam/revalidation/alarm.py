"""Who hears about a live version that was not checked."""

from typing import Protocol


class MissedCheckAlarm(Protocol):
    async def not_checked(self, project_id: int, version: str, reason: str) -> None: ...
