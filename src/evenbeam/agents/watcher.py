"""Who hears about a changed stage."""

from typing import Protocol


class StageWatcher(Protocol):
    async def stage_changed(self, ref: str, by: str) -> None:
        """``ref``: project/agent@vN."""
